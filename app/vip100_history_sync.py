"""Single-flight, atomic synchronization for the canonical VIP100 history.

The coordinator owns orchestration only.  Prediction semantics remain in the
existing frozen evaluator and payload builder; the current research catalog is
never used as a source of algorithms.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace as dataclass_replace
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Iterable
from contextlib import contextmanager
from uuid import uuid4

from .backup import assert_restore_not_blocked, restore_block_marker_path
from .constants import COMBINATIONS
from .vip100_replay import ReplayStore, build_replay_payload, eligible_issues


LOGGER = logging.getLogger(__name__)
PROTECTED_ALGORITHM_HASH = (
    "ceac161e70735b8319be5f1b5748db520a3c86a86842f54b1550bf82f921b067"
)
RETENTION_LIMIT = 5000
SOURCE_TYPE = "RECONSTRUCTED"


class HistorySyncError(RuntimeError):
    """Raised when a staged history cannot pass its safety gates."""


_SIGNATURE_CACHE_LOCK = threading.Lock()
_SIGNATURE_CACHE: dict[str, tuple[tuple[int, ...], str]] = {}


class HistorySyncStageError(HistorySyncError):
    """Preserve the failing operation and original exception type."""

    def __init__(self, stage: str, cause: BaseException):
        super().__init__(str(cause))
        self.failure_stage = stage
        self.error_type = type(cause).__name__
        self.cleanup_ok = bool(getattr(cause, "cleanup_ok", True))
        self.evidence_path = getattr(cause, "evidence_path", None)


class HistoryRecoveryBlockedError(HistorySyncStageError):
    """Raised when a published history cannot be restored safely."""

    def __init__(
        self,
        stage: str,
        cause: BaseException,
        *,
        marker: Path | None,
        evidence_path: Path,
    ):
        super().__init__(stage, cause)
        self.recovery_blocked = True
        self.evidence_path = str(evidence_path)
        self.block_marker = str(marker) if marker is not None else None


@dataclass(frozen=True)
class HistorySyncResult:
    status: str
    source_latest: str | None = None
    production_latest: str | None = None
    final_latest: str | None = None
    gap_count: int = 0
    appended_count: int = 0
    row_count: int = 0
    prediction_row_count: int = 0
    history_source_signature: str | None = None
    cache_invalidated: bool = False
    preserved_record_changed_count: int = 0
    future_leak_count: int = 0
    last_success: str | None = None
    last_error: str | None = None
    failure_stage: str | None = None
    error_type: str | None = None
    recovery_blocked: bool = False
    cleanup_ok: bool = True
    evidence_path: str | None = None
    duration_ms: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@contextmanager
def _readonly(path: Path):
    assert_restore_not_blocked(path)
    connection = sqlite3.connect(
        f"file:{path.resolve().as_posix()}?mode=ro", uri=True, timeout=10
    )
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        yield connection
    finally:
        connection.close()


def history_source_signature(path: str | Path) -> str:
    """Return a semantic content version stable across equivalent copies.

    The history tables are managed by append and retention operations. Hashing
    the complete multi-gigabyte SQLite file on every no-op refresh adds no
    integrity benefit, so cache identity is derived from schema and table
    rows instead of physical database pages. This scan belongs to background
    synchronization; page caches use a cheap local database/WAL revision.
    """

    source = Path(path).resolve()
    # Recovery blocks apply even when this revision already has a cached hash.
    assert_restore_not_blocked(source)
    # A no-op refresh can ask for the same semantic signature several times
    # (source check, cache invalidation, and final result).  Reuse it while
    # the SQLite file and any WAL/SHM sidecars have the same metadata.  A
    # changed database gets a new key and is scanned normally; the cache is
    # only an I/O optimization and never supplies a value for a new revision.
    try:
        metadata: list[int] = []
        for candidate in (source, Path(f"{source}-wal"), Path(f"{source}-shm")):
            try:
                stat = candidate.stat()
            except FileNotFoundError:
                metadata.extend((0, 0, 0))
            else:
                metadata.extend((int(stat.st_size), int(stat.st_mtime_ns), int(getattr(stat, "st_ino", 0))))
        cache_key = str(source)
        metadata_key = tuple(metadata)
        with _SIGNATURE_CACHE_LOCK:
            cached = _SIGNATURE_CACHE.get(cache_key)
        if cached is not None and cached[0] == metadata_key:
            return cached[1]
    except OSError:
        cache_key = str(source)
        metadata_key = ()
    digest = hashlib.sha256()
    with _readonly(source) as connection:
        connection.execute("BEGIN")
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        required = {
            "vip100_reconstructed_runs",
            "vip100_reconstructed_predictions",
        }
        missing = sorted(required - tables)
        if missing:
            raise ValueError(f"VIP100历史回测数据库缺少表：{', '.join(missing)}")
        for table in sorted(required):
            schema = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()[0]
            info = list(connection.execute(f'PRAGMA table_info("{table}")'))
            columns = [str(row[1]) for row in info]
            # Frozen formula_hash represents immutable formula text, avoiding
            # reading the repeated formula payload for every algorithm row.
            if "formula_hash" in columns and "formula" in columns:
                columns.remove("formula")
            keys = [str(row[1]) for row in sorted(info, key=lambda row: int(row[5])) if row[5]]
            def quoted(name):
                return '"' + name.replace('"', '""') + '"'
            projection = ",".join(quoted(name) for name in columns)
            ordering = ",".join(quoted(name) for name in (keys or columns))
            digest.update(str(schema or "").encode("utf-8"))
            # These managed tables contain only INTEGER/TEXT/NULL. SQLite's
            # JSON encoder produces the same canonical arrays without creating
            # and serializing half a million Python tuples under the GIL.
            for row in connection.execute(f'SELECT json_array({projection}) FROM "{table}" ORDER BY {ordering}'):
                digest.update(row[0].encode("utf-8"))
                digest.update(b"\n")
    result = f"content-sha256:{digest.hexdigest()}"
    if metadata_key:
        with _SIGNATURE_CACHE_LOCK:
            _SIGNATURE_CACHE[cache_key] = (metadata_key, result)
    return result


def _canonical_layouts(root: Path) -> tuple[tuple[Path, Path], ...]:
    """Return catalog/evaluator pairs supported by shipped frozen layouts."""

    return (
        (root / "algorithms.json", root / "vip100_local_engine" / "evaluator.py"),
        (
            root / "versions" / "VIP100_v2" / "algorithms.json",
            root / "VIP100LocalEngine" / "vip100_local_engine" / "evaluator.py",
        ),
        (
            root / "versions" / "VIP100_v2" / "algorithms.json",
            root / "vip100_local_engine" / "evaluator.py",
        ),
    )


def _verified_canonical_layout(root: Path) -> tuple[Path, Path] | None:
    for catalog_path, evaluator_path in _canonical_layouts(root):
        if not catalog_path.is_file() or not evaluator_path.is_file():
            continue
        if hashlib.sha256(catalog_path.read_bytes()).hexdigest() != PROTECTED_ALGORITHM_HASH:
            continue
        try:
            payload = json.loads(catalog_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            continue
        if not isinstance(payload, list) or len(payload) != 100:
            continue
        if len({str(item.get("id") or item.get("algorithm_id") or "") for item in payload if isinstance(item, dict)}) != 100:
            continue
        return catalog_path, evaluator_path
    return None


def _canonical_root_imports(root: Path) -> bool:
    """Verify that the hash-bound evaluator can actually be imported."""

    verified = _verified_canonical_layout(root)
    if verified is None:
        return False
    _catalog_path, evaluator_path = verified
    try:
        spec = importlib.util.spec_from_file_location(
            "wuyou28_canonical_vip100_probe", evaluator_path
        )
        if spec is None or spec.loader is None:
            return False
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return callable(getattr(module, "evaluate_formula", None))
    except (OSError, ImportError, TypeError, ValueError):
        return False


def _packaged_canonical_roots() -> tuple[Path, ...]:
    """Return immutable canonical resource locations shipped with a build."""

    roots: list[Path] = []
    executable_root = Path(sys.executable).resolve().parent
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(Path(meipass) / "vip100_canonical")
    roots.extend(
        (
            executable_root / "_internal" / "vip100_canonical",
            executable_root / "vip100_canonical",
        )
    )
    # Development runs use the same resource tree that the PyInstaller spec
    # places at ``_internal/vip100_canonical`` in a packaged runtime.
    roots.append(Path(__file__).resolve().parents[1] / "resources" / "vip100_canonical")
    return tuple(roots)


def resolve_canonical_engine_root() -> Path | None:
    """Resolve packaged-first, hash-bound canonical resources fail-closed."""

    configured = os.environ.get("VIP100_CANONICAL_ENGINE_ROOT")
    candidates: list[Path] = []
    candidates.extend(_packaged_canonical_roots())
    for candidate in candidates:
        root = candidate.expanduser().resolve()
        if _canonical_root_imports(root):
            return root
    if configured:
        root = Path(configured).expanduser().resolve()
        return root if _canonical_root_imports(root) else None
    if getattr(sys, "frozen", False):
        executable_root = Path(sys.executable).resolve().parent
        candidates.extend((executable_root / "vip100", executable_root.parent / "vip100"))
    local_appdata = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    candidates.append(local_appdata / "无忧28" / "vip100")
    # This is a known historical project root recorded by the existing
    # integration path resolver. It is accepted only after the hash/layout
    # checks above; the current research catalog cannot pass those checks.
    candidates.append(
        Path.home() / "Documents" / "Codex" / "2026-09-25" / "vip" / "research" / "vip_formula_engine"
    )
    seen: set[str] = set()
    for candidate in candidates:
        root = candidate.expanduser().resolve()
        key = os.path.normcase(str(root))
        if key in seen:
            continue
        seen.add(key)
        if _canonical_root_imports(root):
            return root
    return None


def _load_evaluator(root: Path) -> Callable[..., Any]:
    """Load only an evaluator paired with the protected frozen catalog."""

    verified = _verified_canonical_layout(root)
    if verified is None:
        raise HistorySyncError(
            "canonical evaluator root is missing, unpaired, or not bound to the protected ceac catalog"
        )
    _catalog_path, evaluator_path = verified
    if not evaluator_path.is_file():
        raise HistorySyncError(f"canonical evaluator not found: {evaluator_path}")
    spec = importlib.util.spec_from_file_location(
        "wuyou28_canonical_vip100_evaluator", evaluator_path
    )
    if spec is None or spec.loader is None:
        raise HistorySyncError(f"unable to load canonical evaluator: {evaluator_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    evaluator = getattr(module, "evaluate_formula", None)
    if not callable(evaluator):
        raise HistorySyncError("canonical evaluator has no evaluate_formula")
    return evaluator


class FrozenCanonicalReconstructor:
    """Reconstruct with the history-bound ceac catalog and frozen evaluator."""

    def __init__(
        self,
        history_path: str | Path,
        *,
        evaluator: Callable[..., Any] | None = None,
        engine_root: str | Path | None = None,
    ) -> None:
        self.history_path = Path(history_path).resolve()
        self.evaluator = evaluator
        if self.evaluator is None:
            configured = engine_root or os.environ.get("VIP100_CANONICAL_ENGINE_ROOT")
            root = Path(configured).resolve() if configured else resolve_canonical_engine_root()
            if root is None:
                raise HistorySyncError(
                    "no verified canonical evaluator root found; refusing an unverified catalog"
                )
            self.evaluator = _load_evaluator(root)

    def _catalog(self, connection: sqlite3.Connection) -> tuple[list[dict[str, str]], str]:
        hashes = {
            str(row[0])
            for row in connection.execute(
                "SELECT DISTINCT algorithm_hash FROM vip100_reconstructed_runs WHERE source_type=?",
                (SOURCE_TYPE,),
            )
        }
        if hashes != {PROTECTED_ALGORITHM_HASH}:
            raise HistorySyncError("history algorithm hash is not the protected ceac hash")
        latest = int(
            connection.execute(
                """SELECT MAX(r.target_issue) FROM vip100_reconstructed_runs r WHERE r.source_type=?
                   AND (SELECT COUNT(*) FROM vip100_reconstructed_predictions p
                        WHERE p.target_issue=r.target_issue AND p.source_type=?)=100""",
                (SOURCE_TYPE, SOURCE_TYPE),
            ).fetchone()[0]
        )
        rows = connection.execute(
            """SELECT algorithm_id, algorithm_order, formula, formula_hash
               FROM vip100_reconstructed_predictions
               WHERE target_issue=? AND source_type=? ORDER BY algorithm_order""",
            (latest, SOURCE_TYPE),
        ).fetchall()
        if len(rows) != 100 or [int(item["algorithm_order"]) for item in rows] != list(range(1, 101)):
            raise HistorySyncError("protected history catalog is not exactly 100 ordered algorithms")
        catalog: list[dict[str, str]] = []
        for item in rows:
            formula = str(item["formula"])
            formula_hash = hashlib.sha256(formula.encode("utf-8")).hexdigest()
            if formula_hash != str(item["formula_hash"]):
                raise HistorySyncError("protected history formula hash mismatch")
            catalog.append({"algorithm_id": str(item["algorithm_id"]), "formulaText": formula})
        return catalog, PROTECTED_ALGORITHM_HASH

    def _calculate_all(
        self,
        history: Iterable[dict[str, Any]],
        catalog: list[dict[str, str]],
        target_issue: int,
        *,
        calculated_at: str | None = None,
        as_of: str | None = None,
    ) -> dict[str, Any]:
        timestamp = calculated_at or datetime.now(timezone.utc).isoformat()
        records: list[dict[str, Any]] = []
        for item in catalog:
            evaluation = self.evaluator(
                item["formulaText"], target_issue, list(history), as_of=as_of
            )
            prediction = int(evaluation.prediction)
            if not 0 <= prediction <= 27:
                raise HistorySyncError("canonical evaluator emitted an invalid prediction")
            records.append(
                {
                    "target_issue": str(target_issue),
                    "algorithm_id": item["algorithm_id"],
                    "algorithm_name": item["algorithm_id"],
                    "formulaText": item["formulaText"],
                    "local_prediction": prediction,
                    "combination": ("大" if prediction >= 14 else "小")
                    + ("双" if prediction % 2 == 0 else "单"),
                    "calculated_at": timestamp,
                    "engine_version": "VIP100LocalEngine/FROZEN_CANONICAL",
                }
            )
        return {
            "record_count": len(records),
            "records": records,
            "engine_version": "VIP100LocalEngine/FROZEN_CANONICAL",
            # build_replay_payload verifies this value against the protected
            # production hash; the current research catalog is never consulted.
            "catalog_sha256": PROTECTED_ALGORITHM_HASH,
        }

    def payload(
        self,
        target_issue: int,
        draws_by_issue: dict[int, dict[str, Any]],
        catalog: list[dict[str, str]],
    ) -> dict[str, Any]:
        return build_replay_payload(
            target_issue,
            draws_by_issue,
            catalog,
            PROTECTED_ALGORITHM_HASH,
            self._calculate_all,
            generated_at=datetime.now(timezone.utc).isoformat(),
        )


class HistorySyncCoordinator:
    """Single authoritative updater with staging, rollback and coalescing."""

    def __init__(
        self,
        history_path: str | Path,
        draw_path: str | Path,
        *,
        reconstructor: FrozenCanonicalReconstructor | None = None,
        retention_limit: int = RETENTION_LIMIT,
        replace: Callable[[Path, Path], None] | None = None,
    ) -> None:
        self.history_path = Path(history_path).resolve()
        self.draw_path = Path(draw_path).resolve()
        self.retention_limit = max(1, int(retention_limit))
        self.reconstructor = reconstructor or FrozenCanonicalReconstructor(self.history_path)
        self._replace = replace or os.replace
        self._lock = threading.Lock()
        self._active = False
        self._pending = False
        self._shutdown = False
        self._last_result = HistorySyncResult(status="NOT_STARTED")
        self._executor = None

    @property
    def active(self) -> bool:
        with self._lock:
            return self._active

    @property
    def last_result(self) -> HistorySyncResult:
        with self._lock:
            return self._last_result

    def history_sync_status(self) -> dict[str, Any]:
        """Return the current status contract for Strategy Lab/runtime health."""

        with self._lock:
            result = self._last_result.as_dict()
            result["status"] = "SYNCING" if self._active else result.get("status")
            result["gap_count"] = int(result.get("gap_count") or 0)
            return result

    def request_sync(self) -> HistorySyncResult:
        """Request a run without starting a second concurrent updater."""

        with self._lock:
            if self._shutdown:
                return HistorySyncResult(status="STOPPED", last_error="coordinator is shut down")
            if self._active:
                self._pending = True
                return HistorySyncResult(status="COALESCED", last_error="run already active")
        return self.sync()

    def sync_async(self):
        """Run catch-up off the GUI thread and return a Future-like object."""

        from concurrent.futures import Future, ThreadPoolExecutor

        with self._lock:
            if self._shutdown:
                future = Future()
                future.set_result(
                    HistorySyncResult(status="STOPPED", last_error="coordinator is shut down")
                )
                return future
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=1, thread_name_prefix="vip100-history-sync"
                )
        return self._executor.submit(self.sync)

    def shutdown(self, *, wait: bool = False) -> None:
        """Release the private worker without affecting the history database."""

        with self._lock:
            self._shutdown = True
            self._pending = False
            executor = self._executor
            self._executor = None
        if executor is not None:
            executor.shutdown(wait=wait, cancel_futures=not wait)

    def sync(self) -> HistorySyncResult:
        with self._lock:
            if self._shutdown:
                return HistorySyncResult(status="STOPPED", last_error="coordinator is shut down")
            if self._active:
                self._pending = True
                return HistorySyncResult(status="COALESCED", last_error="run already active")
            self._active = True
        started = time.perf_counter()
        result: HistorySyncResult
        try:
            result = self._sync_once(started)
        except Exception as exc:
            error_type = str(getattr(exc, "error_type", type(exc).__name__))
            result = HistorySyncResult(
                status="FAILED",
                last_error=f"{error_type}: {exc}",
                failure_stage=str(getattr(exc, "failure_stage", "sync")),
                error_type=error_type,
                recovery_blocked=bool(getattr(exc, "recovery_blocked", False)),
                cleanup_ok=bool(getattr(exc, "cleanup_ok", True)),
                evidence_path=getattr(exc, "evidence_path", None),
                duration_ms=round((time.perf_counter() - started) * 1000, 3),
            )
            LOGGER.exception(
                "VIP100 history sync failed stage=%s error_type=%s target=%s recovery_blocked=%s evidence=%s",
                result.failure_stage,
                result.error_type,
                self.history_path,
                result.recovery_blocked,
                result.evidence_path or "-",
            )
        with self._lock:
            rerun = self._pending and not self._shutdown
            self._pending = False
            self._last_result = result
            self._active = False
        # A draw signal received while this run was active gets one coalesced
        # follow-up; the next run re-reads the official latest issue.
        if rerun:
            return self.sync()
        return result

    def _replace_with_retry(self, source: Path, destination: Path) -> None:
        """Retry only transient Windows sharing conflicts during atomic swap."""
        for attempt in range(5):
            try:
                self._replace(source, destination)
                return
            except OSError as exc:
                winerror = getattr(exc, "winerror", None)
                transient = winerror in {32, 33}
                if not transient or attempt == 4:
                    raise
                delay = 0.05 * (2**attempt)
                LOGGER.warning(
                    "VIP100 history replace sharing conflict attempt=%s source=%s destination=%s error=%s",
                    attempt + 1,
                    source,
                    destination,
                    exc,
                )
                time.sleep(delay)

    @staticmethod
    def _file_sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()

    @staticmethod
    def _assert_no_sqlite_sidecars(path: Path) -> None:
        sidecars = [Path(f"{path}{suffix}") for suffix in ("-wal", "-shm")]
        present = [str(item) for item in sidecars if item.exists()]
        if present:
            raise HistorySyncError(
                "refusing history replacement while SQLite sidecars exist: "
                + ", ".join(present)
            )

    @staticmethod
    def _probe_windows_delete_access(path: Path) -> None:
        """Request DELETE access without mutating the target.

        SQLite readers that were opened without FILE_SHARE_DELETE cause
        ERROR_SHARING_VIOLATION here. ACL failures remain ERROR_ACCESS_DENIED
        and are deliberately not treated as transient sharing conflicts.
        """

        if os.name != "nt":
            return
        import ctypes
        from ctypes import wintypes

        create_file = ctypes.WinDLL("kernel32", use_last_error=True).CreateFileW
        create_file.argtypes = (
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        )
        create_file.restype = wintypes.HANDLE
        handle = create_file(
            str(path),
            0x00010000,  # DELETE
            0x00000001 | 0x00000002 | 0x00000004,  # share read/write/delete
            None,
            3,  # OPEN_EXISTING
            0x00000080,  # FILE_ATTRIBUTE_NORMAL
            None,
        )
        invalid_handle = wintypes.HANDLE(-1).value
        if handle == invalid_handle:
            raise ctypes.WinError(ctypes.get_last_error())
        ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(handle)

    def _assert_replacement_ready(self) -> None:
        assert_restore_not_blocked(self.history_path)
        if not self.history_path.is_file():
            raise FileNotFoundError(self.history_path)
        if self.history_path.is_symlink():
            raise HistorySyncError(
                f"refusing history replacement through a symbolic link: {self.history_path}"
            )
        self._assert_no_sqlite_sidecars(self.history_path)
        self._probe_windows_delete_access(self.history_path)

    def _preflight_with_retry(self) -> None:
        for attempt in range(5):
            try:
                self._assert_replacement_ready()
                return
            except OSError as exc:
                if getattr(exc, "winerror", None) not in {32, 33} or attempt == 4:
                    raise
                LOGGER.warning(
                    "VIP100 history preflight sharing conflict attempt=%s target=%s error=%s: %s",
                    attempt + 1,
                    self.history_path,
                    type(exc).__name__,
                    exc,
                )
                time.sleep(0.05 * (2**attempt))

    @staticmethod
    def _check_sqlite_source(path: Path) -> None:
        with _readonly(path) as connection:
            quick_check = str(connection.execute("PRAGMA quick_check").fetchone()[0])
            if quick_check != "ok":
                raise HistorySyncError(
                    f"history source quick_check failed: {quick_check}"
                )

    @staticmethod
    def _write_recovery_block_marker(
        target: Path,
        *,
        stage_dir: Path,
        lkg: Path,
        publish_error: BaseException,
        rollback_error: BaseException,
    ) -> Path:
        marker = restore_block_marker_path(target)
        temporary = marker.with_name(f".{marker.name}.{uuid4().hex}.tmp")
        payload = {
            "status": "ROLLBACK_FAILED",
            "operation": "vip100_history_sync",
            "database": str(target),
            "stage_directory": str(stage_dir),
            "last_known_good": str(lkg),
            "publish_error": f"{type(publish_error).__name__}: {publish_error}",
            "rollback_error": f"{type(rollback_error).__name__}: {rollback_error}",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(temporary, marker)
        return marker

    @staticmethod
    def _cleanup_stage_directory(stage_dir: Path) -> bool:
        for attempt in range(5):
            try:
                shutil.rmtree(stage_dir)
                return not stage_dir.exists()
            except FileNotFoundError:
                return True
            except OSError as exc:
                if getattr(exc, "winerror", None) not in {32, 33} or attempt == 4:
                    LOGGER.warning(
                        "VIP100 history cleanup failed stage=cleanup path=%s error=%s: %s",
                        stage_dir,
                        type(exc).__name__,
                        exc,
                    )
                    return False
                time.sleep(0.05 * (2**attempt))
        return not stage_dir.exists()

    @staticmethod
    def _draws(connection: sqlite3.Connection) -> tuple[list[dict[str, Any]], dict[int, dict[str, Any]]]:
        rows = []
        for row in connection.execute(
            """SELECT nbr, draw_time, number, combination
               FROM yu28_draws ORDER BY length(nbr), nbr"""
        ):
            issue = str(row["nbr"])
            number = str(row["number"] or "")
            if not issue.isdigit() or not number or not str(row["draw_time"] or ""):
                continue
            item = {
                "issue": issue,
                "draw_time": str(row["draw_time"]),
                "number": number,
            }
            rows.append(item)
        return rows, {int(item["issue"]): item for item in rows}

    @staticmethod
    def _history_latest(connection: sqlite3.Connection) -> int | None:
        row = connection.execute(
            """SELECT MAX(r.target_issue) FROM vip100_reconstructed_runs r
               WHERE r.source_type=? AND r.prediction_count=100
                 AND (SELECT COUNT(*) FROM vip100_reconstructed_predictions p
                      WHERE p.target_issue=r.target_issue AND p.source_type=?)=100""",
            (SOURCE_TYPE, SOURCE_TYPE),
        ).fetchone()
        return None if row is None or row[0] is None else int(row[0])

    @staticmethod
    def _preserved_records_unchanged(stage: Path, original: Path, issues: set[int]) -> bool:
        """Compare every retained value in SQLite, including full formula text.

        Primary-key joins avoid serializing the entire retained history twice
        in Python. Both directions detect inserted, removed, or changed rows.
        The attached source is read-only, and all handles close before publish.
        """
        if not issues:
            return True
        placeholders = ",".join("?" for _ in issues)
        with _readonly(stage) as connection:
            connection.execute("ATTACH DATABASE ? AS original", (original.resolve().as_uri() + "?mode=ro",))
            connection.execute("BEGIN")
            for table in ("vip100_reconstructed_runs", "vip100_reconstructed_predictions"):
                info = list(connection.execute(f'PRAGMA main.table_info("{table}")'))
                original_info = list(connection.execute(f'PRAGMA original.table_info("{table}")'))
                if [tuple(row) for row in info] != [tuple(row) for row in original_info]:
                    return False
                columns = [str(row[1]) for row in info]
                keys = [str(row[1]) for row in info if row[5]]
                join = " AND ".join(f'a."{key}" IS b."{key}"' for key in keys)
                equal = " AND ".join(f'a."{column}" IS b."{column}"' for column in columns)
                for left, right in (("main", "original"), ("original", "main")):
                    changed = connection.execute(
                        f'SELECT 1 FROM {left}."{table}" a LEFT JOIN {right}."{table}" b ON {join} '
                        f'WHERE a.target_issue IN ({placeholders}) '
                        f'AND (b.target_issue IS NULL OR NOT ({equal})) LIMIT 1',
                        tuple(sorted(issues)),
                    ).fetchone()
                    if changed is not None:
                        return False
        return True

    def _sync_once(self, started: float) -> HistorySyncResult:
        phase = "source_validation"
        stage_dir: Path | None = None
        preserve_evidence = False
        result: HistorySyncResult | None = None
        try:
            assert_restore_not_blocked(self.history_path)
            self._check_sqlite_source(self.history_path)
            phase = "source_read"
            with _readonly(self.history_path) as history, _readonly(self.draw_path) as draws:
                source_latest = self._history_latest(history)
                draw_rows, draws_by_issue = self._draws(draws)
                valid_issues = eligible_issues(draw_rows, limit=500000)
                if not valid_issues:
                    raise HistorySyncError("official draw database has no valid seven-draw history")
                keep_issues = {int(issue) for issue in valid_issues[-self.retention_limit :]}
                production_latest = max(keep_issues)
                present = {
                    int(row[0])
                    for row in history.execute(
                        "SELECT target_issue FROM vip100_reconstructed_runs WHERE source_type=?",
                        (SOURCE_TYPE,),
                    )
                }
                existing = {
                    int(row[0]) for row in history.execute(
                        """SELECT r.target_issue FROM vip100_reconstructed_runs r WHERE r.source_type=?
                           AND (SELECT COUNT(*) FROM vip100_reconstructed_predictions p
                                WHERE p.target_issue=r.target_issue AND p.source_type=?)=100""",
                        (SOURCE_TYPE, SOURCE_TYPE),
                    )
                }
                missing = sorted(keep_issues - existing)
                prediction_rows = int(history.execute(
                    "SELECT COUNT(*) FROM vip100_reconstructed_predictions"
                ).fetchone()[0])
                if (not missing and source_latest == production_latest and present == keep_issues
                        and prediction_rows == len(keep_issues) * 100):
                    return HistorySyncResult(
                        status="NOOP",
                        source_latest=str(source_latest) if source_latest is not None else None,
                        production_latest=str(production_latest),
                        final_latest=str(source_latest) if source_latest is not None else None,
                        row_count=len(existing),
                        prediction_row_count=prediction_rows,
                        history_source_signature=history_source_signature(self.history_path),
                        duration_ms=round((time.perf_counter() - started) * 1000, 3),
                    )
                catalog, algorithm_hash = self.reconstructor._catalog(history)
                if algorithm_hash != PROTECTED_ALGORITHM_HASH:
                    raise HistorySyncError("canonical hash mismatch")

            phase = "replacement_preflight"
            self._preflight_with_retry()
            original_hash = self._file_sha256(self.history_path)
            original_signature = history_source_signature(self.history_path)

            phase = "stage_create"
            stage_dir = Path(
                tempfile.mkdtemp(
                    prefix=".vip100-history-stage-", dir=str(self.history_path.parent)
                )
            )
            stage = stage_dir / self.history_path.name
            lkg = stage_dir / f"{self.history_path.name}.lkg"
            shutil.copy2(self.history_path, stage)

            phase = "stage_update"
            connection = sqlite3.connect(stage)
            try:
                connection.execute("PRAGMA foreign_keys=ON")
                connection.execute("BEGIN IMMEDIATE")
                try:
                    for issue in missing:
                        # An interrupted older writer can leave a run with
                        # fewer than 100 predictions. Rebuild that batch only
                        # in staging, preserving every complete retained run.
                        connection.execute("DELETE FROM vip100_reconstructed_predictions WHERE target_issue=?", (issue,))
                        connection.execute("DELETE FROM vip100_reconstructed_runs WHERE target_issue=?", (issue,))
                        payload = self.reconstructor.payload(issue, draws_by_issue, catalog)
                        draw = draws_by_issue[issue]
                        actual = self._actual_combination(
                            draw["number"], draw.get("combination")
                        )
                        ReplayStore._write_batch(
                            connection,
                            payload,
                            actual_result=str(draw["number"]),
                            actual_combination=actual,
                        )
                    placeholders = ",".join("?" for _ in keep_issues)
                    connection.execute(
                        f"DELETE FROM vip100_reconstructed_predictions WHERE target_issue NOT IN ({placeholders})",
                        tuple(sorted(keep_issues)),
                    )
                    connection.execute(
                        f"DELETE FROM vip100_reconstructed_runs WHERE target_issue NOT IN ({placeholders})",
                        tuple(sorted(keep_issues)),
                    )
                    connection.commit()
                except Exception:
                    connection.rollback()
                    raise
            finally:
                connection.close()

            phase = "stage_validation"
            self._validate_stage(stage, keep_issues, production_latest)
            if not self._preserved_records_unchanged(stage, self.history_path, keep_issues & existing):
                raise HistorySyncError("preserved records changed in staging")

            phase = "lkg_prepare"
            shutil.copy2(self.history_path, lkg)
            if self._file_sha256(lkg) != original_hash:
                raise HistorySyncError("last-known-good copy hash mismatch")

            phase = "publish_preflight"
            self._preflight_with_retry()
            published = False
            publish_error: BaseException | None = None
            try:
                phase = "publish"
                self._replace_with_retry(stage, self.history_path)
                published = True
                phase = "post_publish_validation"
                post = self._validate_stage(
                    self.history_path, keep_issues, production_latest
                )
            except Exception as exc:
                publish_error = exc
                if not published:
                    try:
                        published = (
                            not self.history_path.is_file()
                            or self._file_sha256(self.history_path) != original_hash
                        )
                    except OSError:
                        published = True
                if not published:
                    raise HistorySyncStageError(phase, exc) from exc

                phase = "rollback"
                try:
                    self._preflight_with_retry()
                    self._replace_with_retry(lkg, self.history_path)
                    self._check_sqlite_source(self.history_path)
                    if self._file_sha256(self.history_path) != original_hash:
                        raise HistorySyncError("history rollback hash mismatch")
                except Exception as rollback_error:
                    preserve_evidence = True
                    marker: Path | None = None
                    try:
                        marker = self._write_recovery_block_marker(
                            self.history_path,
                            stage_dir=stage_dir,
                            lkg=lkg,
                            publish_error=publish_error,
                            rollback_error=rollback_error,
                        )
                    except Exception:
                        LOGGER.exception(
                            "VIP100 history rollback failed and block marker creation failed target=%s evidence=%s",
                            self.history_path,
                            stage_dir,
                        )
                    raise HistoryRecoveryBlockedError(
                        "rollback",
                        rollback_error,
                        marker=marker,
                        evidence_path=stage_dir,
                    ) from publish_error
                raise HistorySyncStageError(
                    "post_publish_validation", publish_error
                ) from publish_error

            signature = history_source_signature(self.history_path)
            result = HistorySyncResult(
                status="SUCCESS",
                source_latest=str(source_latest) if source_latest is not None else None,
                production_latest=str(production_latest),
                final_latest=str(post["latest"]),
                gap_count=len(missing),
                appended_count=len(missing),
                row_count=int(post["rows"]),
                prediction_row_count=int(post["predictions"]),
                history_source_signature=signature,
                cache_invalidated=signature != original_signature,
                preserved_record_changed_count=0,
                future_leak_count=int(post["future_leaks"]),
                last_success=datetime.now(timezone.utc).isoformat(),
                duration_ms=round((time.perf_counter() - started) * 1000, 3),
            )
        except Exception as exc:
            if stage_dir is not None and not preserve_evidence:
                cleanup_ok = self._cleanup_stage_directory(stage_dir)
                if not cleanup_ok:
                    setattr(exc, "cleanup_ok", False)
                    setattr(exc, "evidence_path", str(stage_dir))
            elif preserve_evidence:
                setattr(exc, "cleanup_ok", False)
            if isinstance(exc, HistorySyncStageError):
                raise
            raise HistorySyncStageError(phase, exc) from exc

        assert result is not None
        if stage_dir is not None:
            cleanup_ok = self._cleanup_stage_directory(stage_dir)
            if not cleanup_ok:
                result = dataclass_replace(
                    result,
                    cleanup_ok=False,
                    evidence_path=str(stage_dir),
                )
        return result

    @staticmethod
    def _actual_combination(number: str, stored: str | None) -> str:
        if stored in COMBINATIONS:
            return str(stored)
        try:
            total = int(number.rsplit("=", 1)[1])
        except (AttributeError, ValueError, IndexError) as exc:
            raise HistorySyncError("official draw has no valid combination") from exc
        return ("大" if total >= 14 else "小") + ("双" if total % 2 == 0 else "单")

    @staticmethod
    def _validate_stage(path: Path, keep_issues: set[int], production_latest: int) -> dict[str, int | str]:
        with _readonly(path) as connection:
            integrity = str(connection.execute("PRAGMA integrity_check").fetchone()[0])
            if integrity != "ok":
                raise HistorySyncError(f"staged history integrity check failed: {integrity}")
            if connection.execute("PRAGMA foreign_key_check").fetchall():
                raise HistorySyncError("staged history foreign key check failed")
            rows = int(connection.execute("SELECT COUNT(*) FROM vip100_reconstructed_runs").fetchone()[0])
            predictions = int(connection.execute("SELECT COUNT(*) FROM vip100_reconstructed_predictions").fetchone()[0])
            latest = int(connection.execute("SELECT MAX(target_issue) FROM vip100_reconstructed_runs").fetchone()[0])
            duplicates = int(connection.execute("""SELECT COUNT(*) FROM (
                SELECT target_issue, COUNT(*) n FROM vip100_reconstructed_runs
                GROUP BY target_issue HAVING n > 1)""").fetchone()[0])
            incomplete = int(connection.execute("""SELECT COUNT(*) FROM (
                SELECT r.target_issue FROM vip100_reconstructed_runs r
                LEFT JOIN vip100_reconstructed_predictions p ON p.target_issue=r.target_issue
                GROUP BY r.target_issue HAVING COUNT(p.algorithm_id) <> 100)""").fetchone()[0])
            invalid = int(
                connection.execute(
                    """SELECT COUNT(*) FROM vip100_reconstructed_predictions
                       WHERE prediction NOT BETWEEN 0 AND 27
                          OR combination NOT IN ('大单','大双','小单','小双')"""
                ).fetchone()[0]
            )
            hash_errors = int(
                connection.execute(
                    "SELECT COUNT(*) FROM vip100_reconstructed_runs WHERE algorithm_hash<>?",
                    (PROTECTED_ALGORITHM_HASH,),
                ).fetchone()[0]
            )
            future_leaks = int(connection.execute(
                "SELECT COUNT(*) FROM vip100_reconstructed_runs WHERE as_of_issue>=target_issue OR input_end_issue>=target_issue"
            ).fetchone()[0])
            if set(int(row[0]) for row in connection.execute("SELECT target_issue FROM vip100_reconstructed_runs")) != keep_issues:
                raise HistorySyncError("staged history does not match the eligible rolling window")
            if latest != production_latest or rows != len(keep_issues) or predictions != rows * 100:
                raise HistorySyncError("staged history latest or row count mismatch")
            if duplicates or incomplete or invalid or hash_errors or future_leaks:
                raise HistorySyncError("staged history structural or future-leak check failed")
            return {"latest": latest, "rows": rows, "predictions": predictions, "future_leaks": future_leaks}


__all__ = [
    "FrozenCanonicalReconstructor",
    "HistorySyncCoordinator",
    "HistorySyncError",
    "HistorySyncResult",
    "PROTECTED_ALGORITHM_HASH",
    "RETENTION_LIMIT",
    "history_source_signature",
    "resolve_canonical_engine_root",
]
