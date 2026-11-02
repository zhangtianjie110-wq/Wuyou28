"""Guarded maintenance executor for Wuyou28 build 3870DD908C6FD4D5179D5F11.

Read-only modes never create files. Mutating modes require an exact confirmation
token, a completed backup, a quiescent production process set, and zero queue
rows in PROCESSING state. The tool never stops or kills a process.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Iterable, Mapping
from uuid import uuid4
import zipfile


class MaintenanceError(RuntimeError):
    """A maintenance invariant was not satisfied."""


class MaintenanceBlocked(MaintenanceError):
    """Production is not in a state where mutation is allowed."""


class RollbackFailed(MaintenanceError):
    """Automatic rollback could not re-establish every saved invariant."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def copy_file_bytes(source: Path, destination: Path) -> None:
    """Copy file contents without Windows CopyFile2 path-length restrictions."""
    with source.open("rb") as input_stream, destination.open("xb") as output_stream:
        shutil.copyfileobj(input_stream, output_stream, length=1024 * 1024)


def canonical_json(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise MaintenanceError(f"JSON object required: {path}")
    return value


def safe_relative_path(value: str) -> str:
    path = PurePosixPath(str(value))
    if not value or path.is_absolute() or "\\" in value or ":" in value:
        raise MaintenanceError(f"unsafe relative path: {value!r}")
    if any(part in {"", ".", ".."} for part in path.parts):
        raise MaintenanceError(f"unsafe relative path: {value!r}")
    return path.as_posix()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def local_stamp() -> str:
    return datetime.now().astimezone().strftime("%Y%m%d_%H%M%S_%f%z")


@dataclass(frozen=True)
class Settings:
    project_root: Path
    config_path: Path
    build_id: str
    current_build_id: str
    app_version: str
    install_root: Path
    external_root: Path
    candidate_bundle_zip: Path
    candidate_bundle_sha256: str
    candidate_bundle_manifest: Path
    candidate_bundle_manifest_sha256: str
    candidate_runtime_manifest_member: str
    candidate_external_manifest_member: str
    runtime_payload_zip: Path
    runtime_payload_manifest: Path
    current_external_manifest: Path
    candidate_external_manifest: Path
    candidate_external_tree: Path
    installer_script: Path
    installer_sha256: str
    executor_sha256: str
    verifier_script: Path
    verifier_sha256: str
    backup_root: Path
    frozen_algorithm_hash: str
    external_engine_policy: str = "update"
    candidate_launcher: Path | None = None
    candidate_launcher_sha256: str = ""
    candidate_launcher_member: str = ""

    @classmethod
    def load(cls, config_path: Path, project_root: Path | None = None) -> "Settings":
        config_path = config_path.resolve()
        raw = read_json(config_path)
        root = Path(project_root or config_path.parents[1]).resolve()

        def resolve(value: str) -> Path:
            candidate = Path(value)
            return candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()

        expected = str(raw["build_id"])
        if not expected or len(expected) != 24 or any(c not in "0123456789ABCDEF" for c in expected):
            raise MaintenanceError("configured build_id is invalid")
        external_engine_policy = str(raw.get("external_engine_policy", "update")).strip().lower()
        if external_engine_policy not in {"update", "preserve"}:
            raise MaintenanceError("configured external_engine_policy must be update or preserve")
        launcher_values = (
            raw.get("candidate_launcher"),
            raw.get("candidate_launcher_sha256"),
            raw.get("candidate_launcher_member"),
        )
        if any(launcher_values) and not all(launcher_values):
            raise MaintenanceError("candidate launcher path, SHA256, and bundle member must be configured together")
        return cls(
            project_root=root,
            config_path=config_path,
            build_id=expected,
            current_build_id=str(raw["current_build_id"]),
            app_version=str(raw["app_version"]),
            install_root=resolve(raw["install_root"]),
            external_root=resolve(raw["external_root"]),
            candidate_bundle_zip=resolve(raw["candidate_bundle_zip"]),
            candidate_bundle_sha256=str(raw["candidate_bundle_sha256"]).upper(),
            candidate_bundle_manifest=resolve(raw["candidate_bundle_manifest"]),
            candidate_bundle_manifest_sha256=str(raw["candidate_bundle_manifest_sha256"]).upper(),
            candidate_runtime_manifest_member=safe_relative_path(
                str(raw["candidate_runtime_manifest_member"])
            ),
            candidate_external_manifest_member=safe_relative_path(
                str(raw["candidate_external_manifest_member"])
            ),
            runtime_payload_zip=resolve(raw["runtime_payload_zip"]),
            runtime_payload_manifest=resolve(raw["runtime_payload_manifest"]),
            current_external_manifest=resolve(raw["current_external_manifest"]),
            candidate_external_manifest=resolve(raw["candidate_external_manifest"]),
            candidate_external_tree=resolve(raw["candidate_external_tree"]),
            installer_script=resolve(raw["installer_script"]),
            installer_sha256=str(raw["installer_sha256"]).upper(),
            executor_sha256=str(raw["executor_sha256"]).upper(),
            verifier_script=resolve(raw["verifier_script"]),
            verifier_sha256=str(raw["verifier_sha256"]).upper(),
            backup_root=resolve(raw["backup_root"]),
            frozen_algorithm_hash=str(raw["frozen_algorithm_hash"]).lower(),
            external_engine_policy=external_engine_policy,
            candidate_launcher=resolve(str(raw["candidate_launcher"])) if raw.get("candidate_launcher") else None,
            candidate_launcher_sha256=str(raw.get("candidate_launcher_sha256", "")).upper(),
            candidate_launcher_member=(
                safe_relative_path(str(raw["candidate_launcher_member"]))
                if raw.get("candidate_launcher_member")
                else ""
            ),
        )


@dataclass(frozen=True)
class ProcessRecord:
    pid: int
    parent_pid: int
    name: str
    executable: str
    command_line: str


class WindowsProcessInspector:
    """Read the Windows process table without controlling any process."""

    _COMMAND = (
        "$p=Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name,"
        "ExecutablePath,CommandLine; $p | ConvertTo-Json -Compress -Depth 3"
    )

    def list(self) -> list[ProcessRecord]:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", self._COMMAND],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
        if result.returncode != 0:
            raise MaintenanceError(f"process inventory failed: {result.stderr.strip()}")
        raw = json.loads(result.stdout or "[]")
        rows = raw if isinstance(raw, list) else [raw]
        return [
            ProcessRecord(
                pid=int(row.get("ProcessId") or 0),
                parent_pid=int(row.get("ParentProcessId") or 0),
                name=str(row.get("Name") or ""),
                executable=str(row.get("ExecutablePath") or ""),
                command_line=str(row.get("CommandLine") or ""),
            )
            for row in rows
            if isinstance(row, dict)
        ]


class InstallerRunner:
    def run(self, settings: Settings, diagnostic_path: Path) -> subprocess.CompletedProcess[str]:
        environment = os.environ.copy()
        environment["WUYOU28_HELPER_DIAG_PATH"] = str(diagnostic_path)
        return subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(settings.installer_script),
                "-SourceRoot",
                str(settings.install_root),
                "-InstallRoot",
                str(settings.install_root),
                "-BuildId",
                settings.build_id,
                "-Version",
                settings.app_version,
                "-RuntimeZip",
                str(settings.install_root / ".runtime_payload" / "runtime_payload.zip"),
                "-RuntimePayloadManifest",
                str(settings.install_root / ".runtime_payload" / "runtime_payload_manifest.json"),
            ],
            capture_output=True,
            text=True,
            errors="replace",
            env=environment,
            check=False,
        )


class LauncherRunner:
    def start(self, launcher: Path, install_root: Path) -> int:
        environment = os.environ.copy()
        environment["WUYOU28_UPDATE_URL"] = ""
        process = subprocess.Popen([str(launcher)], cwd=str(install_root), env=environment)
        return int(process.pid)


class WindowsAdministratorChecker:
    """Fail closed when the effective Windows token cannot be established."""

    def is_administrator(self) -> bool:
        if os.name != "nt":
            raise MaintenanceBlocked("administrator token check is only supported on Windows")
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception as exc:
            raise MaintenanceBlocked(f"administrator token check failed: {exc}") from exc


