import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
import subprocess
from unittest.mock import patch

from app.prediction_sync import (
    PredictionSyncDocumentError,
    PredictionSyncRemotePathError,
    PredictionSyncService,
    PredictionSyncTransportError,
)


def _document(issue: str, count: int = 100) -> dict:
    return {
        "issue": issue,
        "generated_at": "2026-10-06T00:00:00+08:00",
        "engine_version": "VIP100LocalEngine/1.0.0",
        "algorithm_hash": "a" * 64,
        "source": "VIP100_LOCAL_V2",
        "prediction_count": count,
        "records": [
            {
                "algorithm_id": f"algorithm-{index:03d}",
                "algorithm_name": str(index),
                "formulaText": "formula",
                "local_prediction": index,
                "combination": "大单",
            }
            for index in range(count)
        ],
    }


class _FakeSync(PredictionSyncService):
    def __init__(self, root: Path, server_documents: dict[str, dict]):
        paths = type("Paths", (), {"vip100_production": root})()
        super().__init__(paths, batch_size=2)
        self.server_documents = server_documents

    def _server_issues(self):
        return tuple(sorted(self.server_documents, key=int, reverse=True))

    def _download(self, issue: str) -> bool:
        destination = self.local_predictions_dir
        destination.mkdir(parents=True, exist_ok=True)
        target = destination / f"{issue}.json"
        if target.exists() and self._valid_document(target):
            return False
        if not (
            self.server_documents[issue].get("source") == "VIP100_LOCAL_V2"
            and int(self.server_documents[issue].get("prediction_count") or 0) == 100
            and len(self.server_documents[issue].get("records", [])) == 100
        ):
            raise PredictionSyncDocumentError("invalid server document")
        target.write_text(json.dumps(self.server_documents[issue], ensure_ascii=False), encoding="utf-8")
        return True


class _CountingSync(_FakeSync):
    def __init__(self, root: Path, server_documents: dict[str, dict]):
        super().__init__(root, server_documents)
        self.download_calls: list[str] = []

    def _download(self, issue: str) -> bool:
        self.download_calls.append(issue)
        return super()._download(issue)


