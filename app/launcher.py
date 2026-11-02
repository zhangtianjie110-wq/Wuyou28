"""Versioned runtime launcher and transactional updater for 无忧28.

The launcher deliberately has no Qt, database, strategy, or prediction imports.
It owns the install directory and keeps all mutable staging, logs, and recovery
metadata under ``%LOCALAPPDATA%\无忧28``.  A runtime is never replaced in place:
it is validated in staging, copied to a build-specific directory, then selected
with an atomic ``current.json`` replacement.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import secrets
import tempfile
import time
from typing import Any, Callable, Mapping
from urllib.parse import quote, urlsplit, urlunsplit
from urllib.request import Request, urlopen
import zipfile

from .constants import APP_NAME, APP_VERSION
from .logging_utils import append_rotating_text_log
from .runtime_manifest import load_manifest, validate_runtime


LOGGER = logging.getLogger(__name__)
CURRENT_FILE = "current.json"
LAUNCHER_MANAGED_ENV = "WUYOU28_LAUNCHER_MANAGED"
BUILD_ID_LENGTH = 24
BUILD_ID_ALPHABET = frozenset("0123456789ABCDEF")
LEGACY_UPDATE_HOST = "202.61.72.76"
MODERN_UPDATE_PATH = "/updates/update_manifest.json"


@dataclass(frozen=True)
class UpdatePackage:
    app_version: str
    build_id: str
    package_url: str
    package_sha256: str = ""
    package_size: int | None = None
    runtime_manifest_sha256: str = ""
    published_at: str = ""


def _version_tuple(value: str) -> tuple[int, ...]:
    parts: list[int] = []
    for part in str(value or "0").strip().lstrip("vV").split("."):
        digits = "".join(character for character in part if character.isdigit())
        parts.append(int(digits or 0))
    return tuple((parts + [0, 0, 0])[:3])


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _optional_package_size(value: object) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError("update manifest package_size must be a positive integer")
    text = str(value).strip()
    if not text.isdigit() or int(text) <= 0:
        raise ValueError("update manifest package_size must be a positive integer")
    return int(text)


def _validated_build_id(value: object) -> str:
    text = str(value or "").strip()
    if len(text) != BUILD_ID_LENGTH or any(
        character not in BUILD_ID_ALPHABET for character in text
    ):
        raise ValueError("update manifest build_id must be 24 uppercase hexadecimal characters")
    return text


def _utc_timestamp(value: object) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _normalize_url(value: str) -> str:
    parsed = urlsplit(str(value).strip())
    if not parsed.scheme:
        return str(value).strip()
    hostname = parsed.hostname or ""
    if hostname:
        hostname = hostname.encode("idna").decode("ascii")
    netloc = hostname
    if parsed.port is not None:
        netloc += f":{parsed.port}"
    if "@" in parsed.netloc:
        netloc = parsed.netloc.rsplit("@", 1)[0] + "@" + netloc
    return urlunsplit(
        (
            parsed.scheme,
            netloc,
            quote(parsed.path, safe="/%:@!$&'()*+,;=-._~"),
            quote(parsed.query, safe="=&%:@/?+!$'()*,-._~"),
            quote(parsed.fragment, safe="=&%:@/?+!$'()*,-._~"),
        )
    )


def _modern_manifest_url(value: object) -> str:
    text = str(value or "").strip()
    parsed = urlsplit(text)
    if (
        parsed.hostname == LEGACY_UPDATE_HOST
        and parsed.path.casefold().rstrip("/")
        in {"/version.json", "/updates/version.json"}
    ):
        return urlunsplit(
            (parsed.scheme or "http", parsed.netloc, MODERN_UPDATE_PATH, "", "")
        )
    return text


class Launcher:
    """Resolve, update, validate, and launch one versioned runtime."""

    def __init__(
        self,
        *,
        install_root: str | Path | None = None,
        app_home: str | Path | None = None,
        manifest_url: str | None = None,
        opener: Callable[..., Any] = urlopen,
        process_factory: Callable[..., Any] = subprocess.Popen,
        command_runner: Callable[..., Any] = subprocess.run,
        health_seconds: float = 3.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.install_root = Path(install_root or Path(sys.executable).resolve().parent).resolve()
        self._last_launch_handoff = False
        local_appdata = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        self.app_home = Path(app_home or (local_appdata / APP_NAME)).resolve()
        self.runtime_root = self.install_root / "runtime"
        self.current_path = self.install_root / CURRENT_FILE
        self.staging_root = self.app_home / "update_staging"
        self.backup_root = self.app_home / "update_backup"
        self.log_path = self.app_home / "logs" / "launcher.log"
        self.manifest_url = _modern_manifest_url(
            manifest_url or os.environ.get("WUYOU28_UPDATE_URL", "")
        )
        self.opener = opener
        self.process_factory = process_factory
        self.command_runner = command_runner
        self.health_seconds = max(0.0, float(health_seconds))
        self.sleep = sleep
        self.metrics: dict[str, int] = {}

    def _log(self, message: str, *, level: int = logging.INFO) -> None:
        LOGGER.log(level, "launcher: %s", message)
        try:
            append_rotating_text_log(self.log_path, message, level=level)
        except OSError:
            pass

    @staticmethod
    def _read_json(path: Path) -> dict[str, Any]:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(payload, dict):
            raise ValueError(f"JSON object expected: {path}")
        return payload

    @staticmethod
    def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        backup = path.with_name(path.name + ".bak")
        temporary.write_text(
            json.dumps(dict(payload), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        with temporary.open("r+b") as stream:
            os.fsync(stream.fileno())
        try:
            if path.is_file():
                shutil.copy2(path, backup)
            os.replace(temporary, path)
        except Exception:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def _state_payload(
        self,
        *,
        app_version: str,
        current_build_id: str,
        previous_build_id: str = "",
        last_known_good_build_id: str = "",
    ) -> dict[str, Any]:
        return {
            "app_version": str(app_version),
            "current_build_id": str(current_build_id),
            "previous_build_id": str(previous_build_id),
            "runtime_path": str(Path("runtime") / current_build_id),
            "last_known_good_build_id": str(last_known_good_build_id),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

    def _runtime_path(self, state: Mapping[str, Any]) -> Path:
        relative = str(state.get("runtime_path", "")).strip()
        build_id = str(state.get("current_build_id", "")).strip()
        if not relative or not build_id:
            raise ValueError("current.json is missing runtime identity")
        candidate = (self.install_root / relative).resolve()
        if self.install_root not in candidate.parents:
            raise ValueError("runtime_path escapes install directory")
        if candidate.name != build_id:
            raise ValueError("runtime_path/build_id mismatch")
        return candidate

    def _validate_runtime(self, runtime: Path, expected_build_id: str = "") -> str:
        valid, detail = validate_runtime(runtime)
        if not valid:
            raise ValueError(detail)
        if expected_build_id and detail != expected_build_id:
            raise ValueError("RUNTIME_VERSION_MISMATCH")
        return detail

    def read_current(self) -> dict[str, Any]:
        """Read and validate the selected runtime without changing it."""
        state = self._read_json(self.current_path)
        runtime = self._runtime_path(state)
        build_id = self._validate_runtime(runtime, str(state["current_build_id"]))
        if str(state.get("last_known_good_build_id", "")) and not (
            self.runtime_root / str(state["last_known_good_build_id"])
        ).is_dir():
            raise ValueError("last_known_good_build_id is unavailable")
        state["current_build_id"] = build_id
        return state

    def _legacy_runtime_source(self) -> Path:
        return self.install_root

    def _recover_available_runtime(self) -> dict[str, Any] | None:
        """Recover the newest valid version when current.json is damaged."""
        candidates: list[tuple[float, str, dict[str, Any]]] = []
        if self.runtime_root.is_dir():
            for runtime in self.runtime_root.iterdir():
                if not runtime.is_dir() or runtime.name.endswith((".migrating", ".installing")):
                    continue
                try:
                    build_id = self._validate_runtime(runtime)
                    manifest = load_manifest(runtime)
                    candidates.append(
                        (
                            runtime.stat().st_mtime,
                            build_id,
                            manifest,
                        )
                    )
                except (OSError, ValueError, json.JSONDecodeError):
                    continue
        if not candidates:
            return None
        _mtime, build_id, manifest = max(candidates, key=lambda item: item[0])
        state = self._state_payload(
            app_version=str(manifest.get("app_version", APP_VERSION)),
            current_build_id=build_id,
            last_known_good_build_id=build_id,
        )
        self._write_json_atomic(self.current_path, state)
        self._log(f"CURRENT_RECOVERY_OK build_id={build_id}", level=logging.WARNING)
        return state

    def migrate_legacy_install(self) -> dict[str, Any]:
        """Copy a legacy root runtime into a versioned directory once."""
        try:
            return self.read_current()
        except (OSError, ValueError, json.JSONDecodeError):
            pass
        backup = self.current_path.with_name(self.current_path.name + ".bak")
        if backup.is_file():
            try:
                state = self._read_json(backup)
                self._runtime_path(state)
                self._validate_runtime(
                    self.install_root / str(state["runtime_path"]),
                    str(state["current_build_id"]),
                )
                self._write_json_atomic(self.current_path, state)
                self._log(
                    f"CURRENT_BACKUP_RECOVERY_OK build_id={state['current_build_id']}",
                    level=logging.WARNING,
                )
                return state
            except (OSError, ValueError, json.JSONDecodeError, KeyError):
                pass
        recovered = self._recover_available_runtime()
        if recovered is not None:
            return recovered
        legacy = self._legacy_runtime_source()
        legacy_exe = legacy / "无忧28.exe"
        legacy_manifest = legacy / "runtime_manifest.json"
        if not legacy_exe.is_file() or not legacy_manifest.is_file():
            raise FileNotFoundError("legacy runtime is incomplete")
        manifest = self._read_json(legacy_manifest)
        build_id = str(manifest.get("build_id", "")).strip()
        app_version = str(manifest.get("app_version", APP_VERSION)).strip()
        if not build_id:
            raise ValueError("legacy runtime manifest has no build_id")
        target = self.runtime_root / build_id
        if not target.exists():
            temporary = self.runtime_root / (build_id + ".migrating")
            if temporary.exists():
                shutil.rmtree(temporary)
            temporary.mkdir(parents=True, exist_ok=True)
            for item in legacy.iterdir():
                if item.name in {"runtime", CURRENT_FILE, "Wuyou28Launcher.exe"}:
                    continue
                destination = temporary / item.name
                if item.is_dir():
                    shutil.copytree(item, destination)
                elif item.is_file():
                    shutil.copy2(item, destination)
            self._validate_runtime(temporary, build_id)
            self.runtime_root.mkdir(parents=True, exist_ok=True)
            os.replace(temporary, target)
        state = self._state_payload(
            app_version=app_version,
            current_build_id=build_id,
            last_known_good_build_id=build_id,
        )
        self._write_json_atomic(self.current_path, state)
        self._log(f"MIGRATION_OK build_id={build_id}")
        return state

    def check_update(self, current: Mapping[str, Any] | None = None) -> UpdatePackage | None:
        if not self.manifest_url:
            return None
        state = current or self.read_current()
        try:
            request = Request(
                _normalize_url(self.manifest_url),
                headers={"Accept": "application/json", "Accept-Charset": "utf-8"},
            )
            with self.opener(request, timeout=15) as response:
                payload = json.loads(response.read().decode("utf-8-sig"))
            if not isinstance(payload, dict):
                raise ValueError("update manifest must be an object")
            if (
                not payload.get("build_id")
                and payload.get("download_url")
                and not payload.get("package_url")
            ):
                self._log(
                    "LEGACY_MANIFEST_IGNORED reason=executable_updates_are_not_runtime_packages"
                )
                return None
            raw_package_size = payload.get("package_size", payload.get("file_size"))
            package = UpdatePackage(
                app_version=str(payload.get("app_version", payload.get("version", ""))).strip(),
                build_id=_validated_build_id(payload.get("build_id")),
                package_url=str(payload.get("package_url", payload.get("download_url", ""))).strip(),
                package_sha256=str(payload.get("package_sha256", payload.get("sha256", ""))).upper(),
                package_size=_optional_package_size(raw_package_size),
                runtime_manifest_sha256=str(payload.get("runtime_manifest_sha256", "")).upper(),
                published_at=str(payload.get("published_at", "")).strip(),
            )
            current_version = str(state.get("app_version", "0.0.0"))
            current_build = str(state.get("current_build_id", ""))
            if not package.app_version or not package.build_id or not package.package_url:
                raise ValueError("update manifest is missing required fields")
            remote_version = _version_tuple(package.app_version)
            local_version = _version_tuple(current_version)
            if remote_version < local_version or package.build_id == current_build:
                return None
            if remote_version == local_version:
                remote_time = _utc_timestamp(package.published_at)
                local_time = _utc_timestamp(state.get("updated_at"))
                if remote_time is None or local_time is None or remote_time <= local_time:
                    self._log(
                        "SAME_VERSION_BUILD_IGNORED "
                        f"current={current_build} candidate={package.build_id} "
                        f"current_time={state.get('updated_at', '')} "
                        f"published_at={package.published_at}"
                    )
                    return None
            self._log(
                f"UPDATE_AVAILABLE current={current_version}/{current_build} "
                f"latest={package.app_version}/{package.build_id}"
            )
            return package
        except Exception as exc:
            self._log(f"UPDATE_CHECK_FAILED error={type(exc).__name__}: {exc}", level=logging.WARNING)
            return None

    @staticmethod
    def _safe_extract(archive: Path, destination: Path) -> None:
        destination.mkdir(parents=True, exist_ok=True)
        root = destination.resolve()
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.infolist():
                target = (destination / member.filename).resolve()
                if root not in target.parents and target != root:
                    raise ValueError("package contains an unsafe path")
            bundle.extractall(destination)

    @staticmethod
    def _find_runtime_root(extracted: Path) -> Path:
        if (extracted / "runtime_manifest.json").is_file():
            return extracted
        candidates = [path.parent for path in extracted.rglob("runtime_manifest.json")]
        if len(candidates) == 1:
            return candidates[0]
        raise ValueError("runtime_manifest.json is missing or ambiguous")

    def stage_package(self, package: UpdatePackage) -> Path:
        started = time.perf_counter()
        build_id = _validated_build_id(package.build_id)
        staging = self.staging_root / build_id
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True, exist_ok=True)
        archive = staging / "package.download"
        request = Request(_normalize_url(package.package_url), headers={"Accept": "application/zip"})
        with self.opener(request, timeout=120) as response, archive.open("wb") as output:
            for chunk in iter(lambda: response.read(1024 * 1024), b""):
                output.write(chunk)
        if package.package_size is not None and archive.stat().st_size != package.package_size:
            raise ValueError("PACKAGE_SIZE_MISMATCH")
        if package.package_sha256 and _sha256(archive) != package.package_sha256:
            raise ValueError("PACKAGE_SHA256_MISMATCH")
        extracted = staging / "extracted"
        self._safe_extract(archive, extracted)
        runtime = self._find_runtime_root(extracted)
        manifest_hash = _sha256(runtime / "runtime_manifest.json")
        if package.runtime_manifest_sha256 and manifest_hash != package.runtime_manifest_sha256:
            raise ValueError("RUNTIME_MANIFEST_SHA256_MISMATCH")
        self._validate_runtime(runtime, build_id)
        self.metrics["VERIFY_MS"] = int((time.perf_counter() - started) * 1000)
        self._log(f"STAGING_VERIFY_OK build_id={package.build_id}")
        return runtime

    def self_test(self, runtime: Path) -> None:
        exe = runtime / "无忧28.exe"
        if not exe.is_file():
            raise ValueError("runtime executable is missing")
        environment = os.environ.copy()
        environment.setdefault("QT_QPA_PLATFORM", "offscreen")
        result = self.command_runner(
            [str(exe), "--self-test"],
            cwd=str(runtime),
            env=environment,
            timeout=120,
            capture_output=True,
            check=False,
        )
        if int(getattr(result, "returncode", 1)) != 0:
            raise RuntimeError("STAGING_SELF_TEST_FAILED")
        self._log(f"STAGING_SELF_TEST_OK build_id={load_manifest(runtime).get('build_id', '')}")

    def install_runtime(self, runtime: Path, package: UpdatePackage) -> Path:
        build_id = _validated_build_id(package.build_id)
        target = self.runtime_root / build_id
        if target.exists():
            self._validate_runtime(target, build_id)
            return target
        self.runtime_root.mkdir(parents=True, exist_ok=True)
        temporary = self.runtime_root / (build_id + ".installing")
        if temporary.exists():
            shutil.rmtree(temporary)
        try:
            shutil.copytree(runtime, temporary)
            self._validate_runtime(temporary, build_id)
            os.replace(temporary, target)
        except Exception:
            try:
                if temporary.exists():
                    shutil.rmtree(temporary)
            except OSError:
                pass
            raise
        self._log(f"RUNTIME_INSTALL_OK build_id={package.build_id}")
        return target

    def launch_runtime(self, state: Mapping[str, Any]) -> Any:
        runtime = self._runtime_path(state)
        exe = runtime / "无忧28.exe"
        environment = os.environ.copy()
        environment[LAUNCHER_MANAGED_ENV] = "1"
        from .startup_receipt import RECEIPT_ENV, TOKEN_ENV, handoff_confirmed
        self._last_launch_handoff = False
        with tempfile.TemporaryDirectory(prefix='wuyou28-start-') as folder:
            receipt = Path(folder) / 'handoff.json'
            token = secrets.token_hex(32)
            environment.update({RECEIPT_ENV: str(receipt), TOKEN_ENV: token})
            process = self.process_factory([str(exe)], cwd=str(runtime), env=environment)
            if self.health_seconds:
                self.sleep(self.health_seconds)
                code = process.poll()
                if code is not None:
                    if code == 0 and handoff_confirmed(receipt, token, getattr(process, 'pid', None)):
                        self._last_launch_handoff = True
                        self._log(f"SINGLE_INSTANCE_HANDOFF child_pid={process.pid} exit=0 build_id={state.get('current_build_id')}")
                    else:
                        self._log(f"STARTUP_HEALTH_FAILED child_pid={getattr(process, 'pid', None)} exit={code}", level=logging.ERROR)
                        raise RuntimeError("STARTUP_HEALTH_FAILED")
        return process

    def _switch_state(self, current: Mapping[str, Any], package: UpdatePackage) -> dict[str, Any]:
        current_build_id = str(current.get("current_build_id", "")).strip()
        if package.build_id == current_build_id:
            # Reinstalling an already-selected build is a no-op.  In
            # particular, never replace the valid rollback pointer with the
            # current build merely because the same installer ran twice.
            return dict(current)
        state = self._state_payload(
            app_version=package.app_version,
            current_build_id=package.build_id,
            previous_build_id=current_build_id,
            last_known_good_build_id=str(current.get("last_known_good_build_id", "")),
        )
        self._write_json_atomic(self.current_path, state)
        return state

    def rollback(self, failed: Mapping[str, Any]) -> dict[str, Any]:
        previous = str(failed.get("previous_build_id", "")).strip()
        if not previous:
            raise RuntimeError("NO_PREVIOUS_RUNTIME")
        runtime = self.runtime_root / previous
        self._validate_runtime(runtime, previous)
        manifest = load_manifest(runtime)
        state = self._state_payload(
            app_version=str(manifest.get("app_version", APP_VERSION)),
            current_build_id=previous,
            previous_build_id=str(failed.get("current_build_id", "")),
            last_known_good_build_id=previous,
        )
        self._write_json_atomic(self.current_path, state)
        self._log(f"ROLLBACK_TRIGGERED build_id={previous}", level=logging.WARNING)
        return state

    def run(self) -> dict[str, Any]:
        started = time.perf_counter()
        state = self.migrate_legacy_install()
        package = self.check_update(state)
        if package is not None:
            try:
                staging = self.stage_package(package)
                self.self_test(staging)
                installed = self.install_runtime(staging, package)
                state = self._switch_state(state, package)
                try:
                    self.launch_runtime(state)
                except Exception:
                    state = self.rollback(state)
                    self.launch_runtime(state)
                    return {"status": "ROLLED_BACK", "state": state}
                if self._last_launch_handoff:
                    return {"status": "HANDED_OFF", "state": state}
                state["last_known_good_build_id"] = package.build_id
                state = self._state_payload(
                    app_version=package.app_version,
                    current_build_id=package.build_id,
                    previous_build_id=str(state.get("previous_build_id", "")),
                    last_known_good_build_id=package.build_id,
                )
                self._write_json_atomic(self.current_path, state)
                self._log(f"UPDATE_OK build_id={package.build_id}")
                return {"status": "UPDATED", "state": state, "runtime": installed}
            except Exception as exc:
                self._log(f"UPDATE_REJECTED error={type(exc).__name__}: {exc}", level=logging.WARNING)
        self.launch_runtime(state)
        self.metrics["TOTAL_UPDATE_MS"] = int((time.perf_counter() - started) * 1000)
        return {"status": "HANDED_OFF" if self._last_launch_handoff else "STARTED", "state": state}


__all__ = ["CURRENT_FILE", "LAUNCHER_MANAGED_ENV", "Launcher", "UpdatePackage"]
