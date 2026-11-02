from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from app import backup
from app.database import Database


def _sqlite(path: Path, version: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    try:
        connection.execute("CREATE TABLE snapshot (version TEXT NOT NULL)")
        connection.execute("INSERT INTO snapshot(version) VALUES (?)", (version,))
        connection.commit()
    finally:
        connection.close()


def _version(path: Path) -> str:
    connection = sqlite3.connect(path)
    try:
        return str(connection.execute("SELECT version FROM snapshot").fetchone()[0])
    finally:
        connection.close()


class AtomicBackupRestoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="wuyou28-atomic-restore-")
        self.root = Path(self.temporary.name)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _make_source(self, *, directories: bool = True, research: bool = True) -> dict[str, Path]:
        root = self.root / "source"
        data = root / "data"
        main = data / "le28.db"
        lab = data / "strategy_lab.db"
        research_path = data / "strategy_research.sqlite3"
        _sqlite(main, "new")
        _sqlite(lab, "new")
        if research:
            _sqlite(research_path, "new")
        config = root / "config"
        strategies = root / "strategies"
        if directories:
            config.mkdir(parents=True)
            strategies.mkdir(parents=True)
            (config / "settings.json").write_text('{"version":"new"}', encoding="utf-8")
            (strategies / "rule.json").write_text('{"version":"new"}', encoding="utf-8")
        bundle = backup.create_backup_bundle(
            main,
            root / "backups",
            config_dir=config,
            strategy_db_path=research_path if research else None,
            strategies_dir=strategies,
            retain=10,
        )
        return {
            "main": main,
            "lab": lab,
            "research": research_path,
            "config": config,
            "strategies": strategies,
            "bundle": bundle,
        }

    def _make_live(self, *, directories: bool = True, research: bool = True) -> dict[str, Path]:
        root = self.root / "live"
        data = root / "data"
        main = data / "le28.db"
        lab = data / "strategy_lab.db"
        research_path = data / "strategy_research.sqlite3"
        _sqlite(main, "old")
        _sqlite(lab, "old")
        if research:
            _sqlite(research_path, "old")
        config = root / "config"
        strategies = root / "strategies"
        if directories:
            config.mkdir(parents=True)
            strategies.mkdir(parents=True)
            (config / "settings.json").write_text('{"version":"old"}', encoding="utf-8")
            (config / "old-only.json").write_text("old", encoding="utf-8")
            (strategies / "rule.json").write_text('{"version":"old"}', encoding="utf-8")
        return {
            "main": main,
            "lab": lab,
            "research": research_path,
            "config": config,
            "strategies": strategies,
        }

    def _restore(self, source: dict[str, Path], live: dict[str, Path]):
        return backup.restore_backup_bundle_offline(
            source["bundle"],
            live["main"],
            config_dir=live["config"],
            strategy_db_path=live["research"] if source["research"].is_file() else None,
            strategies_dir=live["strategies"],
            backup_dir=self.root / "safety",
            runtime_quiesced=True,
        )

    def _assert_old(self, live: dict[str, Path], *, research: bool = True) -> None:
        self.assertEqual(_version(live["main"]), "old")
        self.assertEqual(_version(live["lab"]), "old")
        if research:
            self.assertEqual(_version(live["research"]), "old")
        if live["config"].is_dir():
            self.assertEqual(
                json.loads((live["config"] / "settings.json").read_text(encoding="utf-8"))["version"],
                "old",
            )

    def test_validation_failure_does_not_touch_any_target(self):
        source = self._make_source()
        live = self._make_live()
        (source["bundle"] / "config" / "settings.json").write_text(
            '{"version":"tampered"}', encoding="utf-8"
        )

        with self.assertRaisesRegex(ValueError, "哈希校验失败"):
            self._restore(source, live)

        self._assert_old(live)
        self.assertFalse((self.root / "safety").exists())

    def test_normal_runtime_entry_refuses_restore_without_touching_targets(self):
        source = self._make_source(directories=False, research=False)
        live = self._make_live(directories=False, research=False)

        with self.assertRaises(backup.RestorePreconditionError):
            backup.restore_backup_bundle(
                source["bundle"],
                live["main"],
                config_dir=live["config"],
                strategies_dir=live["strategies"],
                backup_dir=self.root / "safety",
            )

        self._assert_old(live, research=False)
        self.assertFalse((self.root / "safety").exists())

    def test_legacy_manifest_without_hashes_requires_explicit_opt_in(self):
        source = self._make_source(directories=False, research=False)
        live = self._make_live(directories=False, research=False)
        manifest_path = source["bundle"] / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest.pop("hash_algorithm")
        manifest.pop("sha256")
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        with self.assertRaisesRegex(backup.RestorePreconditionError, "缺少SHA-256"):
            self._restore(source, live)

        self._assert_old(live, research=False)
        self.assertFalse((self.root / "safety").exists())

    def test_second_database_failure_rolls_back_first_database(self):
        source = self._make_source(directories=False, research=False)
        live = self._make_live(directories=False, research=False)
        original_replace = backup._replace_restore_file

        def fail_second(source_path, target_path, *, stage):
            if stage == "commit:databases/strategy_lab.db":
                raise PermissionError("injected second database failure")
            return original_replace(source_path, target_path, stage=stage)

        with patch.object(backup, "_replace_restore_file", side_effect=fail_second):
            with self.assertRaises(backup.RestoreTransactionError):
                self._restore(source, live)

        self._assert_old(live, research=False)
        backup.assert_restore_not_blocked(live["main"])

    def test_config_directory_failure_rolls_back_all_databases(self):
        source = self._make_source()
        live = self._make_live()
        original_replace = backup._replace_restore_file

        def fail_config(source_path, target_path, *, stage):
            if stage == "commit:config":
                raise PermissionError("injected config replacement failure")
            return original_replace(source_path, target_path, stage=stage)

        with patch.object(backup, "_replace_restore_file", side_effect=fail_config):
            with self.assertRaises(backup.RestoreTransactionError):
                self._restore(source, live)

        self._assert_old(live)
        self.assertTrue((live["config"] / "old-only.json").is_file())
        backup.assert_restore_not_blocked(live["main"])

    def test_rollback_failure_writes_marker_and_blocks_database_use(self):
        source = self._make_source(directories=False, research=False)
        live = self._make_live(directories=False, research=False)
        original_replace = backup._replace_restore_file

        def fail_commit_and_rollback(source_path, target_path, *, stage):
            if stage == "commit:databases/strategy_lab.db":
                raise PermissionError("injected commit failure")
            if stage == "rollback:database.sqlite3":
                raise PermissionError("injected rollback failure")
            return original_replace(source_path, target_path, stage=stage)

        with patch.object(
            backup, "_replace_restore_file", side_effect=fail_commit_and_rollback
        ):
            with self.assertRaises(backup.RestoreRollbackError) as captured:
                self._restore(source, live)

        marker = backup.restore_block_marker_path(live["main"])
        self.assertTrue(marker.is_file())
        self.assertEqual(captured.exception.report["status"], "ROLLBACK_FAILED")
        with self.assertRaises(backup.RestorePreconditionError):
            backup.assert_restore_not_blocked(live["main"])
        with self.assertRaises(backup.RestorePreconditionError):
            Database(live["main"])

    def test_cleanup_failure_logs_stage_path_and_reason(self):
        class LockedPath:
            def __init__(self):
                self.calls = 0

            def is_dir(self):
                return False

            def unlink(self, *, missing_ok=False):
                del missing_ok
                self.calls += 1
                raise PermissionError("locked during cleanup")

            def exists(self):
                return True

            def __str__(self):
                return "X:/restore/partial.new"

        locked = LockedPath()
        with patch.object(backup.time, "sleep", return_value=None):
            with self.assertLogs(backup.LOGGER, level="WARNING") as captured:
                result = backup._cleanup_temporary_path(
                    locked, stage="restore-commit-cleanup"
                )

        self.assertFalse(result)
        self.assertEqual(locked.calls, 5)
        message = captured.output[-1]
        self.assertIn("stage=restore-commit-cleanup", message)
        self.assertIn("path=X:/restore/partial.new", message)
        self.assertIn("error=PermissionError", message)
        self.assertIn("locked during cleanup", message)

    def test_success_restores_one_complete_bundle_version(self):
        source = self._make_source()
        live = self._make_live()

        result = self._restore(source, live)

        self.assertEqual(_version(live["main"]), "new")
        self.assertEqual(_version(live["lab"]), "new")
        self.assertEqual(_version(live["research"]), "new")
        self.assertEqual(
            json.loads((live["config"] / "settings.json").read_text(encoding="utf-8"))["version"],
            "new",
        )
        self.assertEqual(
            json.loads((live["strategies"] / "rule.json").read_text(encoding="utf-8"))["version"],
            "new",
        )
        self.assertFalse((live["config"] / "old-only.json").exists())
        self.assertTrue(Path(result["safety_backup"]).is_dir())
        self.assertTrue(result["integrity_ok"])
        self.assertTrue(result["cleanup_ok"])
        self.assertEqual(result["restored_targets"], 5)
        backup.assert_restore_not_blocked(live["main"])


if __name__ == "__main__":
    unittest.main()