class PredictionSyncTests(unittest.TestCase):
    def test_base_service_uses_local_authority_without_explicit_ssh_host(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            predictions = root / "predictions"
            predictions.mkdir()
            (predictions / "3490820.json").write_text(
                json.dumps(_document("3490820")), encoding="utf-8"
            )
            service = PredictionSyncService(
                type("Paths", (), {"vip100_production": root})()
            )

            with patch.dict(os.environ, {}, clear=False), patch.object(
                service, "_server_issues", side_effect=AssertionError("SSH must not run")
            ):
                os.environ.pop("WUYOU28_SYNC_SSH_HOST", None)
                full = service.sync()
                waiting = service.sync_issue("3490821")

            self.assertEqual("SUCCESS", full["status"])
            self.assertEqual("3490820", full["latest_issue"])
            self.assertEqual("WAITING_LOCAL", waiting["status"])
            self.assertEqual("LOCAL_NOT_READY", waiting["error_type"])
            self.assertTrue(waiting["retryable"])

    def test_local_authority_full_sync_validates_only_latest_batch(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            predictions = root / "predictions"
            predictions.mkdir()
            for issue in range(3490800, 3490821):
                (predictions / f"{issue}.json").write_text(
                    json.dumps(_document(str(issue))), encoding="utf-8"
                )
            service = PredictionSyncService(
                type("Paths", (), {"vip100_production": root})()
            )
            original = service._valid_document

            with patch.dict(os.environ, {}, clear=False), patch.object(
                service, "_valid_document", wraps=original
            ) as validate:
                os.environ.pop("WUYOU28_SYNC_SSH_HOST", None)
                result = service.sync()

            self.assertEqual("SUCCESS", result["status"])
            self.assertEqual("3490820", result["latest_issue"])
            self.assertEqual(("3490820",), result["local_issues"])
            self.assertEqual(1, validate.call_count)

    def test_ssh_runner_is_configured_without_a_console_window(self):
        class Result:
            returncode = 0
            stdout = "3490820\n"
            stderr = ""

        captured = {}

        def runner(_command, **kwargs):
            captured.update(kwargs)
            return Result()

        paths = type("Paths", (), {"vip100_production": Path(".")})()
        service = PredictionSyncService(paths, runner=runner)
        with patch("app.prediction_sync.shutil.which", return_value="ssh.exe"):
            service._run_ssh("Get-Date")
        self.assertIs(captured["stdin"], subprocess.DEVNULL)
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            self.assertEqual(subprocess.CREATE_NO_WINDOW, captured["creationflags"])
            self.assertTrue(captured["startupinfo"].dwFlags & subprocess.STARTF_USESHOWWINDOW)

    def test_one_sync_fills_internal_gap_and_is_idempotent(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            documents = {str(issue): _document(str(issue)) for issue in range(3490814, 3490824)}
            local = root / "predictions"
            local.mkdir()
            for issue in (3490814, 3490820):
                (local / f"{issue}.json").write_text(
                    json.dumps(documents[str(issue)]), encoding="utf-8"
                )
            service = _FakeSync(root, documents)
            first = service.sync()
            self.assertEqual("SUCCESS", first["status"])
            self.assertEqual(8, first["synced_count"])
            self.assertEqual((), first["missing_after"])
            self.assertEqual((), first["incomplete_after"])
            second = service.sync()
            self.assertEqual("SUCCESS", second["status"])
            self.assertEqual(0, second["synced_count"])
            self.assertEqual((), second["missing_before"])

    def test_incomplete_batch_is_replaced_only_from_server(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            documents = {"3490820": _document("3490820")}
            local = root / "predictions"
            local.mkdir()
            (local / "3490820.json").write_text(
                json.dumps(_document("3490820", count=80)), encoding="utf-8"
            )
            result = _FakeSync(root, documents).sync()
            self.assertEqual("3490820", result["incomplete_before"][0])
            self.assertEqual(("3490820",), result["synced"])
            self.assertTrue(PredictionSyncService._valid_document(local / "3490820.json"))

    def test_invalid_server_document_is_not_written(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            service = _FakeSync(root, {"3490820": _document("3490820", count=99)})
            result = service.sync()
            self.assertEqual("ERROR", result["status"])
            self.assertEqual((), result["missing_after"])
            self.assertFalse((root / "predictions" / "3490820.json").exists())

    def test_targeted_sync_waits_without_scp_when_issue_is_not_published(self):
        with TemporaryDirectory() as temp:
            service = _CountingSync(Path(temp), {})

            result = service.sync_issue("3490820")

            self.assertEqual("WAITING_REMOTE", result["status"])
            self.assertEqual("REMOTE_NOT_READY", result["error_type"])
            self.assertEqual("REMOTE_DISCOVERY", result["phase"])
            self.assertTrue(result["retryable"])
            self.assertEqual([], service.download_calls)

    def test_targeted_sync_downloads_once_then_is_idempotent(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            service = _CountingSync(root, {"3490820": _document("3490820")})

            first = service.sync_issue("3490820")
            second = service.sync_issue("3490820")

            self.assertEqual("SUCCESS", first["status"])
            self.assertEqual(("3490820",), first["synced"])
            self.assertEqual("SUCCESS", second["status"])
            self.assertEqual(("3490820",), second["skipped"])
            self.assertEqual(["3490820"], service.download_calls)

    def test_same_issue_concurrent_request_is_single_flight(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            entered = Event()
            release = Event()

            class BlockingSync(_CountingSync):
                def _download(self, issue: str) -> bool:
                    self.download_calls.append(issue)
                    entered.set()
                    release.wait(2.0)
                    return _FakeSync._download(self, issue)

            service = BlockingSync(root, {"3490820": _document("3490820")})
            completed = []
            worker = Thread(target=lambda: completed.append(service.sync_issue("3490820")))
            worker.start()
            self.assertTrue(entered.wait(1.0))
            overlapping = service.sync_issue("3490820")
            release.set()
            worker.join(2.0)

            self.assertEqual("SYNCING", overlapping["status"])
            self.assertEqual("SINGLE_FLIGHT", overlapping["phase"])
            self.assertEqual(["3490820"], service.download_calls)
            self.assertEqual("SUCCESS", completed[0]["status"])

    def test_sync_failure_categories_remain_distinct(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)

            class FaultSync(_FakeSync):
                def __init__(self, failure):
                    super().__init__(root, {})
                    self.failure = failure

                def _server_issues(self):
                    raise self.failure

            path_error = FaultSync(
                PredictionSyncRemotePathError("remote prediction root missing")
            ).sync_issue("3490820")
            network_error = FaultSync(
                PredictionSyncTransportError("ssh connection refused")
            ).sync_issue("3490820")
            full_path_error = FaultSync(
                PredictionSyncRemotePathError("remote prediction root missing")
            ).sync()
            invalid = _FakeSync(
                root, {"3490820": _document("3490820", count=99)}
            ).sync_issue("3490820")

            self.assertEqual(("ERROR", "REMOTE_PATH", False), (
                path_error["status"], path_error["error_type"], path_error["retryable"]
            ))
            self.assertEqual(("ERROR", "TRANSPORT_FAILURE", True), (
                network_error["status"], network_error["error_type"], network_error["retryable"]
            ))
            self.assertEqual(("ERROR", "INVALID_DOCUMENT", False), (
                invalid["status"], invalid["error_type"], invalid["retryable"]
            ))
            self.assertEqual(("ERROR", "REMOTE_PATH", "REMOTE_DISCOVERY"), (
                full_path_error["status"],
                full_path_error["error_type"],
                full_path_error["phase"],
            ))

    def test_failed_retry_preserves_existing_prediction_files(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            local = root / "predictions"
            local.mkdir()
            old_path = local / "3490819.json"
            target_path = local / "3490820.json"
            old_bytes = json.dumps(_document("3490819"), sort_keys=True).encode("utf-8")
            incomplete_bytes = json.dumps(_document("3490820", count=10)).encode("utf-8")
            old_path.write_bytes(old_bytes)
            target_path.write_bytes(incomplete_bytes)
            service = _FakeSync(root, {"3490820": _document("3490820", count=99)})

            result = service.sync_issue("3490820")

            self.assertEqual("ERROR", result["status"])
            self.assertEqual(old_bytes, old_path.read_bytes())
            self.assertEqual(incomplete_bytes, target_path.read_bytes())

    def test_document_issue_must_match_requested_filename(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "3490820.json"
            path.write_text(json.dumps(_document("3490819")), encoding="utf-8")

            self.assertTrue(PredictionSyncService._valid_document(path))
            self.assertFalse(PredictionSyncService._valid_document(path, "3490820"))

    def test_invalid_download_uses_staging_and_preserves_existing_target(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            local = root / "predictions"
            local.mkdir()
            target = local / "3490820.json"
            original = json.dumps(_document("3490820", count=10)).encode("utf-8")
            target.write_bytes(original)

            class Result:
                returncode = 0
                stdout = ""
                stderr = ""

            def runner(command, **_kwargs):
                Path(command[-1]).write_text(
                    json.dumps(_document("3490819")), encoding="utf-8"
                )
                return Result()

            paths = type("Paths", (), {"vip100_production": root})()
            service = PredictionSyncService(paths, runner=runner)
            with patch("app.prediction_sync.shutil.which", return_value="scp.exe"):
                with self.assertRaises(PredictionSyncDocumentError):
                    service._download("3490820")

            self.assertEqual(original, target.read_bytes())
            self.assertEqual([], list(local.glob("*.syncing.*")))


if __name__ == "__main__":
    unittest.main()