def classify_processes(records: Iterable[ProcessRecord]) -> dict[str, list[ProcessRecord]]:
    groups = {"gui": [], "launcher": [], "local_v2": [], "production_loop": [], "run_once": []}
    for record in records:
        name = record.name.lower()
        command = record.command_line.lower()
        if name == "wuyou28launcher.exe":
            groups["launcher"].append(record)
        if name == "无忧28.exe" or record.executable.lower().endswith("\\无忧28.exe"):
            groups["gui"].append(record)
        if "vip100_local_engine.cli" in command and "run-loop" in command:
            groups["local_v2"].append(record)
        if "vip100_production_v2.py" in command and "run-loop" in command:
            groups["production_loop"].append(record)
        if "vip100_production_v2.py" in command and "run-once" in command:
            groups["run_once"].append(record)
    return groups


def process_summary(groups: Mapping[str, list[ProcessRecord]]) -> dict[str, list[dict[str, Any]]]:
    return {
        name: [
            {
                "pid": item.pid,
                "parent_pid": item.parent_pid,
                "name": item.name,
                "executable": item.executable,
            }
            for item in values
        ]
        for name, values in groups.items()
    }


def queue_snapshot(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise MaintenanceBlocked(f"queue database is missing: {path}")
    connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        if int(connection.execute("PRAGMA query_only").fetchone()[0]) != 1:
            raise MaintenanceBlocked("queue connection is not query-only")
        connection.execute("BEGIN")
        rows = connection.execute("SELECT state, COUNT(*) AS count FROM issue_queue GROUP BY state").fetchall()
        counts = {str(row["state"]): int(row["count"]) for row in rows}
        total = int(connection.execute("SELECT COUNT(*) FROM issue_queue").fetchone()[0])
        connection.rollback()
    finally:
        connection.close()
    return {"path": str(path), "counts": counts, "total": total, "read_at": utc_now()}


def state_summary(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise MaintenanceBlocked(f"state file is missing; task state is unknown: {path}")
    state = read_json(path)
    return {
        "path": str(path),
        "status": state.get("status"),
        "pid": state.get("pid"),
        "updated_at": state.get("updated_at"),
        "last_action": state.get("last_action"),
        "latest_local_issue": state.get("latest_local_issue"),
        "algorithm_count": state.get("algorithm_count"),
        "algorithm_hash": state.get("algorithm_hash"),
        "hash_status": state.get("hash_status"),
        "vip100_v2_status": state.get("vip100_v2_status"),
        "has_error": bool(state.get("error")),
    }


def verify_file(path: Path, expected_sha256: str, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise MaintenanceError(f"{label} is missing: {path}")
    actual = sha256_file(path)
    if actual != expected_sha256.upper():
        raise MaintenanceError(f"{label} SHA256 mismatch: expected {expected_sha256}, got {actual}")
    return {"path": str(path), "size": path.stat().st_size, "sha256": actual}


def verify_zip_entries(path: Path, entries: Iterable[Mapping[str, Any]]) -> None:
    expected = {safe_relative_path(str(item["relative_path"])): item for item in entries}
    with zipfile.ZipFile(path) as archive:
        files = [item for item in archive.infolist() if not item.is_dir()]
        names = [safe_relative_path(item.filename) for item in files]
        if len(names) != len(set(names)):
            raise MaintenanceError(f"duplicate ZIP path: {path}")
        if set(names) != set(expected):
            missing = sorted(set(expected) - set(names))
            extra = sorted(set(names) - set(expected))
            raise MaintenanceError(f"ZIP file set mismatch missing={missing} extra={extra}")
        for item, name in zip(files, names):
            record = expected[name]
            digest = hashlib.sha256()
            size = 0
            with archive.open(item) as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    size += len(chunk)
                    digest.update(chunk)
            if size != int(record["size"]):
                raise MaintenanceError(f"ZIP size mismatch: {name}")
            if digest.hexdigest().upper() != str(record["sha256"]).upper():
                raise MaintenanceError(f"ZIP SHA256 mismatch: {name}")


def verify_tree(root: Path, entries: Iterable[Mapping[str, Any]]) -> None:
    expected = {safe_relative_path(str(item["relative_path"])): item for item in entries}
    actual: set[str] = set()
    if not root.is_dir():
        raise MaintenanceError(f"tree is missing: {root}")
    for path in root.rglob("*"):
        if path.is_symlink():
            raise MaintenanceError(f"symlink/reparse entry is forbidden: {path}")
        if path.is_file():
            relative = path.relative_to(root).as_posix()
            actual.add(relative)
    if actual != set(expected):
        raise MaintenanceError(
            f"tree file set mismatch missing={sorted(set(expected)-actual)} extra={sorted(actual-set(expected))}"
        )
    for relative, record in expected.items():
        path = root.joinpath(*PurePosixPath(relative).parts)
        if path.stat().st_size != int(record["size"]):
            raise MaintenanceError(f"tree size mismatch: {relative}")
        if sha256_file(path) != str(record["sha256"]).upper():
            raise MaintenanceError(f"tree SHA256 mismatch: {relative}")


def indexed_entries(entries: Iterable[Mapping[str, Any]], *, label: str) -> dict[str, Mapping[str, Any]]:
    indexed: dict[str, Mapping[str, Any]] = {}
    for entry in entries:
        relative = safe_relative_path(str(entry["relative_path"]))
        if relative in indexed:
            raise MaintenanceError(f"duplicate {label} path: {relative}")
        indexed[relative] = entry
    return indexed


def assert_entry_matches(
    entry: Mapping[str, Any] | None,
    path: Path,
    *,
    label: str,
) -> dict[str, Any]:
    if entry is None:
        raise MaintenanceError(f"{label} is not bound by the candidate bundle manifest")
    actual = verify_file(path, str(entry["sha256"]), label)
    if actual["size"] != int(entry["size"]):
        raise MaintenanceError(f"{label} size mismatch")
    return actual


def atomic_replace_from(source: Path, target: Path) -> None:
    if not source.is_file():
        raise MaintenanceError(f"atomic source is missing: {source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{uuid4().hex}.installing")
    try:
        with source.open("rb") as incoming, temporary.open("xb") as outgoing:
            shutil.copyfileobj(incoming, outgoing, 1024 * 1024)
            outgoing.flush()
            os.fsync(outgoing.fileno())
        if sha256_file(temporary) != sha256_file(source):
            raise MaintenanceError(f"atomic staging hash mismatch: {target}")
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            temporary.unlink()


_FILE_ATTRIBUTE_READONLY = 0x00000001
_INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF


def get_windows_file_attributes(path: Path) -> int | None:
    """Return exact Windows file attributes, or None on non-Windows hosts."""
    if os.name != "nt":
        return None
    get_attributes = ctypes.windll.kernel32.GetFileAttributesW
    get_attributes.argtypes = [ctypes.c_wchar_p]
    get_attributes.restype = ctypes.c_uint32
    ctypes.set_last_error(0)
    attributes = int(get_attributes(str(path.resolve())))
    if attributes == _INVALID_FILE_ATTRIBUTES:
        raise ctypes.WinError(ctypes.get_last_error())
    return attributes


def set_windows_file_attributes(path: Path, attributes: int) -> None:
    """Set attributes for one explicit Windows path; do nothing off Windows."""
    if os.name != "nt":
        return
    set_attributes = ctypes.windll.kernel32.SetFileAttributesW
    set_attributes.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32]
    set_attributes.restype = ctypes.c_int
    ctypes.set_last_error(0)
    if not set_attributes(str(path.resolve()), int(attributes)):
        raise ctypes.WinError(ctypes.get_last_error())


def finalize_backup_directory(incomplete: Path, final: Path) -> None:
    """Commit one verified backup despite transient Windows scanner handles."""
    for attempt in range(10):
        try:
            os.replace(incomplete, final)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.05)


class MaintenanceTool:
    def __init__(
        self,
        settings: Settings,
        *,
        process_inspector: Any | None = None,
        installer_runner: Any | None = None,
        launcher_runner: Any | None = None,
        administrator_checker: Any | None = None,
        replace_file: Callable[[Path, Path], None] = atomic_replace_from,
        copy_file: Callable[[Path, Path], None] | None = None,
    ) -> None:
        self.settings = settings
        self.process_inspector = process_inspector or WindowsProcessInspector()
        self.installer_runner = installer_runner or InstallerRunner()
        self.launcher_runner = launcher_runner or LauncherRunner()
        self.administrator_checker = administrator_checker or WindowsAdministratorChecker()
        self.replace_file = replace_file
        self.copy_file = copy_file or copy_file_bytes

    @property
    def state_path(self) -> Path:
        return self.settings.external_root / "data" / "vip100_production_v2" / "state.json"

    @property
    def default_queue_path(self) -> Path:
        return self.settings.external_root / "data" / "vip100_production_v2" / "issue_queue.sqlite3"

    @property
    def current_path(self) -> Path:
        return self.settings.install_root / "current.json"

    @property
    def launcher_path(self) -> Path:
        return self.settings.install_root / "Wuyou28Launcher.exe"

    @property
    def payload_paths(self) -> tuple[Path, Path]:
        root = self.settings.install_root / ".runtime_payload"
        return root / "runtime_payload.zip", root / "runtime_payload_manifest.json"

    @property
    def current_backup_path(self) -> Path:
        return self.settings.install_root / "current.json.bak"

    def assert_administrator(self) -> None:
        try:
            allowed = bool(self.administrator_checker.is_administrator())
        except MaintenanceBlocked:
            raise
        except Exception as exc:
            raise MaintenanceBlocked(f"administrator token check failed: {exc}") from exc
        if not allowed:
            raise MaintenanceBlocked("administrator privileges required before maintenance")

    def _load_verifier(self) -> Any:
        spec = importlib.util.spec_from_file_location("wuyou28_external_manifest_verifier", self.settings.verifier_script)
        if spec is None or spec.loader is None:
            raise MaintenanceError("cannot load external manifest verifier")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def verify_dependencies(self) -> dict[str, Any]:
        return {
            "executor": verify_file(Path(__file__).resolve(), self.settings.executor_sha256, "maintenance executor"),
            "installer": verify_file(self.settings.installer_script, self.settings.installer_sha256, "installer"),
            "external_manifest_verifier": verify_file(
                self.settings.verifier_script, self.settings.verifier_sha256, "external manifest verifier"
            ),
        }

    def verify_candidate(self) -> dict[str, Any]:
        bundle = verify_file(
            self.settings.candidate_bundle_zip,
            self.settings.candidate_bundle_sha256,
            "candidate bundle",
        )
        bundle_manifest_file = verify_file(
            self.settings.candidate_bundle_manifest,
            self.settings.candidate_bundle_manifest_sha256,
            "candidate bundle manifest",
        )
        bundle_manifest = read_json(self.settings.candidate_bundle_manifest)
        if str(bundle_manifest.get("build_id")) != self.settings.build_id:
            raise MaintenanceError("candidate bundle build id mismatch")
        if str(bundle_manifest.get("zip_sha256") or "").upper() != self.settings.candidate_bundle_sha256:
            raise MaintenanceError("candidate bundle manifest is not bound to the configured ZIP")
        if int(bundle_manifest.get("file_count") or -1) != len(bundle_manifest.get("files") or []):
            raise MaintenanceError("candidate bundle manifest file count mismatch")
        verify_zip_entries(self.settings.candidate_bundle_zip, bundle_manifest.get("files") or [])
        outer_entries = indexed_entries(bundle_manifest.get("files") or [], label="candidate bundle manifest")
        candidate_launcher: dict[str, Any] | None = None
        if self.settings.candidate_launcher is not None:
            candidate_launcher = verify_file(
                self.settings.candidate_launcher,
                self.settings.candidate_launcher_sha256,
                "candidate Launcher",
            )
            assert_entry_matches(
                outer_entries.get(self.settings.candidate_launcher_member),
                self.settings.candidate_launcher,
                label="candidate Launcher bundle member",
            )

        runtime_manifest = read_json(self.settings.runtime_payload_manifest)
        runtime_manifest_file = assert_entry_matches(
            outer_entries.get(self.settings.candidate_runtime_manifest_member),
            self.settings.runtime_payload_manifest,
            label="runtime payload manifest candidate member",
        )
        if str(runtime_manifest.get("build_id")) != self.settings.build_id:
            raise MaintenanceError("runtime payload build id mismatch")
        verify_file(
            self.settings.runtime_payload_zip,
            str(runtime_manifest["zip_sha256"]),
            "runtime payload ZIP",
        )
        verify_zip_entries(self.settings.runtime_payload_zip, runtime_manifest.get("files") or [])
        runtime_entries = indexed_entries(runtime_manifest.get("files") or [], label="runtime payload manifest")
        runtime_prefix = f"runtime/{self.settings.build_id}/"
        outer_runtime = {
            relative.removeprefix(runtime_prefix): entry
            for relative, entry in outer_entries.items()
            if relative.startswith(runtime_prefix)
        }
        if set(runtime_entries) != set(outer_runtime):
            raise MaintenanceError("runtime payload is not the Runtime tree bound by the candidate bundle")
        for relative, entry in runtime_entries.items():
            outer = outer_runtime[relative]
            if int(entry["size"]) != int(outer["size"]) or str(entry["sha256"]).upper() != str(
                outer["sha256"]
            ).upper():
                raise MaintenanceError(f"runtime candidate binding mismatch: {relative}")

        verifier = self._load_verifier()
        candidate_external = verifier.load_manifest(self.settings.candidate_external_manifest)
        external_manifest_file = assert_entry_matches(
            outer_entries.get(self.settings.candidate_external_manifest_member),
            self.settings.candidate_external_manifest,
            label="external engine manifest candidate member",
        )
        external_report = verifier.verify_staging_tree(
            self.settings.candidate_external_tree, candidate_external, allow_extra=False
        )
        if not external_report.get("ok"):
            raise MaintenanceError(f"candidate external engine verification failed: {external_report.get('errors')}")
        external_entries = {
            safe_relative_path(str(entry["path"])): entry for entry in candidate_external.get("entries") or []
        }
        outer_external = {
            relative.removeprefix("vip100/"): entry
            for relative, entry in outer_entries.items()
            if relative.startswith("vip100/")
        }
        if set(external_entries) != set(outer_external):
            raise MaintenanceError("external engine tree is not bound by the candidate bundle")
        for relative, entry in external_entries.items():
            outer = outer_external[relative]
            if int(entry["size"]) != int(outer["size"]) or str(entry["sha256"]).upper() != str(
                outer["sha256"]
            ).upper():
                raise MaintenanceError(f"external engine candidate binding mismatch: {relative}")
        external_change: dict[str, Any] = {}
        candidate_engine_sha256: str | None = None
        if self.settings.external_engine_policy == "preserve":
            current_manifest_file = verify_file(
                self.settings.current_external_manifest,
                sha256_file(self.settings.current_external_manifest),
                "current external engine manifest",
            )
            if external_manifest_file["sha256"] != current_manifest_file["sha256"]:
                raise MaintenanceError("preserve policy requires the candidate external manifest to match the current manifest")
            formal_report = verifier.verify_staging_tree(
                self.settings.external_root, candidate_external, allow_extra=True
            )
            if not formal_report.get("ok"):
                raise MaintenanceError(
                    f"preserved formal external engine verification failed: {formal_report.get('errors')}"
                )
        else:
            change_control = candidate_external.get("change_control")
            if not isinstance(change_control, dict):
                raise MaintenanceError("candidate external engine change_control is missing")
            external_change = dict(change_control)
            candidate_engine_sha256 = str(change_control["candidate_sha256"]).upper()
        return {
            "bundle": bundle,
            "bundle_manifest": bundle_manifest_file,
            "bundle_file_count": int(bundle_manifest.get("file_count") or 0),
            "runtime_payload_file_count": int(runtime_manifest.get("file_count") or 0),
            "external_engine_file_count": len(candidate_external.get("entries") or []),
            "runtime_manifest": runtime_manifest_file,
            "runtime_zip_sha256": str(runtime_manifest["zip_sha256"]).upper(),
            "external_manifest": external_manifest_file,
            "external_change": external_change,
            "candidate_engine_sha256": candidate_engine_sha256,
            "external_engine_policy": self.settings.external_engine_policy,
            "candidate_launcher": candidate_launcher,
        }

    def _verify_expected_external_engine(self) -> None:
        if self.settings.external_engine_policy == "preserve":
            self.verify_formal_external()
            return
        change = read_json(self.settings.candidate_external_manifest)["change_control"]
        target = self.settings.external_root / str(change["path"])
        if not target.is_file() or sha256_file(target) != str(change["candidate_sha256"]).upper():
            raise MaintenanceBlocked("candidate external engine hash mismatch")

    def verify_formal_external(self) -> dict[str, Any]:
        verifier = self._load_verifier()
        manifest = verifier.load_manifest(self.settings.current_external_manifest)
        report = verifier.verify_staging_tree(self.settings.external_root, manifest, allow_extra=True)
        if not report.get("ok"):
            raise MaintenanceError(f"formal external engine verification failed: {report.get('errors')}")
        return {"verified": len(report.get("verified") or []), "manifest": str(self.settings.current_external_manifest)}

    def verify_formal_installation(self) -> dict[str, Any]:
        current = read_json(self.current_path)
        build_id = str(current.get("current_build_id") or "")
        if build_id != self.settings.current_build_id:
            raise MaintenanceError(f"formal pointer mismatch: expected {self.settings.current_build_id}, got {build_id}")
        runtime = self.settings.install_root / "runtime" / build_id
        if not runtime.is_dir():
            raise MaintenanceError(f"formal Runtime is missing: {runtime}")
        launcher = {
            "path": str(self.launcher_path),
            "sha256": sha256_file(self.launcher_path) if self.launcher_path.is_file() else None,
        }
        if launcher["sha256"] is None:
            raise MaintenanceError(f"formal Launcher is missing: {self.launcher_path}")
        runtime_payload = {
            "path": str(self.payload_paths[0]),
            "sha256": sha256_file(self.payload_paths[0]) if self.payload_paths[0].is_file() else None,
        }
        if runtime_payload["sha256"] is None:
            raise MaintenanceError(f"formal runtime payload is missing: {self.payload_paths[0]}")
        payload_manifest = read_json(self.payload_paths[1])
        manifest_hash = sha256_file(self.payload_paths[1])
        if str(payload_manifest.get("build_id")) != build_id:
            raise MaintenanceError("formal runtime payload manifest build id mismatch")
        return {
            "build_id": build_id,
            "runtime_path": str(runtime),
            "runtime_payload_manifest_sha256": manifest_hash,
            "launcher": launcher,
            "runtime_payload": runtime_payload,
        }

    def production_snapshot(self) -> dict[str, Any]:
        state = state_summary(self.state_path)
        queue_path = self.default_queue_path
        state_document = read_json(self.state_path)
        configured_queue = ((state_document.get("forward_gap_prevention") or {}).get("queue_path"))
        if configured_queue:
            queue_path = Path(str(configured_queue))
        queue = queue_snapshot(queue_path)
        groups = classify_processes(self.process_inspector.list())
        return {"state": state, "queue": queue, "processes": process_summary(groups)}

    def assert_quiescent(self) -> dict[str, Any]:
        snapshot = self.production_snapshot()
        active = {
            name: rows
            for name, rows in snapshot["processes"].items()
            if name in {"gui", "launcher", "local_v2", "production_loop", "run_once"} and rows
        }
        if active:
            raise MaintenanceBlocked(f"production processes are still present: {sorted(active)}")
        processing = int(snapshot["queue"]["counts"].get("PROCESSING", 0))
        if processing != 0:
            raise MaintenanceBlocked(f"queue still has PROCESSING tasks: {processing}")
        return snapshot

    def preflight(self) -> dict[str, Any]:
        checks: dict[str, Any] = {}
        blockers: list[str] = []
        try:
            current = read_json(self.current_path)
            if str(current.get("current_build_id")) != self.settings.current_build_id:
                raise MaintenanceError("formal current build mismatch")
            checks["formal_pointer"] = {"status": "PASS", "build_id": current.get("current_build_id")}
        except Exception as exc:
            checks["formal_pointer"] = {"status": "BLOCKED", "error": str(exc)}
            blockers.append(str(exc))
        for name, operation in (
            ("dependencies", self.verify_dependencies),
            ("candidate", self.verify_candidate),
            ("formal_installation", self.verify_formal_installation),
            ("formal_external", self.verify_formal_external),
            ("production", self.production_snapshot),
        ):
            try:
                checks[name] = {"status": "PASS", "evidence": operation()}
            except Exception as exc:
                checks[name] = {"status": "BLOCKED", "error": str(exc)}
                blockers.append(str(exc))
        production = checks.get("production", {}).get("evidence") or {}
        processes = production.get("processes") or {}
        active = [name for name, rows in processes.items() if rows]
        if active:
            blockers.append(f"production processes present: {active}")
        processing = int(((production.get("queue") or {}).get("counts") or {}).get("PROCESSING", 0))
        if processing:
            blockers.append(f"queue PROCESSING={processing}")
        return {
            "mode": "preflight",
            "status": "PASS" if not blockers else "BLOCKED",
            "maintenance_ready": not blockers,
            "checks": checks,
            "blockers": blockers,
            "read_only": True,
        }

    @staticmethod
    def _require_confirmation(actual: str | None, expected: str) -> None:
        if actual != expected:
            raise MaintenanceBlocked(f"explicit confirmation required: {expected}")

    def _copy_record(self, source: Path, destination: Path, role: str) -> dict[str, Any]:
        if not source.is_file():
            raise MaintenanceError(f"backup source is missing: {source}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            raise MaintenanceError(f"backup destination already exists: {destination}")
        source_hash = sha256_file(source)
        self.copy_file(source, destination)
        if sha256_file(destination) != source_hash:
            raise MaintenanceError(f"backup hash mismatch: {source}")
        return {
            "role": role,
            "source": str(source),
            "backup_relative_path": destination.as_posix(),
            "size": source.stat().st_size,
            "sha256": source_hash,
        }

    def backup(self, confirmation: str | None) -> dict[str, Any]:
        self._require_confirmation(confirmation, f"{self.settings.build_id}:BACKUP")
        self.assert_administrator()
        return self._backup_locked()

    def _backup_locked(self) -> dict[str, Any]:
        snapshot = self.assert_quiescent()
        self._assert_no_unresolved_rollback_locks()
        self.verify_dependencies()
        self.verify_candidate()
        self.verify_formal_external()
        current = read_json(self.current_path)
        if str(current.get("current_build_id")) != self.settings.current_build_id:
            raise MaintenanceBlocked("formal pointer changed before backup")

        self.settings.backup_root.mkdir(parents=True, exist_ok=True)
        # Keep the directory component short enough for deep external-engine
        # paths on Windows. The manifest still records the complete Build ID.
        backup_stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S")
        backup_id = f"w28-{backup_stamp}-{uuid4().hex[:8]}"
        incomplete = self.settings.backup_root / f"{backup_id}.incomplete"
        final = self.settings.backup_root / backup_id
        incomplete.mkdir(exist_ok=False)
        records: list[dict[str, Any]] = []
        try:
            fixed = [
                (self.current_path, Path("install/current.json"), "current_pointer"),
                (self.current_backup_path, Path("install/current.json.bak"), "current_pointer_backup"),
                (self.launcher_path, Path("install/Wuyou28Launcher.exe"), "launcher"),
                (self.payload_paths[0], Path("install/.runtime_payload/runtime_payload.zip"), "runtime_payload_zip"),
                (
                    self.payload_paths[1],
                    Path("install/.runtime_payload/runtime_payload_manifest.json"),
                    "runtime_payload_manifest",
                ),
                (self.settings.current_external_manifest, Path("evidence/external_engine_manifest.json"), "external_manifest"),
            ]
            for source, relative, role in fixed:
                record = self._copy_record(source, incomplete / relative, role)
                record["backup_relative_path"] = relative.as_posix()
                records.append(record)

            external_manifest = read_json(self.settings.current_external_manifest)
            for entry in external_manifest.get("entries") or []:
                relative = safe_relative_path(str(entry["path"]))
                source = self.settings.external_root.joinpath(*PurePosixPath(relative).parts)
                backup_relative = Path("external_engine") / Path(*PurePosixPath(relative).parts)
                record = self._copy_record(source, incomplete / backup_relative, "external_engine_file")
                record["backup_relative_path"] = backup_relative.as_posix()
                record["manifest_relative_path"] = relative
                records.append(record)

            payload = {
                "schema": 2,
                "status": "COMPLETE",
                "backup_id": backup_id,
                "created_at": utc_now(),
                "build_before": self.settings.current_build_id,
                "candidate_build": self.settings.build_id,
                "production_snapshot": snapshot,
                "files": records,
            }
            manifest_path = incomplete / "backup_manifest.json"
            manifest_path.write_bytes(canonical_json(payload))
            manifest_hash = sha256_file(manifest_path)
            (incomplete / "backup_manifest.sha256").write_text(manifest_hash + "  backup_manifest.json\n", encoding="ascii")
            finalize_backup_directory(incomplete, final)
            return {
                "mode": "backup",
                "status": "PASS",
                "backup_dir": str(final),
                "manifest_sha256": manifest_hash,
                "file_count": len(records),
            }
        except Exception as exc:
            try:
                (incomplete / "backup_failure.json").write_bytes(
                    canonical_json({"status": "FAILED", "recorded_at": utc_now(), "error": f"{type(exc).__name__}: {exc}"})
                )
            except Exception:
                pass
            raise

    def _load_backup(self, backup_dir: Path) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
        backup_dir = backup_dir.resolve()
        if backup_dir.name.endswith(".incomplete"):
            raise MaintenanceBlocked("incomplete backup cannot be used")
        manifest_path = backup_dir / "backup_manifest.json"
        hash_path = backup_dir / "backup_manifest.sha256"
        if not manifest_path.is_file() or not hash_path.is_file():
            raise MaintenanceBlocked("backup manifest or hash is missing")
        expected = hash_path.read_text(encoding="ascii").split()[0].upper()
        if sha256_file(manifest_path) != expected:
            raise MaintenanceBlocked("backup manifest hash mismatch")
        manifest = read_json(manifest_path)
        if (
            manifest.get("schema") not in {1, 2}
            or manifest.get("status") != "COMPLETE"
            or manifest.get("candidate_build") != self.settings.build_id
        ):
            raise MaintenanceBlocked("backup identity/status mismatch")
        records: dict[str, dict[str, Any]] = {}
        relative_paths: set[str] = set()
        for record in manifest.get("files") or []:
            relative = safe_relative_path(str(record["backup_relative_path"]))
            if relative in relative_paths:
                raise MaintenanceBlocked(f"duplicate backup path: {relative}")
            relative_paths.add(relative)
            path = backup_dir.joinpath(*PurePosixPath(relative).parts)
            if (
                not path.is_file()
                or path.stat().st_size != int(record["size"])
                or sha256_file(path) != str(record["sha256"]).upper()
            ):
                raise MaintenanceBlocked(f"backup file verification failed: {relative}")
            key = str(record["role"]) + ":" + str(record.get("manifest_relative_path") or relative)
            if key in records:
                raise MaintenanceBlocked(f"duplicate backup role key: {key}")
            records[key] = record
        return manifest, records

    @staticmethod
    def _append_journal(backup_dir: Path, event: str, **fields: Any) -> None:
        payload = {"timestamp": utc_now(), "event": event, **fields}
        with (backup_dir / "maintenance_journal.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
            stream.flush()
            os.fsync(stream.fileno())

    def _rollback_lock_path(self, backup_dir: Path) -> Path:
        identity = hashlib.sha256(str(backup_dir.resolve()).casefold().encode("utf-8")).hexdigest()[:24]
        return self.settings.backup_root / "_rollback_locks" / f"{identity}.json"

    @contextmanager
    def _exclusive_operation(self) -> Iterable[None]:
        """Serialize cooperating write modes; a stale guard fails closed."""
        guard = self.settings.backup_root / "_maintenance_operation.lock"
        guard.parent.mkdir(parents=True, exist_ok=True)
        acquired = False
        try:
            with guard.open("x", encoding="utf-8") as stream:
                acquired = True
                stream.write(
                    json.dumps(
                        {"schema": 1, "pid": os.getpid(), "created_at": utc_now()},
                        ensure_ascii=False,
                        sort_keys=True,
                    )
                    + "\n"
                )
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError as exc:
            raise MaintenanceBlocked(f"another maintenance operation or stale guard exists: {guard}") from exc
        try:
            yield
        finally:
            if acquired and guard.is_file():
                try:
                    guard.unlink()
                except OSError:
                    pass

    def _assert_no_unresolved_rollback_locks(self) -> None:
        locked = [path for path, state in self._read_all_rollback_locks() if state.get("status") == "LOCKED"]
        if locked:
            raise MaintenanceBlocked(f"unresolved rollback failure lock: {locked}")

    def _rollback_diagnostic_path(self, event: str) -> Path:
        stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S_%f")
        return self.settings.backup_root / "_rollback_diagnostics" / f"{stamp}-{uuid4().hex[:8]}-{event}.json"

    @staticmethod
    def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{uuid4().hex}.installing")
        try:
            with temporary.open("xb") as stream:
                stream.write(canonical_json(dict(payload)))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if temporary.exists():
                temporary.unlink()

    @staticmethod
    def _write_json_exclusive(path: Path, payload: Mapping[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(canonical_json(dict(payload)))
            stream.flush()
            os.fsync(stream.fileno())

    def _read_rollback_lock(self, backup_dir: Path) -> dict[str, Any] | None:
        path = self._rollback_lock_path(backup_dir)
        if not path.exists():
            return None
        try:
            state = read_json(path)
        except Exception as exc:
            raise MaintenanceBlocked(f"rollback lock cannot be read reliably: {exc}") from exc
        if (
            state.get("schema") != 1
            or state.get("status") not in {"LOCKED", "RESOLVED"}
            or str(state.get("backup_dir")) != str(backup_dir.resolve())
        ):
            raise MaintenanceBlocked("rollback lock has an invalid identity or status")
        return state

    def _read_all_rollback_locks(self) -> list[tuple[Path, dict[str, Any]]]:
        root = self.settings.backup_root / "_rollback_locks"
        if not root.exists():
            return []
        if not root.is_dir():
            raise MaintenanceBlocked("rollback lock store is not a directory")
        locks: list[tuple[Path, dict[str, Any]]] = []
        for path in sorted(root.glob("*.json")):
            try:
                state = read_json(path)
            except Exception as exc:
                raise MaintenanceBlocked(f"rollback lock cannot be read reliably: {path}: {exc}") from exc
            if (
                state.get("schema") != 1
                or state.get("status") not in {"LOCKED", "RESOLVED"}
                or not state.get("backup_dir")
            ):
                raise MaintenanceBlocked(f"rollback lock has an invalid identity or status: {path}")
            locks.append((path, state))
        return locks

    def _write_rollback_diagnostic(
        self,
        backup_dir: Path,
        *,
        event: str,
        phase: str,
        failures: list[str],
    ) -> Path:
        path = self._rollback_diagnostic_path(event)
        self._write_json_exclusive(
            path,
            {
                "schema": 1,
                "event": event,
                "phase": phase,
                "recorded_at": utc_now(),
                "backup_dir": str(backup_dir.resolve()),
                "failures": failures,
            },
        )
        return path

    def _record_rollback_failure(self, backup_dir: Path, *, phase: str, failures: list[str]) -> Path:
        lock_path = self._rollback_lock_path(backup_dir)
        previous = self._read_rollback_lock(backup_dir)
        diagnostic_path = self._rollback_diagnostic_path("ROLLBACK_FAILED")
        lock_payload = {
            "schema": 1,
            "status": "LOCKED",
            "backup_dir": str(backup_dir.resolve()),
            "build_id": self.settings.build_id,
            "first_locked_at": (previous or {}).get("first_locked_at") or utc_now(),
            "last_failure_at": utc_now(),
            "phase": phase,
            "failures": failures,
            "diagnostic_path": str(diagnostic_path),
        }
        try:
            self._write_json_atomic(lock_path, lock_payload)
            self._write_json_exclusive(
                diagnostic_path,
                {
                    "schema": 1,
                    "event": "ROLLBACK_FAILED",
                    "phase": phase,
                    "recorded_at": utc_now(),
                    "backup_dir": str(backup_dir.resolve()),
                    "lock_path": str(lock_path),
                    "failures": failures,
                },
            )
        except Exception as exc:
            raise MaintenanceBlocked(f"rollback diagnostic recording failed; rollback remains blocked: {exc}") from exc
        return diagnostic_path

    def _resolve_rollback_lock(self, backup_dir: Path, verification: Mapping[str, str]) -> None:
        state = self._read_rollback_lock(backup_dir)
        if state is None:
            return
        if state.get("status") != "LOCKED":
            return
        diagnostic = self._write_rollback_diagnostic(
            backup_dir,
            event="ROLLBACK_UNLOCK_VERIFIED",
            phase="FULL_RESTORE_VERIFIED",
            failures=[],
        )
        resolved = {
            **state,
            "status": "RESOLVED",
            "resolved_at": utc_now(),
            "resolution": "FULL_RESTORE_VERIFIED",
            "resolution_diagnostic_path": str(diagnostic),
            "verification": dict(verification),
        }
        self._write_json_atomic(self._rollback_lock_path(backup_dir), resolved)

    def _read_journal(self, backup_dir: Path) -> list[dict[str, Any]]:
        path = backup_dir / "maintenance_journal.jsonl"
        if not path.is_file():
            raise MaintenanceBlocked("maintenance journal is missing")
        try:
            rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        except Exception as exc:
            raise MaintenanceBlocked(f"maintenance journal cannot be read reliably: {exc}") from exc
        if not rows or any(not isinstance(row, dict) or not row.get("event") for row in rows):
            raise MaintenanceBlocked("maintenance journal is empty or invalid")
        return rows

    def _assert_start_unlocked(self, backup_dir: Path) -> None:
        self._load_backup(backup_dir)
        self._assert_no_unresolved_rollback_locks()
        events = [str(row["event"]) for row in self._read_journal(backup_dir)]
        last_commit = max((index for index, event in enumerate(events) if event == "MAINTENANCE_FILES_COMMITTED"), default=-1)
        last_failure = max((index for index, event in enumerate(events) if event == "ROLLBACK_FAILED"), default=-1)
        last_pass = max((index for index, event in enumerate(events) if event == "ROLLBACK_PASS"), default=-1)
        if last_commit < 0 or last_commit < max(last_failure, last_pass):
            raise MaintenanceBlocked("maintenance journal does not show a committed candidate after the latest rollback")

    def _assert_live_matches_backup(self, backup_dir: Path, records: Mapping[str, Mapping[str, Any]]) -> None:
        roles = {
            "current_pointer:install/current.json": self.current_path,
            "current_pointer_backup:install/current.json.bak": self.current_backup_path,
            "launcher:install/Wuyou28Launcher.exe": self.launcher_path,
            "runtime_payload_zip:install/.runtime_payload/runtime_payload.zip": self.payload_paths[0],
            "runtime_payload_manifest:install/.runtime_payload/runtime_payload_manifest.json": self.payload_paths[1],
        }
        for key, live in roles.items():
            record = records.get(key)
            if record is None or not live.is_file() or sha256_file(live) != str(record["sha256"]).upper():
                raise MaintenanceBlocked(f"live precondition changed: {live}")
        pointer_backup = records.get("current_pointer_backup:install/current.json.bak")
        if pointer_backup is None or not self.current_backup_path.is_file():
            raise MaintenanceBlocked("current.json.bak is missing from the complete maintenance backup")
        if (
            self.current_backup_path.stat().st_size != int(pointer_backup["size"])
            or sha256_file(self.current_backup_path) != str(pointer_backup["sha256"]).upper()
        ):
            raise MaintenanceBlocked("current.json.bak changed since the maintenance backup")
        old_manifest = read_json(self.settings.current_external_manifest)
        for entry in old_manifest.get("entries") or []:
            relative = safe_relative_path(str(entry["path"]))
            live = self.settings.external_root.joinpath(*PurePosixPath(relative).parts)
            if not live.is_file() or sha256_file(live) != str(entry["sha256"]).upper():
                raise MaintenanceBlocked(f"external engine precondition changed: {relative}")

    def _restore_file(
        self,
        backup_dir: Path,
        key: str,
        record: Mapping[str, Any],
        target: Path,
    ) -> None:
        relative = safe_relative_path(str(record["backup_relative_path"]))
        source = backup_dir.joinpath(*PurePosixPath(relative).parts)
        expected_sha256 = str(record["sha256"]).upper()
        expected_size = int(record["size"])
        if not source.is_file():
            raise RollbackFailed(f"rollback source is missing: {source}")
        source_size = source.stat().st_size
        source_sha256 = sha256_file(source)
        if source_size != expected_size or source_sha256 != expected_sha256:
            raise RollbackFailed(f"rollback source verification failed: {source}")

        target_existed = target.is_file()
        before_size = target.stat().st_size if target_existed else None
        before_sha256 = sha256_file(target) if target_existed else None
        original_attributes = get_windows_file_attributes(target) if target_existed else None
        journal_fields: dict[str, Any] = {
            "key": key,
            "target": str(target),
            "backup_relative_path": relative,
            "expected_size": expected_size,
            "backup_sha256": source_sha256,
            "target_existed": target_existed,
            "before_size": before_size,
            "before_sha256": before_sha256,
            "original_windows_attributes": original_attributes,
        }

        if before_size == expected_size and before_sha256 == expected_sha256:
            self._append_journal(
                backup_dir,
                "ROLLBACK_TARGET_RESULT",
                **journal_fields,
                action="SKIP_ALREADY_MATCHES",
                result="PASS",
                after_size=before_size,
                after_sha256=before_sha256,
                final_windows_attributes=original_attributes,
            )
            return

        attributes_changed = False
        attribute_restore_error: Exception | None = None
        try:
            if original_attributes is not None and original_attributes & _FILE_ATTRIBUTE_READONLY:
                set_windows_file_attributes(target, original_attributes & ~_FILE_ATTRIBUTE_READONLY)
                attributes_changed = True
            self.replace_file(source, target)
            if not target.is_file():
                raise RollbackFailed(f"restored file is missing: {target}")
            after_size = target.stat().st_size
            after_sha256 = sha256_file(target)
            if after_size != expected_size:
                raise RollbackFailed(f"restored file size mismatch: {target}")
            if after_sha256 != expected_sha256:
                raise RollbackFailed(f"restored file hash mismatch: {target}")
            if source.stat().st_size != expected_size or sha256_file(source) != expected_sha256:
                raise RollbackFailed(f"rollback source changed during restore: {source}")
        except Exception as exc:
            if attributes_changed and target.is_file():
                try:
                    set_windows_file_attributes(target, int(original_attributes))
                except Exception as attribute_exc:
                    attribute_restore_error = attribute_exc
            try:
                self._append_journal(
                    backup_dir,
                    "ROLLBACK_TARGET_RESULT",
                    **journal_fields,
                    action="RESTORE",
                    result="FAILED",
                    attributes_temporarily_changed=attributes_changed,
                    attribute_restore_error=(
                        f"{type(attribute_restore_error).__name__}: {attribute_restore_error}"
                        if attribute_restore_error
                        else None
                    ),
                    error=f"{type(exc).__name__}: {exc}",
                )
            except Exception as journal_exc:
                raise RollbackFailed(
                    f"{exc}; rollback target diagnostic write failed: {journal_exc}"
                ) from exc
            if attribute_restore_error is not None:
                raise RollbackFailed(
                    f"{exc}; original file attributes could not be restored: {attribute_restore_error}"
                ) from exc
            raise

        if attributes_changed:
            try:
                set_windows_file_attributes(target, int(original_attributes))
            except Exception as exc:
                try:
                    self._append_journal(
                        backup_dir,
                        "ROLLBACK_TARGET_RESULT",
                        **journal_fields,
                        action="RESTORE",
                        result="FAILED",
                        attributes_temporarily_changed=True,
                        error=f"file attribute restoration failed: {type(exc).__name__}: {exc}",
                    )
                finally:
                    raise RollbackFailed(
                        f"restored content but original file attributes could not be restored: {target}: {exc}"
                    ) from exc
        final_attributes = get_windows_file_attributes(target)
        self._append_journal(
            backup_dir,
            "ROLLBACK_TARGET_RESULT",
            **journal_fields,
            action="RESTORE",
            result="PASS",
            attributes_temporarily_changed=attributes_changed,
            after_size=target.stat().st_size,
            after_sha256=sha256_file(target),
            final_windows_attributes=final_attributes,
        )

    def _replace_verified_file(self, source: Path, target: Path, expected_sha256: str, label: str) -> None:
        expected = expected_sha256.upper()
        if not source.is_file() or sha256_file(source) != expected:
            raise MaintenanceBlocked(f"{label} source changed after candidate verification")
        self.replace_file(source, target)
        if not target.is_file() or sha256_file(target) != expected:
            raise MaintenanceError(f"{label} target verification failed")
        if not source.is_file() or sha256_file(source) != expected:
            raise MaintenanceBlocked(f"{label} source changed during replacement")

    def _critical_restore_targets(
        self, records: Mapping[str, Mapping[str, Any]]
    ) -> list[tuple[str, Mapping[str, Any], Path]]:
        targets: list[tuple[str, Mapping[str, Any], Path]] = []
        external = sorted(
            (
                (key, record)
                for key, record in records.items()
                if key.startswith("external_engine_file:")
            ),
            key=lambda item: item[0],
        )
        for key, record in external:
            relative = safe_relative_path(str(record["manifest_relative_path"]))
            targets.append((key, record, self.settings.external_root.joinpath(*PurePosixPath(relative).parts)))
        for key, target in (
            ("launcher:install/Wuyou28Launcher.exe", self.launcher_path),
            ("runtime_payload_zip:install/.runtime_payload/runtime_payload.zip", self.payload_paths[0]),
            ("runtime_payload_manifest:install/.runtime_payload/runtime_payload_manifest.json", self.payload_paths[1]),
            ("current_pointer_backup:install/current.json.bak", self.current_backup_path),
            ("current_pointer:install/current.json", self.current_path),
        ):
            record = records.get(key)
            if record is None:
                raise RollbackFailed(f"critical backup record is missing: {key}")
            targets.append((key, record, target))
        return targets

    @staticmethod
    def _verify_restored_targets(
        targets: Iterable[tuple[str, Mapping[str, Any], Path]]
    ) -> tuple[list[str], dict[str, str]]:
        failures: list[str] = []
        verified: dict[str, str] = {}
        for key, record, target in targets:
            try:
                if not target.is_file():
                    raise RollbackFailed(f"restored target is missing: {target}")
                actual = sha256_file(target)
                expected = str(record["sha256"]).upper()
                if target.stat().st_size != int(record["size"]):
                    raise RollbackFailed(f"restored target size mismatch: {target}")
                if actual != expected:
                    raise RollbackFailed(f"restored target hash mismatch: {target}")
                verified[key] = actual
            except Exception as exc:
                failures.append(f"{key}: {exc}")
        return failures, verified

    def rollback_from_backup(self, backup_dir: Path, *, automatic: bool = False) -> dict[str, Any]:
        backup_dir = backup_dir.resolve()
        self.assert_quiescent()
        try:
            manifest, records = self._load_backup(backup_dir)
            targets = self._critical_restore_targets(records)
        except Exception as exc:
            failures = [f"{type(exc).__name__}: {exc}"]
            self._record_rollback_failure(backup_dir, phase="PRECHECK", failures=failures)
            raise
        self._append_journal(backup_dir, "ROLLBACK_START", automatic=automatic)
        failures: list[str] = []
        for index, (key, record, target) in enumerate(targets):
            try:
                if key == "current_pointer:install/current.json" and target.is_file():
                    build = str(read_json(target).get("current_build_id"))
                    if build not in {self.settings.current_build_id, self.settings.build_id}:
                        raise RollbackFailed(f"pointer has unknown build: {build}")
                self._restore_file(backup_dir, key, record, target)
            except Exception as exc:
                failures.append(f"{key}: {exc}")
                failures.extend(
                    f"{remaining_key}: not attempted after prior restore failure"
                    for remaining_key, _remaining_record, _remaining_target in targets[index + 1 :]
                )
                break

        if failures:
            diagnostic = self._record_rollback_failure(backup_dir, phase="RESTORE", failures=failures)
            self._append_journal(backup_dir, "ROLLBACK_FAILED", failures=failures, diagnostic=str(diagnostic))
            raise RollbackFailed("; ".join(failures))

        verification_failures, verification = self._verify_restored_targets(targets)
        try:
            restored = read_json(self.current_path)
            if str(restored.get("current_build_id")) != str(manifest.get("build_before")):
                verification_failures.append("restored pointer build mismatch")
        except Exception as exc:
            verification_failures.append(f"restored pointer verification failed: {exc}")
        if verification_failures:
            diagnostic = self._record_rollback_failure(
                backup_dir,
                phase="POST_VERIFY",
                failures=verification_failures,
            )
            self._append_journal(
                backup_dir,
                "ROLLBACK_FAILED",
                failures=verification_failures,
                diagnostic=str(diagnostic),
            )
            raise RollbackFailed("; ".join(verification_failures))

        self._append_journal(backup_dir, "ROLLBACK_VERIFIED", verified_count=len(verification))
        self._resolve_rollback_lock(backup_dir, verification)
        self._append_journal(backup_dir, "ROLLBACK_PASS", build_id=restored.get("current_build_id"))
        return {"mode": "rollback", "status": "PASS", "restored_build": restored.get("current_build_id")}

    def maintain(self, backup_dir: Path, confirmation: str | None) -> dict[str, Any]:
        self._require_confirmation(confirmation, f"{self.settings.build_id}:APPLY")
        backup_dir = backup_dir.resolve()
        self.assert_administrator()
        with self._exclusive_operation():
            self.assert_quiescent()
            self._assert_no_unresolved_rollback_locks()
            self.verify_dependencies()
            candidate = self.verify_candidate()
            _manifest, records = self._load_backup(backup_dir)
            self._assert_live_matches_backup(backup_dir, records)
            # Re-read the persistent lock store and all candidate bindings at the
            # last gate before any formal path is changed.
            self._assert_no_unresolved_rollback_locks()
            candidate = self.verify_candidate()
            self._assert_no_unresolved_rollback_locks()
            self._append_journal(backup_dir, "MAINTENANCE_START", build_id=self.settings.build_id)
            changed = False
            try:
                self._replace_verified_file(
                    self.settings.runtime_payload_zip,
                    self.payload_paths[0],
                    str(candidate["runtime_zip_sha256"]),
                    "runtime payload ZIP",
                )
                changed = True
                self._replace_verified_file(
                    self.settings.runtime_payload_manifest,
                    self.payload_paths[1],
                    str(candidate["runtime_manifest"]["sha256"]),
                    "runtime payload manifest",
                )
                self._append_journal(backup_dir, "RUNTIME_PAYLOAD_STAGED")

                result = self.installer_runner.run(self.settings, backup_dir / "installer_diagnostic.log")
                if int(result.returncode) != 0:
                    stderr = str(result.stderr or "")[-2000:]
                    raise MaintenanceError(f"runtime installer failed rc={result.returncode}: {stderr}")
                runtime_manifest = read_json(self.settings.runtime_payload_manifest)
                verify_tree(self.settings.install_root / "runtime" / self.settings.build_id, runtime_manifest["files"])
                if str(read_json(self.current_path).get("current_build_id")) != self.settings.build_id:
                    raise MaintenanceError("installer did not select candidate build")
                backup_record = records["current_pointer_backup:install/current.json.bak"]
                if sha256_file(self.current_backup_path) != str(backup_record["sha256"]).upper():
                    raise MaintenanceError("installer changed the protected current.json.bak")
                self._append_journal(backup_dir, "RUNTIME_INSTALL_PASS")

                if candidate["external_engine_policy"] == "preserve":
                    self._verify_expected_external_engine()
                    self._append_journal(backup_dir, "EXTERNAL_ENGINE_PRESERVED_PASS")
                else:
                    change = candidate["external_change"]
                    target = self.settings.external_root / str(change["path"])
                    if sha256_file(target) != str(change["previous_sha256"]).upper():
                        raise MaintenanceError("external engine old hash mismatch")
                    source = self.settings.candidate_external_tree / str(change["path"])
                    self._replace_verified_file(
                        source,
                        target,
                        str(candidate["candidate_engine_sha256"]),
                        "external engine",
                    )
                    self._append_journal(backup_dir, "EXTERNAL_ENGINE_REPLACE_PASS")
                self._append_journal(backup_dir, "MAINTENANCE_FILES_COMMITTED")
                return {
                    "mode": "maintain",
                    "status": "PASS",
                    "build_id": self.settings.build_id,
                    "next_step": "start",
                }
            except Exception as exc:
                self._append_journal(backup_dir, "MAINTENANCE_FAILED", error=f"{type(exc).__name__}: {exc}")
                if changed:
                    try:
                        self.rollback_from_backup(backup_dir, automatic=True)
                    except Exception as rollback_exc:
                        raise RollbackFailed(f"maintenance failed: {exc}; rollback failed: {rollback_exc}") from rollback_exc
                raise

    def rollback(self, backup_dir: Path, confirmation: str | None) -> dict[str, Any]:
        self._require_confirmation(confirmation, f"{self.settings.build_id}:ROLLBACK")
        self.assert_administrator()
        with self._exclusive_operation():
            return self.rollback_from_backup(backup_dir.resolve(), automatic=False)

    def start(self, backup_dir: Path, confirmation: str | None) -> dict[str, Any]:
        self._require_confirmation(confirmation, f"{self.settings.build_id}:START")
        backup_dir = backup_dir.resolve()
        with self._exclusive_operation():
            self._assert_start_unlocked(backup_dir)
            self.assert_quiescent()
            current = read_json(self.current_path)
            if str(current.get("current_build_id")) != self.settings.build_id:
                raise MaintenanceBlocked("candidate build is not selected")
            self._verify_expected_external_engine()
            pid = self.launcher_runner.start(self.launcher_path, self.settings.install_root)
        return {
            "mode": "start",
            "status": "PASS",
            "launcher_pid": pid,
            "update_url_scope": "child_process_empty_override",
        }

    def acceptance(self, backup_dir: Path) -> dict[str, Any]:
        backup_manifest, records = self._load_backup(backup_dir.resolve())
        failures: list[str] = []
        current = read_json(self.current_path)
        if str(current.get("current_build_id")) != self.settings.build_id:
            failures.append("candidate build pointer is not selected")
        try:
            self._verify_expected_external_engine()
        except Exception as exc:
            failures.append(f"external engine verification failed: {exc}")
        runtime_manifest = read_json(self.settings.runtime_payload_manifest)
        try:
            verify_tree(
                self.settings.install_root / "runtime" / self.settings.build_id,
                runtime_manifest.get("files") or [],
            )
        except Exception as exc:
            failures.append(f"candidate Runtime verification failed: {exc}")
        launcher_record = records.get("launcher:install/Wuyou28Launcher.exe")
        if (
            launcher_record is None
            or not self.launcher_path.is_file()
            or sha256_file(self.launcher_path) != str(launcher_record["sha256"]).upper()
        ):
            failures.append("Launcher hash differs from maintenance backup")

        snapshot = self.production_snapshot()
        groups = snapshot["processes"]
        for name in ("gui", "local_v2", "production_loop"):
            if len(groups[name]) != 1:
                failures.append(f"expected exactly one {name}, got {len(groups[name])}")
        if groups["run_once"]:
            failures.append(f"unexpected run-once count: {len(groups['run_once'])}")
        launchers = groups["launcher"]
        if len(launchers) > 1:
            failures.append(f"expected at most one launcher, got {len(launchers)}")
        elif len(launchers) == 1:
            launcher = launchers[0]
            executable = str(launcher.get("executable") or "")
            if not executable:
                failures.append("Launcher executable path is unreadable")
            else:
                expected_launcher = os.path.normcase(str(self.launcher_path.resolve()))
                actual_launcher = os.path.normcase(str(Path(executable).resolve()))
                if actual_launcher != expected_launcher:
                    failures.append("Launcher executable path is not the formal Launcher")
            if len(groups["gui"]) == 1 and int(groups["gui"][0]["parent_pid"]) != int(launcher["pid"]):
                failures.append("GUI is not owned by the observed Launcher")
        if len(groups["gui"]) == 1:
            gui_pid = int(groups["gui"][0]["pid"])
            for name in ("local_v2", "production_loop"):
                if len(groups[name]) == 1 and int(groups[name][0]["parent_pid"]) != gui_pid:
                    failures.append(f"{name} is not owned by GUI")
            expected_fragment = str(self.settings.install_root / "runtime" / self.settings.build_id).lower()
            if expected_fragment not in str(groups["gui"][0]["executable"]).lower():
                failures.append("GUI executable is not from candidate runtime")
        state = snapshot["state"]
        if state.get("status") != "RUNNING" or state.get("hash_status") != "HASH_OK":
            failures.append("production state is not RUNNING/HASH_OK")
        if str(state.get("algorithm_hash") or "").lower() != self.settings.frozen_algorithm_hash:
            failures.append("frozen algorithm hash mismatch")
        if int(state.get("algorithm_count") or 0) != 100:
            failures.append("algorithm count is not 100")
        if len(groups["production_loop"]) == 1 and int(state.get("pid") or 0) != int(groups["production_loop"][0]["pid"]):
            failures.append("state PID does not match production loop")
        baseline_total = int(backup_manifest["production_snapshot"]["queue"]["total"])
        if int(snapshot["queue"]["total"]) < baseline_total:
            failures.append("queue total decreased from backup baseline")
        if int(snapshot["queue"]["counts"].get("PROCESSING", 0)) != 0:
            failures.append("queue has PROCESSING tasks during acceptance snapshot")
        return {
            "mode": "acceptance",
            "status": "PASS" if not failures else "BLOCKED",
            "failures": failures,
            "snapshot": snapshot,
            "real_draw_cycle_validation": "NOT_TESTED",
            "read_only": True,
        }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        type=Path,
        default=Path(__file__).with_name("wuyou28_3870_config.json"),
    )
    parser.add_argument("--project-root", type=Path)
    subcommands = parser.add_subparsers(dest="mode", required=True)
    subcommands.add_parser("preflight")
    backup = subcommands.add_parser("backup")
    backup.add_argument("--confirm-backup")
    maintain = subcommands.add_parser("maintain")
    maintain.add_argument("--backup-dir", type=Path, required=True)
    maintain.add_argument("--confirm-maintenance")
    rollback = subcommands.add_parser("rollback")
    rollback.add_argument("--backup-dir", type=Path, required=True)
    rollback.add_argument("--confirm-rollback")
    start = subcommands.add_parser("start")
    start.add_argument("--backup-dir", type=Path, required=True)
    start.add_argument("--confirm-start")
    acceptance = subcommands.add_parser("acceptance")
    acceptance.add_argument("--backup-dir", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = Settings.load(args.config, args.project_root)
        tool = MaintenanceTool(settings)
        if args.mode == "preflight":
            result = tool.preflight()
        elif args.mode == "backup":
            result = tool.backup(args.confirm_backup)
        elif args.mode == "maintain":
            result = tool.maintain(args.backup_dir, args.confirm_maintenance)
        elif args.mode == "rollback":
            result = tool.rollback(args.backup_dir, args.confirm_rollback)
        elif args.mode == "start":
            result = tool.start(args.backup_dir, args.confirm_start)
        else:
            result = tool.acceptance(args.backup_dir)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("status") == "PASS" else 2
    except (MaintenanceError, OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(
            json.dumps(
                {"status": "BLOCKED", "error_type": type(exc).__name__, "error": str(exc)},
                ensure_ascii=False,
                indent=2,
            ),
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
