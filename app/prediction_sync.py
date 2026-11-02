"""Read-only incremental synchronization for official VPS LOCAL_V2 batches.

The VPS is the production authority.  This module only lists and downloads
immutable prediction JSON files; it never writes to the VPS or reconstructs a
prediction from draw results.  Local writes are staged and atomically renamed
after the document has passed the same 100-row validation used by the reader.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
import base64
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
from typing import Any, Callable, Iterable

from .integration.health import read_json_object
from .integration.models import IntegrationPaths


LOGGER = logging.getLogger(__name__)
DEFAULT_VPS_HOST = "202.61.72.76"
DEFAULT_VPS_USER = "Administrator"
DEFAULT_REMOTE_ROOT = r"C:\Wuyou28\vip100\data\vip100_production_v2\predictions"
DEFAULT_BATCH_SIZE = 100
REMOTE_ROOT_MISSING_MARKER = "__WUYOU28_REMOTE_ROOT_MISSING__"


class PredictionSyncError(RuntimeError):
    """A classified synchronization failure safe to expose in diagnostics."""

    def __init__(self, message: str, *, error_type: str, retryable: bool) -> None:
        super().__init__(message)
        self.error_type = error_type
        self.retryable = retryable


class PredictionSyncTransportError(PredictionSyncError):
    def __init__(self, message: str) -> None:
        super().__init__(message, error_type="TRANSPORT_FAILURE", retryable=True)


class PredictionSyncRemotePathError(PredictionSyncError):
    def __init__(self, message: str) -> None:
        super().__init__(message, error_type="REMOTE_PATH", retryable=False)


class PredictionSyncRemoteNotReady(PredictionSyncError):
    def __init__(self, message: str) -> None:
        super().__init__(message, error_type="REMOTE_NOT_READY", retryable=True)


class PredictionSyncDocumentError(PredictionSyncError):
    def __init__(self, message: str) -> None:
        super().__init__(message, error_type="INVALID_DOCUMENT", retryable=False)


class PredictionSyncLocalToolError(PredictionSyncError):
    def __init__(self, message: str) -> None:
        super().__init__(message, error_type="LOCAL_TOOL", retryable=False)


def _hidden_process_kwargs() -> dict[str, Any]:
    """Return Windows flags that keep SSH/SCP detached from the GUI console."""
    if os.name != "nt":
        return {}
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = subprocess.SW_HIDE
    return {
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
        "startupinfo": startupinfo,
    }


@dataclass(frozen=True)
class PredictionSyncResult:
    status: str
    target_issue: str | None = None
    phase: str | None = None
    error_type: str | None = None
    retryable: bool = False
    server_issues: tuple[str, ...] = ()
    local_issues: tuple[str, ...] = ()
    missing_before: tuple[str, ...] = ()
    incomplete_before: tuple[str, ...] = ()
    synced: tuple[str, ...] = ()
    skipped: tuple[str, ...] = ()
    missing_after: tuple[str, ...] = ()
    incomplete_after: tuple[str, ...] = ()
    latest_issue: str | None = None
    error: str | None = None

    @property
    def synced_count(self) -> int:
        return len(self.synced)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self) | {"synced_count": self.synced_count}


class PredictionSyncService:
    """Synchronize every missing/incomplete official batch in one run."""

    def __init__(
        self,
        paths: IntegrationPaths,
        *,
        logger: logging.Logger | None = None,
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
        batch_size: int = DEFAULT_BATCH_SIZE,
    ) -> None:
        self.paths = paths
        self.logger = logger or LOGGER
        self._runner = runner or subprocess.run
        self.batch_size = max(1, int(batch_size))
        self._lock = threading.Lock()
        self._active = False

    @property
    def active(self) -> bool:
        with self._lock:
            return self._active

    @property
    def local_predictions_dir(self) -> Path:
        return Path(self.paths.vip100_production) / "predictions"

    @staticmethod
    def _configured_host() -> str:
        value = os.environ.get("WUYOU28_SYNC_SSH_HOST", "").strip()
        if value:
            return value
        return DEFAULT_VPS_HOST

    @staticmethod
    def _configured_user() -> str:
        return os.environ.get("WUYOU28_SYNC_SSH_USER", DEFAULT_VPS_USER).strip() or DEFAULT_VPS_USER

    @staticmethod
    def _configured_remote_root() -> str:
        return os.environ.get("WUYOU28_SYNC_REMOTE_ROOT", DEFAULT_REMOTE_ROOT).strip() or DEFAULT_REMOTE_ROOT

    @staticmethod
    def _ssh_key() -> Path | None:
        configured = os.environ.get("WUYOU28_SYNC_SSH_KEY", "").strip()
        candidate = Path(configured).expanduser() if configured else Path.home() / ".ssh" / "id_ed25519"
        return candidate if candidate.is_file() else None

    @staticmethod
    def _quote_ps(value: str) -> str:
        return "'" + str(value).replace("'", "''") + "'"

    def _target(self) -> str:
        return f"{self._configured_user()}@{self._configured_host()}"

    def _uses_local_authority(self) -> bool:
        """Use the co-located producer unless remote sync was explicitly enabled.

        Production runs the VIP100 publisher and desktop reader against the same
        directory. Subclasses remain remote transports for deterministic tests
        and alternative implementations.
        """
        return (
            type(self) is PredictionSyncService
            and not os.environ.get("WUYOU28_SYNC_SSH_HOST", "").strip()
            and self.local_predictions_dir.is_dir()
        )

    def _command_options(self, *, scp: bool = False) -> list[str]:
        command = ["-q", "-o", "BatchMode=yes"] if scp else ["-o", "BatchMode=yes"]
        if not scp:
            command.extend(["-o", "ConnectTimeout=10", "-o", "ConnectionAttempts=2"])
        else:
            command.extend(["-o", "BatchMode=yes", "-o", "ConnectTimeout=10"])
        key = self._ssh_key()
        if key is not None:
            command.extend(["-i", str(key)])
        if scp:
            command.extend(["-P", os.environ.get("WUYOU28_SYNC_SSH_PORT", "22")])
        else:
            command.extend(["-p", os.environ.get("WUYOU28_SYNC_SSH_PORT", "22")])
        return command

    def _run_ssh(self, script: str) -> str:
        ssh = shutil.which("ssh")
        if not ssh:
            raise PredictionSyncLocalToolError("未找到 ssh.exe，无法读取 VPS 正式预测")
        encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
        command = [
            ssh,
            *self._command_options(),
            self._target(),
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-EncodedCommand",
            encoded,
        ]
        self.logger.info("SSH_START operation=list_prediction_issues")
        try:
            result = self._runner(
                command,
                check=False,
                capture_output=True,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                **_hidden_process_kwargs(),
            )
        except subprocess.TimeoutExpired:
            self.logger.error("SSH_TIMEOUT operation=list_prediction_issues")
            raise
        except Exception as exc:
            self.logger.error("SSH_ERROR operation=list_prediction_issues error=%s", type(exc).__name__)
            raise
        self.logger.info("SSH_END operation=list_prediction_issues exit_code=%s", result.returncode)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "SSH 读取失败").strip()
            if REMOTE_ROOT_MISSING_MARKER in detail:
                raise PredictionSyncRemotePathError(
                    f"远端预测目录不存在: {self._configured_remote_root()}"
                )
            raise PredictionSyncTransportError(detail)
        return result.stdout or ""

    def _server_issues(self) -> tuple[str, ...]:
        root = self._quote_ps(self._configured_remote_root())
        output = self._run_ssh(
            f"$root={root}; if(-not (Test-Path -LiteralPath $root -PathType Container)) {{ "
            f"Write-Error '{REMOTE_ROOT_MISSING_MARKER}'; exit 3 }}; "
            "Get-ChildItem -LiteralPath $root -File -Filter '*.json' | "
            "Where-Object {$_.BaseName -match '^\\d+$'} | "
            "ForEach-Object {$_.BaseName}"
        )
        values = {line.strip() for line in output.splitlines() if line.strip().isdigit()}
        return tuple(sorted(values, key=int, reverse=True))

    @staticmethod
    def _valid_document(path: Path, expected_issue: str | None = None) -> bool:
        try:
            document = read_json_object(path)
            records = document.get("records")
            identifiers = [str(row.get("algorithm_id", "")) for row in records] if isinstance(records, list) else []
            return (
                document.get("source") == "VIP100_LOCAL_V2"
                and (
                    expected_issue is None
                    or str(document.get("issue") or document.get("target_issue") or "")
                    == str(expected_issue)
                )
                and int(document.get("prediction_count") or 0) == 100
                and len(records) == 100
                and len(set(identifiers)) == 100
                and all(identifiers)
            )
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            return False

    def _local_inventory(self) -> tuple[set[str], set[str]]:
        directory = self.local_predictions_dir
        if not directory.is_dir():
            return set(), set()
        complete: set[str] = set()
        incomplete: set[str] = set()
        for path in directory.glob("*.json"):
            if not path.is_file() or not path.stem.isdigit():
                continue
            (complete if self._valid_document(path) else incomplete).add(path.stem)
        return complete, incomplete

    def _download(self, issue: str) -> bool:
        scp = shutil.which("scp")
        if not scp:
            raise PredictionSyncLocalToolError("未找到 scp.exe，无法下载 VPS 正式预测")
        destination = self.local_predictions_dir
        destination.mkdir(parents=True, exist_ok=True)
        final_path = destination / f"{issue}.json"
        temporary = destination / (
            f".{issue}.json.syncing.{os.getpid()}.{threading.get_ident()}"
        )
        remote_path = self._configured_remote_root().replace("\\", "/").rstrip("/") + f"/{issue}.json"
        command = [scp, *self._command_options(scp=True), f"{self._target()}:{remote_path}", str(temporary)]
        try:
            self.logger.info("SSH_START operation=download_prediction issue=%s", issue)
            try:
                result = self._runner(
                    command,
                    check=False,
                    capture_output=True,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=60,
                    **_hidden_process_kwargs(),
                )
            except subprocess.TimeoutExpired:
                self.logger.error("SSH_TIMEOUT operation=download_prediction issue=%s", issue)
                raise
            except Exception as exc:
                self.logger.error(
                    "SSH_ERROR operation=download_prediction issue=%s error=%s",
                    issue,
                    type(exc).__name__,
                )
                raise
            self.logger.info(
                "SSH_END operation=download_prediction issue=%s exit_code=%s",
                issue,
                result.returncode,
            )
            if result.returncode != 0:
                detail = (result.stderr or result.stdout or "SCP 下载失败").strip()
                lowered = detail.lower()
                if "no such file" in lowered or "cannot find the file" in lowered:
                    raise PredictionSyncRemoteNotReady(
                        f"VPS 期号 {issue} 尚未发布完整预测文件: {detail}"
                    )
                raise PredictionSyncTransportError(detail)
            if not self._valid_document(temporary, issue):
                raise PredictionSyncDocumentError(
                    f"VPS 期号 {issue} 文件不完整、期号不匹配或不是100条正式预测"
                )
            # A concurrent writer may have completed the same issue while the
            # download was in flight.  Never overwrite a complete local batch.
            if final_path.exists() and self._valid_document(final_path, issue):
                return False
            os.replace(temporary, final_path)
            return True
        finally:
            temporary.unlink(missing_ok=True)

    def sync(self) -> dict[str, Any]:
        with self._lock:
            if self._active:
                return PredictionSyncResult(status="SYNCING").as_dict()
            self._active = True
        phase = "REMOTE_DISCOVERY"
        current_issue: str | None = None
        server: tuple[str, ...] = ()
        try:
            if self._uses_local_authority():
                phase = "LOCAL_INVENTORY"
                candidates = tuple(
                    sorted(
                        (
                            path
                            for path in self.local_predictions_dir.glob("*.json")
                            if path.is_file() and path.stem.isdigit()
                        ),
                        key=lambda path: int(path.stem),
                        reverse=True,
                    )
                )
                latest_path = candidates[0] if candidates else None
                latest_issue = latest_path.stem if latest_path is not None else None
                latest_valid = bool(
                    latest_path is not None
                    and self._valid_document(latest_path, latest_issue)
                )
                local_issues = (latest_issue,) if latest_valid and latest_issue else ()
                incomplete = (
                    (latest_issue,)
                    if latest_issue is not None and not latest_valid
                    else ()
                )
                status = "SUCCESS" if not incomplete else "ERROR"
                result = PredictionSyncResult(
                    status=status,
                    phase="COMPLETE" if status == "SUCCESS" else "LOCAL_VALIDATE",
                    local_issues=local_issues,
                    incomplete_before=incomplete,
                    incomplete_after=incomplete,
                    latest_issue=latest_issue,
                    error=(
                        None
                        if status == "SUCCESS"
                        else "本机正式预测目录存在不完整文件"
                    ),
                )
                self.logger.info("prediction local-authority sync result=%s", result.as_dict())
                return result.as_dict()
            server = self._server_issues()
            phase = "LOCAL_INVENTORY"
            local_complete, local_incomplete = self._local_inventory()
            server_set = set(server)
            missing = tuple(sorted(server_set - local_complete, key=int, reverse=True))
            incomplete = tuple(sorted(server_set & local_incomplete, key=int, reverse=True))
            targets = tuple(sorted(set(missing) | set(incomplete), key=int, reverse=True))
            synced: list[str] = []
            skipped: list[str] = []
            for offset in range(0, len(targets), self.batch_size):
                for issue in targets[offset : offset + self.batch_size]:
                    phase = "DOWNLOAD"
                    current_issue = issue
                    if self._download(issue):
                        synced.append(issue)
                    else:
                        skipped.append(issue)
            phase = "LOCAL_COMMIT_VALIDATE"
            current_issue = None
            complete_after, incomplete_after_local = self._local_inventory()
            missing_after = tuple(sorted(server_set - complete_after, key=int, reverse=True))
            incomplete_after = tuple(sorted(server_set & incomplete_after_local, key=int, reverse=True))
            status = "SUCCESS" if not missing_after and not incomplete_after else "ERROR"
            result = PredictionSyncResult(
                status=status,
                server_issues=server,
                local_issues=tuple(sorted(local_complete | local_incomplete, key=int, reverse=True)),
                missing_before=missing,
                incomplete_before=incomplete,
                synced=tuple(synced),
                skipped=tuple(skipped),
                missing_after=missing_after,
                incomplete_after=incomplete_after,
                latest_issue=server[0] if server else None,
                error=None if status == "SUCCESS" else "同步后仍有缺口或不完整数据",
            )
            self.logger.info("prediction full sync result=%s", result.as_dict())
            return result.as_dict()
        except PredictionSyncRemoteNotReady as exc:
            self.logger.info(
                "prediction full sync waiting issue=%s phase=%s error_type=%s detail=%s",
                current_issue,
                phase,
                exc.error_type,
                exc,
            )
            return PredictionSyncResult(
                status="WAITING_REMOTE",
                target_issue=current_issue,
                phase=phase,
                error_type=exc.error_type,
                retryable=exc.retryable,
                server_issues=server,
                error=str(exc),
            ).as_dict()
        except Exception as exc:
            error_type = getattr(exc, "error_type", None)
            retryable = bool(getattr(exc, "retryable", False))
            if isinstance(exc, subprocess.TimeoutExpired):
                error_type = "TRANSPORT_TIMEOUT"
                retryable = True
            elif isinstance(exc, OSError) and error_type is None:
                error_type = "LOCAL_IO"
            self.logger.warning(
                "prediction full sync failed issue=%s phase=%s error_type=%s "
                "retryable=%s: %s: %s",
                current_issue,
                phase,
                error_type or "INTERNAL",
                retryable,
                type(exc).__name__,
                exc,
            )
            return PredictionSyncResult(
                status="ERROR",
                target_issue=current_issue,
                phase=phase,
                error_type=error_type or "INTERNAL",
                retryable=retryable,
                server_issues=server,
                error=f"{type(exc).__name__}: {exc}",
            ).as_dict()
        finally:
            with self._lock:
                self._active = False

    def sync_issue(self, issue: str | int) -> dict[str, Any]:
        """Synchronize one announced complete issue without a full remote scan."""
        value = str(issue).strip()
        if not value.isdigit():
            return PredictionSyncResult(
                status="ERROR",
                target_issue=value or None,
                phase="VALIDATE_REQUEST",
                error_type="INVALID_ISSUE",
                retryable=False,
                error=f"invalid prediction issue: {value}",
            ).as_dict()
        with self._lock:
            if self._active:
                return PredictionSyncResult(
                    status="SYNCING",
                    target_issue=value,
                    phase="SINGLE_FLIGHT",
                    retryable=True,
                ).as_dict()
            self._active = True
        phase = "LOCAL_VALIDATE"
        server: tuple[str, ...] = ()
        try:
            target = self.local_predictions_dir / f"{value}.json"
            if self._valid_document(target, value):
                return PredictionSyncResult(
                    status="SUCCESS",
                    target_issue=value,
                    phase="COMPLETE",
                    server_issues=(value,),
                    local_issues=(value,),
                    skipped=(value,),
                    latest_issue=value,
                ).as_dict()
            incomplete = (value,) if target.exists() else ()
            missing = () if incomplete else (value,)
            if self._uses_local_authority():
                result = PredictionSyncResult(
                    status="WAITING_LOCAL",
                    target_issue=value,
                    phase="LOCAL_VALIDATE",
                    error_type="LOCAL_NOT_READY",
                    retryable=True,
                    local_issues=(),
                    missing_before=missing,
                    incomplete_before=incomplete,
                    error=f"本机期号 {value} 尚未发布完整预测文件",
                )
                self.logger.info(
                    "prediction local-authority incremental sync waiting result=%s",
                    result.as_dict(),
                )
                return result.as_dict()
            phase = "REMOTE_DISCOVERY"
            server = self._server_issues()
            if value not in set(server):
                result = PredictionSyncResult(
                    status="WAITING_REMOTE",
                    target_issue=value,
                    phase=phase,
                    error_type="REMOTE_NOT_READY",
                    retryable=True,
                    server_issues=server,
                    local_issues=(),
                    missing_before=missing,
                    incomplete_before=incomplete,
                    latest_issue=server[0] if server else None,
                    error=f"VPS 期号 {value} 尚未发布",
                )
                self.logger.info("prediction incremental sync waiting result=%s", result.as_dict())
                return result.as_dict()
            phase = "DOWNLOAD"
            downloaded = self._download(value)
            phase = "LOCAL_COMMIT_VALIDATE"
            if not self._valid_document(target, value):
                raise PredictionSyncDocumentError(f"VPS 期号 {value} 同步后仍不完整")
            result = PredictionSyncResult(
                status="SUCCESS",
                target_issue=value,
                phase="COMPLETE",
                server_issues=server,
                local_issues=(value,),
                missing_before=missing,
                incomplete_before=incomplete,
                synced=(value,) if downloaded else (),
                skipped=() if downloaded else (value,),
                latest_issue=value,
            )
            self.logger.info("prediction incremental sync result=%s", result.as_dict())
            return result.as_dict()
        except PredictionSyncRemoteNotReady as exc:
            self.logger.info(
                "prediction incremental sync waiting issue=%s phase=%s error_type=%s detail=%s",
                value,
                phase,
                exc.error_type,
                exc,
            )
            return PredictionSyncResult(
                status="WAITING_REMOTE",
                target_issue=value,
                phase=phase,
                error_type=exc.error_type,
                retryable=exc.retryable,
                server_issues=server,
                error=str(exc),
            ).as_dict()
        except Exception as exc:
            error_type = getattr(exc, "error_type", None)
            retryable = bool(getattr(exc, "retryable", False))
            if isinstance(exc, subprocess.TimeoutExpired):
                error_type = "TRANSPORT_TIMEOUT"
                retryable = True
            elif isinstance(exc, OSError) and error_type is None:
                error_type = "LOCAL_IO"
            self.logger.warning(
                "prediction incremental sync failed issue=%s phase=%s error_type=%s "
                "retryable=%s: %s: %s",
                value,
                phase,
                error_type or "INTERNAL",
                retryable,
                type(exc).__name__,
                exc,
            )
            return PredictionSyncResult(
                status="ERROR",
                target_issue=value,
                phase=phase,
                error_type=error_type or "INTERNAL",
                retryable=retryable,
                server_issues=server,
                error=f"{type(exc).__name__}: {exc}",
            ).as_dict()
        finally:
            with self._lock:
                self._active = False


__all__ = [
    "PredictionSyncDocumentError",
    "PredictionSyncLocalToolError",
    "PredictionSyncRemotePathError",
    "PredictionSyncResult",
    "PredictionSyncService",
    "PredictionSyncTransportError",
]
