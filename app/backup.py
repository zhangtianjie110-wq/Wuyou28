from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path, PurePosixPath
import hashlib
import os
import json
import logging
import shutil
import time
import tempfile
from typing import Iterable
from uuid import uuid4

from .constants import BACKUP_DIR, CONFIG_DIR, STRATEGIES_DIR


LOGGER = logging.getLogger(__name__)
RESTORE_BLOCK_MARKER_SUFFIX = ".restore-blocked.json"


class RestorePreconditionError(RuntimeError):
    """Raised before any target changes when offline restore is not safe."""


class RestoreTransactionError(RuntimeError):
    """Raised when a restore failed but all changed targets were rolled back."""


class RestoreRollbackError(RestoreTransactionError):
    """Raised when rollback is incomplete and runtime access must stay blocked."""

    def __init__(self, message: str, report: dict[str, object]):
        super().__init__(message)
        self.report = report


@dataclass
class _RestoreEntry:
    relative: str
    source: Path
    target: Path
    sqlite: bool
    staged: Path
    rollback: Path
    directory: bool = False
    existed: bool = False
    before_sha256: str | None = None
    before_state: dict[str, str] | None = None
    replaced: bool = False
    target_retired: bool = False


def restore_block_marker_path(database_path: str | Path) -> Path:
    target = Path(database_path)
    return target.with_name(f".{target.name}{RESTORE_BLOCK_MARKER_SUFFIX}")


def _restore_journals(database_path: str | Path) -> list[Path]:
    target = Path(database_path)
    pattern = f".{target.name}.restore-*.json"
    return sorted(target.parent.glob(pattern)) if target.parent.is_dir() else []


def assert_restore_not_blocked(database_path: str | Path) -> None:
    """Refuse database use while an incomplete restore still needs recovery."""

    marker = restore_block_marker_path(database_path)
    if marker.exists():
        raise RestorePreconditionError(f"检测到恢复回滚失败标记：{marker}")
    for journal in _restore_journals(database_path):
        try:
            status = str(json.loads(journal.read_text(encoding="utf-8")).get("status") or "")
        except (OSError, ValueError, TypeError):
            status = "UNKNOWN"
        if status not in {"COMMITTED", "ROLLED_BACK"}:
            raise RestorePreconditionError(f"检测到未完成的恢复事务：{journal}")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalise_manifest_path(value: object) -> str:
    text = str(value or "").replace("\\", "/")
    relative = PurePosixPath(text)
    if not text or relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
        raise ValueError(f"备份清单包含不安全路径：{text!r}")
    return relative.as_posix()


def _cleanup_temporary_path(path: Path, *, stage: str, attempts: int = 5) -> bool:
    """Best-effort cleanup with retries for brief Windows scanner locks."""

    for attempt in range(max(1, int(attempts))):
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
            return not path.exists()
        except OSError as exc:
            if attempt + 1 >= attempts:
                LOGGER.warning(
                    "temporary backup cleanup failed stage=%s path=%s error=%s: %s",
                    stage,
                    path,
                    type(exc).__name__,
                    exc,
                )
                return False
            time.sleep(0.05 * (attempt + 1))
    return not path.exists()


def backup_database(database_path: str | Path, backup_dir: str | Path = BACKUP_DIR) -> Path:
    source = Path(database_path)
    if not source.exists():
        raise FileNotFoundError("数据库文件不存在")
    destination_dir = Path(backup_dir)
    destination_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    destination = destination_dir / f"wuyou28_backup_{timestamp}.db"
    # SQLite 在线备份 API 能在 WAL 模式下得到一致快照，避免只复制主文件时遗漏事务。
    try:
        source_connection = sqlite3.connect(source)
        try:
            destination_connection = sqlite3.connect(destination)
            try:
                source_connection.backup(destination_connection)
                destination_connection.commit()
            finally:
                destination_connection.close()
        finally:
            source_connection.close()
    except Exception:
        _cleanup_temporary_path(destination, stage="standalone-backup")
        raise
    return destination


def daily_backup(database_path: str | Path, backup_dir: str | Path = BACKUP_DIR) -> Path | None:
    destination_dir = Path(backup_dir)
    destination_dir.mkdir(parents=True, exist_ok=True)
    today_prefix = f"wuyou28_backup_{date.today().strftime('%Y%m%d')}_"
    if any(path.name.startswith(today_prefix) for path in destination_dir.glob("*.db")):
        return None
    return backup_database(database_path, destination_dir)


def restore_database(
    backup_path: str | Path,
    database_path: str | Path,
    *,
    overwrite: bool = False,
) -> Path:
    """Restore a consistent SQLite snapshot without touching the source.

    The default refuses to replace an existing database.  When replacement is
    explicitly enabled, the restored file is written beside the target first
    and atomically moved into place after the SQLite backup completes.
    """

    source = Path(backup_path)
    target = Path(database_path)
    if not source.exists():
        raise FileNotFoundError("备份文件不存在")
    if target.exists() and not overwrite:
        raise FileExistsError("目标数据库已存在；恢复覆盖必须显式设置 overwrite=True")
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=".r", dir=target.parent)
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        source_connection = sqlite3.connect(source)
        try:
            destination_connection = sqlite3.connect(temporary)
            try:
                source_connection.backup(destination_connection)
                destination_connection.commit()
            finally:
                destination_connection.close()
        finally:
            source_connection.close()
        os.replace(temporary, target)
    except Exception:
        _cleanup_temporary_path(temporary, stage="sqlite-restore")
        raise
    return target


def database_integrity(path: str | Path) -> bool:
    """Run SQLite's read-only integrity check without creating or changing data."""
    source = Path(path)
    if not source.is_file():
        return False
    connection = sqlite3.connect(f"file:{source.resolve()}?mode=ro", uri=True)
    try:
        result = connection.execute("PRAGMA integrity_check").fetchone()
        return bool(result and str(result[0]).lower() == "ok")
    finally:
        connection.close()


def _copy_directory(source: Path, target: Path) -> list[str]:
    copied: list[str] = []
    if not source.is_dir():
        return copied
    for item in source.rglob("*"):
        if not item.is_file():
            continue
        relative = item.relative_to(source)
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, destination)
        copied.append((Path(target.name) / relative).as_posix())
    return copied


def _publish_directory(source: Path, target: Path) -> None:
    """Atomically publish a bundle, tolerating brief Windows scanner locks."""
    for attempt in range(5):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.05 * (attempt + 1))


def _prune_backup_bundles(
    backup_dir: Path,
    retain: int,
    weekly_retain: int = 4,
    preserve: Iterable[Path] = (),
) -> None:
    preserved = {Path(path).resolve() for path in preserve}
    bundles = sorted(
        (
            path
            for path in backup_dir.glob("wuyou28_bundle_*")
            if path.is_dir() and path.resolve() not in preserved
        ),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    keep: set[Path] = set(bundles[: max(0, int(retain))])
    weekly: set[tuple[int, int]] = set()
    for bundle in bundles:
        if len(weekly) >= max(0, int(weekly_retain)):
            break
        timestamp = datetime.fromtimestamp(bundle.stat().st_mtime)
        iso = timestamp.isocalendar()
        key = (int(iso.year), int(iso.week))
        if key in weekly:
            continue
        weekly.add(key)
        keep.add(bundle)
    keep.update(preserved)
    for stale in bundles:
        if stale.resolve() in {path.resolve() for path in keep}:
            continue
        shutil.rmtree(stale)


def create_backup_bundle(
    database_path: str | Path,
    backup_dir: str | Path = BACKUP_DIR,
    *,
    config_dir: str | Path = CONFIG_DIR,
    strategy_db_path: str | Path | None = None,
    strategies_dir: str | Path = STRATEGIES_DIR,
    retain: int = 7,
    weekly_retain: int = 4,
    cadence: str = "manual",
    preserve: Iterable[str | Path] = (),
) -> Path:
    """Create a consistent runtime backup bundle.

    The primary SQLite database contains prediction records and the built-in
    experiment history. An optional strategy database and the mutable config
    and strategy directories are copied alongside it. The bundle is written
    in a temporary directory and renamed only after the manifest is complete.
    """
    source = Path(database_path)
    if not source.is_file():
        raise FileNotFoundError("数据库文件不存在")
    destination_dir = Path(backup_dir)
    destination_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    bundle = destination_dir / f"wuyou28_bundle_{timestamp}"
    temporary = Path(tempfile.mkdtemp(prefix=".b", dir=destination_dir))
    copied: list[str] = []
    try:
        database_target = temporary / "database.sqlite3"
        restore_database(source, database_target, overwrite=True)
        if not database_integrity(database_target):
            raise sqlite3.DatabaseError("主数据库备份完整性检查失败")
        copied.append("database.sqlite3")
        integrity = {"database.sqlite3": True}
        copied.extend(_copy_directory(Path(config_dir), temporary / "config"))
        copied.extend(_copy_directory(Path(strategies_dir), temporary / "strategies"))
        strategy_lab_source = source.with_name("strategy_lab.db")
        if strategy_lab_source.is_file():
            strategy_lab_target = temporary / "databases" / "strategy_lab.db"
            strategy_lab_target.parent.mkdir(parents=True, exist_ok=True)
            restore_database(strategy_lab_source, strategy_lab_target, overwrite=True)
            if not database_integrity(strategy_lab_target):
                raise sqlite3.DatabaseError("Strategy Lab备份完整性检查失败")
            strategy_lab_relative = (Path("databases") / strategy_lab_target.name).as_posix()
            copied.append(strategy_lab_relative)
            integrity[strategy_lab_relative] = True
        if strategy_db_path is not None and Path(strategy_db_path).is_file():
            strategy_target = temporary / "strategy" / "strategy_research.sqlite3"
            strategy_target.parent.mkdir(parents=True, exist_ok=True)
            restore_database(strategy_db_path, strategy_target, overwrite=True)
            if not database_integrity(strategy_target):
                raise sqlite3.DatabaseError("Strategy Research备份完整性检查失败")
            strategy_relative = (Path("strategy") / strategy_target.name).as_posix()
            copied.append(strategy_relative)
            integrity[strategy_relative] = True
        copied = sorted({_normalise_manifest_path(path) for path in copied})
        hashes = {relative: _sha256(temporary / PurePosixPath(relative)) for relative in copied}
        manifest = {
            "format": "WUYOU28_BACKUP_BUNDLE_V1",
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "cadence": str(cadence or "manual"),
            "database_source": str(source.resolve()),
            "files": copied,
            "database_integrity": True,
            "sqlite_integrity": integrity,
            "hash_algorithm": "sha256",
            "sha256": hashes,
        }
        (temporary / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        _publish_directory(temporary, bundle)
    except Exception:
        _cleanup_temporary_path(temporary, stage="bundle-creation")
        raise
    _prune_backup_bundles(
        destination_dir,
        retain,
        weekly_retain,
        preserve,
    )
    return bundle


def daily_backup_bundle(
    database_path: str | Path,
    backup_dir: str | Path = BACKUP_DIR,
    **kwargs,
) -> Path | None:
    """Create at most one complete backup bundle per calendar day."""
    destination_dir = Path(backup_dir)
    destination_dir.mkdir(parents=True, exist_ok=True)
    prefix = f"wuyou28_bundle_{date.today().strftime('%Y%m%d')}_"
    if any(path.name.startswith(prefix) for path in destination_dir.iterdir()):
        return None
    kwargs.setdefault("cadence", "daily")
    return create_backup_bundle(
        database_path,
        destination_dir,
        **kwargs,
    )


def _validate_backup_bundle(
    bundle: Path, *, allow_legacy_without_hashes: bool
) -> tuple[dict[str, object], list[str], dict[str, str]]:
    manifest_path = bundle / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError("备份包缺少manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("format") != "WUYOU28_BACKUP_BUNDLE_V1":
        raise ValueError("不支持的备份包格式")
    raw_files = manifest.get("files")
    if not isinstance(raw_files, list) or not raw_files:
        raise ValueError("备份清单缺少文件列表")
    files = [_normalise_manifest_path(value) for value in raw_files]
    if len(files) != len(set(files)):
        raise ValueError("备份清单包含重复文件")
    if "database.sqlite3" not in files:
        raise FileNotFoundError("备份包缺少主数据库")

    bundle_root = bundle.resolve()
    actual: list[str] = []
    for item in bundle.rglob("*"):
        if not item.is_file() or item == manifest_path:
            continue
        if item.is_symlink():
            raise ValueError(f"备份包不允许符号链接：{item}")
        try:
            item.resolve().relative_to(bundle_root)
        except ValueError as exc:
            raise ValueError(f"备份文件越出备份目录：{item}") from exc
        actual.append(_normalise_manifest_path(item.relative_to(bundle).as_posix()))
    if set(actual) != set(files):
        missing = sorted(set(files) - set(actual))
        unknown = sorted(set(actual) - set(files))
        raise ValueError(f"备份文件清单不一致 missing={missing} unknown={unknown}")

    hashes: dict[str, str] = {}
    raw_hashes = manifest.get("sha256")
    if raw_hashes is None:
        if not allow_legacy_without_hashes:
            raise RestorePreconditionError("旧版备份清单缺少SHA-256；需人工核验后显式启用兼容恢复")
        LOGGER.warning("legacy backup manifest has no sha256 bundle=%s", bundle)
    elif not isinstance(raw_hashes, dict) or manifest.get("hash_algorithm") != "sha256":
        raise ValueError("备份清单哈希格式无效")
    else:
        hashes = {
            _normalise_manifest_path(relative): str(value).lower()
            for relative, value in raw_hashes.items()
        }
        if set(hashes) != set(files):
            raise ValueError("备份清单哈希集合与文件列表不一致")
        for relative, expected in hashes.items():
            if len(expected) != 64 or any(character not in "0123456789abcdef" for character in expected):
                raise ValueError(f"备份清单哈希无效：{relative}")
            source = bundle / PurePosixPath(relative)
            if _sha256(source) != expected:
                raise ValueError(f"备份文件哈希校验失败：{relative}")

    if manifest.get("database_integrity") is not True:
        raise sqlite3.DatabaseError("备份包未通过完整性检查")
    integrity_flags = {
        _normalise_manifest_path(relative): bool(value)
        for relative, value in dict(manifest.get("sqlite_integrity") or {}).items()
    }
    sqlite_files = [
        relative
        for relative in (
            "database.sqlite3",
            "databases/strategy_lab.db",
            "strategy/strategy_research.sqlite3",
        )
        if relative in files
    ]
    for relative in sqlite_files:
        if integrity_flags.get(relative) is not True:
            raise sqlite3.DatabaseError(f"备份清单未确认SQLite完整性：{relative}")
        if not database_integrity(bundle / PurePosixPath(relative)):
            raise sqlite3.DatabaseError(f"备份包包含损坏的SQLite数据库：{relative}")
    return manifest, files, hashes


def _directory_state(path: Path) -> dict[str, str]:
    if not path.is_dir():
        return {}
    return {
        item.relative_to(path).as_posix(): _sha256(item)
        for item in sorted(path.rglob("*"))
        if item.is_file()
    }


def _replace_restore_file(source: Path, target: Path, *, stage: str) -> None:
    """Single fault-injection boundary for commit and rollback replacements."""

    del stage
    target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(source, target)


def _write_restore_state(path: Path, payload: dict[str, object]) -> None:
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(temporary, path)
    except Exception:
        _cleanup_temporary_path(temporary, stage="restore-state-write")
        raise


def _checkpoint_sqlite_for_restore(path: Path) -> None:
    if not path.is_file():
        return
    connection = sqlite3.connect(path, timeout=1.0)
    try:
        checkpoint = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if checkpoint and int(checkpoint[0]) != 0:
            raise RestorePreconditionError(f"SQLite WAL仍被占用：{path}")
        connection.execute("BEGIN EXCLUSIVE")
        connection.rollback()
    finally:
        connection.close()
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{path}{suffix}")
        if sidecar.exists():
            raise RestorePreconditionError(f"SQLite连接未完全关闭，仍存在旁路文件：{sidecar}")
    if not database_integrity(path):
        raise sqlite3.DatabaseError(f"恢复前目标数据库完整性检查失败：{path}")


def _build_restore_entries(
    bundle: Path,
    files: list[str],
    database_target: Path,
    config_dir: Path,
    strategy_db_path: Path | None,
    strategies_dir: Path,
    transaction_id: str,
) -> list[_RestoreEntry]:
    entries: list[_RestoreEntry] = []

    def add_file(relative: str, target: Path, *, sqlite_file: bool) -> None:
        if relative not in files:
            return
        entries.append(
            _RestoreEntry(
                relative=relative,
                source=bundle / PurePosixPath(relative),
                target=target,
                sqlite=sqlite_file,
                staged=target.with_name(f".{target.name}.restore-{transaction_id}.new"),
                rollback=target.with_name(f".{target.name}.restore-{transaction_id}.rollback"),
            )
        )

    add_file("database.sqlite3", database_target, sqlite_file=True)
    add_file(
        "databases/strategy_lab.db",
        database_target.with_name("strategy_lab.db"),
        sqlite_file=True,
    )
    if "strategy/strategy_research.sqlite3" in files:
        if strategy_db_path is None:
            raise RestorePreconditionError("备份包含策略研究库，但未提供恢复目标")
        add_file(
            "strategy/strategy_research.sqlite3",
            strategy_db_path,
            sqlite_file=True,
        )

    for prefix, source, target in (
        ("config/", bundle / "config", config_dir),
        ("strategies/", bundle / "strategies", strategies_dir),
    ):
        if any(relative.startswith(prefix) for relative in files):
            entries.append(
                _RestoreEntry(
                    relative=prefix.rstrip("/"),
                    source=source,
                    target=target,
                    sqlite=False,
                    directory=True,
                    staged=target.with_name(f".{target.name}.restore-{transaction_id}.new"),
                    rollback=target.with_name(f".{target.name}.restore-{transaction_id}.rollback"),
                )
            )

    known = {
        "database.sqlite3",
        "databases/strategy_lab.db",
        "strategy/strategy_research.sqlite3",
    }
    unknown = [
        relative
        for relative in files
        if relative not in known
        and not relative.startswith("config/")
        and not relative.startswith("strategies/")
    ]
    if unknown:
        raise ValueError(f"备份清单包含不支持的恢复目标：{unknown}")
    resolved_targets = [entry.target.resolve() for entry in entries]
    if len(resolved_targets) != len(set(resolved_targets)):
        raise RestorePreconditionError("多个备份项目映射到同一恢复目标")
    return entries


def _verify_entry(entry: _RestoreEntry, path: Path, hashes: dict[str, str]) -> bool:
    if entry.directory:
        state = _directory_state(path)
        prefix = f"{entry.relative}/"
        expected = {
            relative[len(prefix):]: digest
            for relative, digest in hashes.items()
            if relative.startswith(prefix)
        }
        if expected:
            return state == expected
        return state == _directory_state(entry.source)
    if not path.is_file() or _sha256(path) != _sha256(entry.source):
        return False
    return not entry.sqlite or database_integrity(path)


def _entry_report(entry: _RestoreEntry) -> dict[str, object]:
    return {
        "relative": entry.relative,
        "target": str(entry.target),
        "staged": str(entry.staged),
        "rollback": str(entry.rollback),
        "existed": entry.existed,
        "replaced": entry.replaced,
        "target_retired": entry.target_retired,
    }


def restore_backup_bundle(
    bundle_path: str | Path,
    database_path: str | Path,
    *,
    config_dir: str | Path = CONFIG_DIR,
    strategy_db_path: str | Path | None = None,
    strategies_dir: str | Path = STRATEGIES_DIR,
    backup_dir: str | Path = BACKUP_DIR,
) -> dict[str, object]:
    """Restore a complete bundle as a rollback-protected offline transaction."""
    return _restore_backup_bundle_offline(
        bundle_path,
        database_path,
        config_dir=config_dir,
        strategy_db_path=strategy_db_path,
        strategies_dir=strategies_dir,
        backup_dir=backup_dir,
        runtime_quiesced=False,
    )


def restore_backup_bundle_offline(
    bundle_path: str | Path,
    database_path: str | Path,
    *,
    config_dir: str | Path = CONFIG_DIR,
    strategy_db_path: str | Path | None = None,
    strategies_dir: str | Path = STRATEGIES_DIR,
    backup_dir: str | Path = BACKUP_DIR,
    runtime_quiesced: bool = False,
    allow_legacy_without_hashes: bool = False,
) -> dict[str, object]:
    """Explicit offline entry point; callers must first stop every writer."""
    return _restore_backup_bundle_offline(
        bundle_path,
        database_path,
        config_dir=config_dir,
        strategy_db_path=strategy_db_path,
        strategies_dir=strategies_dir,
        backup_dir=backup_dir,
        runtime_quiesced=runtime_quiesced,
        allow_legacy_without_hashes=allow_legacy_without_hashes,
    )


def _restore_backup_bundle_offline(
    bundle_path: str | Path,
    database_path: str | Path,
    *,
    config_dir: str | Path,
    strategy_db_path: str | Path | None,
    strategies_dir: str | Path,
    backup_dir: str | Path,
    runtime_quiesced: bool,
    allow_legacy_without_hashes: bool = False,
) -> dict[str, object]:
    bundle = Path(bundle_path)
    _manifest, files, hashes = _validate_backup_bundle(
        bundle, allow_legacy_without_hashes=allow_legacy_without_hashes
    )
    target = Path(database_path)
    assert_restore_not_blocked(target)
    if not runtime_quiesced:
        raise RestorePreconditionError("多文件恢复只能在所有写入服务停止且SQLite连接关闭后离线执行")

    transaction_id = uuid4().hex
    journal = target.with_name(f".{target.name}.restore-{transaction_id}.json")
    entries = _build_restore_entries(
        bundle,
        files,
        target,
        Path(config_dir),
        Path(strategy_db_path) if strategy_db_path is not None else None,
        Path(strategies_dir),
        transaction_id,
    )
    for entry in entries:
        if entry.target.is_symlink():
            raise RestorePreconditionError(f"恢复目标不能是符号链接：{entry.target}")
        if entry.staged.exists() or entry.rollback.exists():
            raise RestorePreconditionError(f"恢复暂存路径已存在：{entry.target}")

    safety = None
    if target.is_file():
        safety = create_backup_bundle(
            target,
            backup_dir,
            config_dir=config_dir,
            strategy_db_path=strategy_db_path,
            strategies_dir=strategies_dir,
            preserve=(bundle,),
        )

    prepared: list[_RestoreEntry] = []
    try:
        for entry in entries:
            entry.target.parent.mkdir(parents=True, exist_ok=True)
            entry.existed = entry.target.exists()
            if entry.sqlite:
                _checkpoint_sqlite_for_restore(entry.target)
            if entry.directory:
                shutil.copytree(entry.source, entry.staged)
                entry.before_state = _directory_state(entry.target) if entry.existed else None
            else:
                shutil.copy2(entry.source, entry.staged)
                if entry.existed:
                    entry.before_sha256 = _sha256(entry.target)
                    shutil.copy2(entry.target, entry.rollback)
                    if entry.sqlite and not database_integrity(entry.rollback):
                        raise sqlite3.DatabaseError(f"回滚副本完整性检查失败：{entry.target}")
            if not _verify_entry(entry, entry.staged, hashes):
                raise ValueError(f"恢复暂存副本校验失败：{entry.relative}")
            prepared.append(entry)
    except Exception:
        for entry in prepared + [item for item in entries if item not in prepared]:
            _cleanup_temporary_path(entry.staged, stage="restore-prepare")
            _cleanup_temporary_path(entry.rollback, stage="restore-prepare")
        raise

    state: dict[str, object] = {
        "status": "PREPARED",
        "transaction_id": transaction_id,
        "bundle": str(bundle.resolve()),
        "database": str(target.resolve()),
        "targets": [_entry_report(entry) for entry in entries],
    }
    try:
        _write_restore_state(journal, state)
    except Exception:
        for entry in entries:
            _cleanup_temporary_path(entry.staged, stage="restore-journal-prepare")
            _cleanup_temporary_path(entry.rollback, stage="restore-journal-prepare")
        raise
    try:
        state["status"] = "COMMITTING"
        _write_restore_state(journal, state)
        for entry in entries:
            if entry.directory and entry.existed:
                _replace_restore_file(
                    entry.target,
                    entry.rollback,
                    stage=f"commit-retire:{entry.relative}",
                )
                entry.target_retired = True
            _replace_restore_file(
                entry.staged,
                entry.target,
                stage=f"commit:{entry.relative}",
            )
            entry.replaced = True
            state["targets"] = [_entry_report(item) for item in entries]
            _write_restore_state(journal, state)
        for entry in entries:
            if not _verify_entry(entry, entry.target, hashes):
                raise ValueError(f"恢复后校验失败：{entry.relative}")
    except Exception as restore_error:
        rollback_errors: list[str] = []
        for entry in reversed(entries):
            try:
                if entry.directory:
                    if entry.replaced and entry.target.exists():
                        _replace_restore_file(
                            entry.target,
                            entry.staged,
                            stage=f"rollback-retire:{entry.relative}",
                        )
                    if entry.target_retired:
                        _replace_restore_file(
                            entry.rollback,
                            entry.target,
                            stage=f"rollback:{entry.relative}",
                        )
                    elif not entry.existed and entry.target.exists():
                        if not _cleanup_temporary_path(entry.target, stage="rollback-new-target"):
                            raise OSError(f"无法移除新目录：{entry.target}")
                elif entry.replaced:
                    if entry.existed:
                        _replace_restore_file(
                            entry.rollback,
                            entry.target,
                            stage=f"rollback:{entry.relative}",
                        )
                    elif not _cleanup_temporary_path(entry.target, stage="rollback-new-target"):
                        raise OSError(f"无法移除新文件：{entry.target}")

                if entry.existed:
                    if entry.directory:
                        if _directory_state(entry.target) != (entry.before_state or {}):
                            raise ValueError(f"目录回滚校验失败：{entry.target}")
                    elif not entry.target.is_file() or _sha256(entry.target) != entry.before_sha256:
                        raise ValueError(f"文件回滚校验失败：{entry.target}")
                    elif entry.sqlite and not database_integrity(entry.target):
                        raise sqlite3.DatabaseError(f"数据库回滚完整性失败：{entry.target}")
                elif entry.target.exists():
                    raise ValueError(f"原本不存在的目标仍然存在：{entry.target}")
            except Exception as rollback_error:
                rollback_errors.append(
                    f"{entry.relative}: {type(rollback_error).__name__}: {rollback_error}"
                )

        if rollback_errors:
            report: dict[str, object] = {
                **state,
                "status": "ROLLBACK_FAILED",
                "restore_error": f"{type(restore_error).__name__}: {restore_error}",
                "rollback_errors": rollback_errors,
                "targets": [_entry_report(entry) for entry in entries],
            }
            try:
                _write_restore_state(journal, report)
            except Exception as journal_error:
                report["journal_error"] = f"{type(journal_error).__name__}: {journal_error}"
            marker = restore_block_marker_path(target)
            try:
                _write_restore_state(marker, report)
                report["block_marker"] = str(marker)
            except Exception as marker_error:
                report["marker_error"] = f"{type(marker_error).__name__}: {marker_error}"
            raise RestoreRollbackError("恢复失败且回滚不完整，运行时访问已阻断", report) from restore_error

        state.update(
            status="ROLLED_BACK",
            restore_error=f"{type(restore_error).__name__}: {restore_error}",
            targets=[_entry_report(entry) for entry in entries],
        )
        _write_restore_state(journal, state)
        for entry in entries:
            _cleanup_temporary_path(entry.staged, stage="restore-rollback-cleanup")
            _cleanup_temporary_path(entry.rollback, stage="restore-rollback-cleanup")
        _cleanup_temporary_path(journal, stage="restore-rollback-cleanup")
        raise RestoreTransactionError("恢复失败，所有目标已回滚到原始状态") from restore_error

    state.update(
        status="COMMITTED",
        targets=[_entry_report(entry) for entry in entries],
    )
    _write_restore_state(journal, state)
    cleanup_ok = True
    for entry in entries:
        cleanup_ok = _cleanup_temporary_path(
            entry.staged, stage="restore-commit-cleanup"
        ) and cleanup_ok
        cleanup_ok = _cleanup_temporary_path(
            entry.rollback, stage="restore-commit-cleanup"
        ) and cleanup_ok
    cleanup_ok = _cleanup_temporary_path(
        journal, stage="restore-commit-cleanup"
    ) and cleanup_ok
    return {
        "database": target,
        "safety_backup": safety,
        "integrity_ok": True,
        "transaction_id": transaction_id,
        "restored_targets": len(entries),
        "cleanup_ok": cleanup_ok,
    }


__all__ = [
    "backup_database",
    "daily_backup",
    "restore_database",
    "database_integrity",
    "create_backup_bundle",
    "daily_backup_bundle",
    "restore_backup_bundle",
    "restore_backup_bundle_offline",
    "restore_block_marker_path",
    "assert_restore_not_blocked",
    "RestorePreconditionError",
    "RestoreTransactionError",
    "RestoreRollbackError",
]
