from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from types import SimpleNamespace
import zipfile

import pytest

import maintenance.wuyou28_3870_maintenance as maintenance_module

from maintenance.wuyou28_3870_maintenance import (
    LauncherRunner,
    MaintenanceBlocked,
    MaintenanceError,
    MaintenanceTool,
    ProcessRecord,
    RollbackFailed,
    Settings,
    atomic_replace_from,
    sha256_file,
)


BUILD = "3870DD908C6FD4D5179D5F11"
OLD_BUILD = "D4E29AABBCC36B8ACF1D2FFA"
FROZEN_HASH = "ceac161e70735b8319be5f1b5748db520a3c86a86842f54b1550bf82f921b067"


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def file_entry(root: Path, relative: str, *, key: str = "relative_path") -> dict[str, object]:
    path = root / Path(relative)
    return {key: relative.replace("\\", "/"), "size": path.stat().st_size, "sha256": sha256_file(path)}


def write_zip(path: Path, root: Path, relatives: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for relative in relatives:
            archive.write(root / Path(relative), relative.replace("\\", "/"))


class FakeProcesses:
    def __init__(self, records: list[ProcessRecord] | None = None):
        self.records = records or []

    def list(self) -> list[ProcessRecord]:
        return list(self.records)


class FakeInstaller:
    def __init__(self, *, fail: bool = False):
        self.fail = fail
        self.calls = 0

    def run(self, settings: Settings, diagnostic_path: Path):
        self.calls += 1
        if self.fail:
            return SimpleNamespace(returncode=19, stdout="", stderr="injected installer failure")
        target = settings.install_root / "runtime" / settings.build_id
        target.mkdir(parents=True, exist_ok=False)
        with zipfile.ZipFile(settings.runtime_payload_zip) as archive:
            archive.extractall(target)
        write_json(
            settings.install_root / "current.json",
            {
                "app_version": settings.app_version,
                "current_build_id": settings.build_id,
                "previous_build_id": settings.current_build_id,
                "last_known_good_build_id": settings.build_id,
                "runtime_path": f"runtime/{settings.build_id}",
            },
        )
        return SimpleNamespace(returncode=0, stdout="PASS", stderr="")


class FakeLauncher:
    def __init__(self):
        self.calls = 0

    def start(self, launcher: Path, install_root: Path) -> int:
        self.calls += 1
        return 4242


class FakeAdministrator:
    def __init__(self, result: bool = True, error: Exception | None = None):
        self.result = result
        self.error = error

    def is_administrator(self) -> bool:
        if self.error is not None:
            raise self.error
        return self.result


@pytest.fixture
def maintenance_fixture(tmp_path: Path):
    project = tmp_path / "project"
    install = tmp_path / "install"
    external = tmp_path / "external"
    candidate = tmp_path / "candidate"
    bundle_root = candidate / "bundle_root"
    candidate_external = bundle_root / "vip100"
    candidate_runtime = bundle_root / "runtime" / BUILD
    for path in (project, install, external, candidate_external, candidate_runtime):
        path.mkdir(parents=True, exist_ok=True)

    old_engine = b"old production engine\n"
    new_engine = b"new locked production engine\n"
    companion = b"companion\n"
    (external / "vip100_production_v2.py").write_bytes(old_engine)
    (external / "forward_gap_prevention_v1.py").write_bytes(companion)
    (candidate_external / "vip100_production_v2.py").write_bytes(new_engine)
    (candidate_external / "forward_gap_prevention_v1.py").write_bytes(companion)

    old_entries = [
        {**file_entry(external, "vip100_production_v2.py", key="path"), "purpose": "entry", "delivery_class": "required_source"},
        {**file_entry(external, "forward_gap_prevention_v1.py", key="path"), "purpose": "queue", "delivery_class": "required_source"},
    ]
    new_entries = [
        {**file_entry(candidate_external, "vip100_production_v2.py", key="path"), "purpose": "entry", "delivery_class": "required_source"},
        {**file_entry(candidate_external, "forward_gap_prevention_v1.py", key="path"), "purpose": "queue", "delivery_class": "required_source"},
    ]
    old_manifest = project / "old_external_manifest.json"
    new_manifest = project / "new_external_manifest.json"
    write_json(old_manifest, {"schema": 1, "entries": old_entries, "excluded_patterns": []})
    write_json(
        new_manifest,
        {
            "schema": 1,
            "entries": new_entries,
            "excluded_patterns": [],
            "change_control": {
                "path": "vip100_production_v2.py",
                "previous_sha256": hashlib.sha256(old_engine).hexdigest().upper(),
                "candidate_sha256": hashlib.sha256(new_engine).hexdigest().upper(),
            },
        },
    )

    exe = candidate_runtime / "无忧28.exe"
    exe.write_bytes(b"candidate exe")
    runtime_manifest_file = candidate_runtime / "runtime_manifest.json"
    write_json(
        runtime_manifest_file,
        {
            "build_id": BUILD,
            "app_version": "1.0.0",
            "critical_files": [file_entry(candidate_runtime, "无忧28.exe")],
        },
    )
    runtime_relatives = ["无忧28.exe", "runtime_manifest.json"]
    runtime_zip = candidate / "runtime_payload.zip"
    write_zip(runtime_zip, candidate_runtime, runtime_relatives)
    runtime_payload_manifest = bundle_root / "runtime_payload_manifest.json"
    write_json(
        runtime_payload_manifest,
        {
            "schema": 1,
            "app_version": "1.0.0",
            "build_id": BUILD,
            "zip_sha256": sha256_file(runtime_zip),
            "zip_size": runtime_zip.stat().st_size,
            "file_count": len(runtime_relatives),
            "files": [file_entry(candidate_runtime, relative) for relative in runtime_relatives],
        },
    )

    candidate_manifest_copy = bundle_root / "external_engine_manifest.json"
    candidate_manifest_copy.write_bytes(new_manifest.read_bytes())
    bundle_relatives = [
        f"runtime/{BUILD}/无忧28.exe",
        f"runtime/{BUILD}/runtime_manifest.json",
        "vip100/vip100_production_v2.py",
        "vip100/forward_gap_prevention_v1.py",
        "runtime_payload_manifest.json",
        "external_engine_manifest.json",
    ]
    outer_zip = candidate / "candidate.zip"
    write_zip(outer_zip, bundle_root, bundle_relatives)
    outer_manifest = candidate / "candidate_manifest.json"
    write_json(
        outer_manifest,
        {
            "schema": 1,
            "build_id": BUILD,
            "file_count": len(bundle_relatives),
            "zip_sha256": sha256_file(outer_zip),
            "files": [file_entry(bundle_root, relative) for relative in bundle_relatives],
        },
    )

    install.mkdir(parents=True, exist_ok=True)
    write_json(
        install / "current.json",
        {
            "app_version": "1.0.0",
            "current_build_id": OLD_BUILD,
            "previous_build_id": "97E56E1F750DEC5B138FEC94",
            "last_known_good_build_id": OLD_BUILD,
            "runtime_path": f"runtime/{OLD_BUILD}",
        },
    )
    (install / "Wuyou28Launcher.exe").write_bytes(b"launcher")
    (install / "current.json.bak").write_bytes(b"previous pointer backup\n")
    old_runtime = install / "runtime" / OLD_BUILD
    old_runtime.mkdir(parents=True)
    (old_runtime / "无忧28.exe").write_bytes(b"old exe")
    payload_root = install / ".runtime_payload"
    payload_root.mkdir()
    (payload_root / "runtime_payload.zip").write_bytes(b"old payload")
    write_json(payload_root / "runtime_payload_manifest.json", {"build_id": OLD_BUILD})

    data = external / "data" / "vip100_production_v2"
    data.mkdir(parents=True)
    queue_path = data / "issue_queue.sqlite3"
    connection = sqlite3.connect(queue_path)
    connection.execute("CREATE TABLE issue_queue(target_issue TEXT PRIMARY KEY, state TEXT NOT NULL)")
    connection.executemany(
        "INSERT INTO issue_queue(target_issue,state) VALUES(?,?)",
        [("100", "INGESTED"), ("101", "WAITING_INPUT")],
    )
    connection.commit()
    connection.close()
    write_json(
        data / "state.json",
        {
            "status": "RUNNING",
            "pid": 0,
            "updated_at": "2026-10-22T00:00:00+08:00",
            "last_action": "WAITING_FOR_NEW_ISSUE",
            "latest_local_issue": "100",
            "algorithm_count": 100,
            "algorithm_hash": FROZEN_HASH,
            "hash_status": "HASH_OK",
            "vip100_v2_status": "FROZEN_VERIFIED",
            "forward_gap_prevention": {"queue_path": str(queue_path)},
        },
    )

    installer = project / "install_launcher_runtime.ps1"
    installer.write_text("# fixture installer\n", encoding="ascii")
    verifier = Path(__file__).resolve().parents[1] / "packaging" / "verify_external_engine_manifest.py"
    settings = Settings(
        project_root=project,
        config_path=project / "config.json",
        build_id=BUILD,
        current_build_id=OLD_BUILD,
        app_version="1.0.0",
        install_root=install,
        external_root=external,
        candidate_bundle_zip=outer_zip,
        candidate_bundle_sha256=sha256_file(outer_zip),
        candidate_bundle_manifest=outer_manifest,
        candidate_bundle_manifest_sha256=sha256_file(outer_manifest),
        candidate_runtime_manifest_member="runtime_payload_manifest.json",
        candidate_external_manifest_member="external_engine_manifest.json",
        runtime_payload_zip=runtime_zip,
        runtime_payload_manifest=runtime_payload_manifest,
        current_external_manifest=old_manifest,
        candidate_external_manifest=new_manifest,
        candidate_external_tree=candidate_external,
        installer_script=installer,
        installer_sha256=sha256_file(installer),
        executor_sha256=sha256_file(Path(maintenance_module.__file__).resolve()),
        verifier_script=verifier,
        verifier_sha256=sha256_file(verifier),
        backup_root=tmp_path / "backups",
        frozen_algorithm_hash=FROZEN_HASH,
    )
    processes = FakeProcesses()
    installer_runner = FakeInstaller()
    administrator = FakeAdministrator()
    tool = MaintenanceTool(
        settings,
        process_inspector=processes,
        installer_runner=installer_runner,
        administrator_checker=administrator,
    )
    return SimpleNamespace(
        tool=tool,
        settings=settings,
        processes=processes,
        installer=installer_runner,
        administrator=administrator,
        queue=queue_path,
        install=install,
        external=external,
        candidate=candidate,
        old_engine_hash=hashlib.sha256(old_engine).hexdigest().upper(),
        new_engine_hash=hashlib.sha256(new_engine).hexdigest().upper(),
    )


def take_backup(fixture) -> Path:
    result = fixture.tool.backup(f"{BUILD}:BACKUP")
    return Path(result["backup_dir"])


def test_preflight_is_read_only_and_reports_quiescent_candidate(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    before = {
        "current": sha256_file(fixture.install / "current.json"),
        "engine": sha256_file(fixture.external / "vip100_production_v2.py"),
        "queue": sha256_file(fixture.queue),
    }
    result = fixture.tool.preflight()
    after = {
        "current": sha256_file(fixture.install / "current.json"),
        "engine": sha256_file(fixture.external / "vip100_production_v2.py"),
        "queue": sha256_file(fixture.queue),
    }
    assert result["status"] == "PASS"
    assert result["checks"]["candidate"]["evidence"]["runtime_payload_file_count"] == 2
    assert before == after
    assert not fixture.settings.backup_root.exists()


def test_explicit_confirmation_is_required_for_every_write_mode(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    with pytest.raises(MaintenanceBlocked, match="confirmation"):
        fixture.tool.backup(None)
    with pytest.raises(MaintenanceBlocked, match="confirmation"):
        fixture.tool.maintain(Path("missing"), None)
    with pytest.raises(MaintenanceBlocked, match="confirmation"):
        fixture.tool.rollback(Path("missing"), None)
    with pytest.raises(MaintenanceBlocked, match="confirmation"):
        fixture.tool.start(Path("missing"), None)


def test_backup_is_unique_complete_and_hash_verified(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    first = take_backup(fixture)
    second = take_backup(fixture)
    assert first != second
    assert first.is_dir() and second.is_dir()
    assert re.fullmatch(r"w28-\d{8}_\d{6}-[0-9a-f]{8}", first.name)
    assert BUILD not in first.name
    manifest = json.loads((first / "backup_manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "COMPLETE"
    assert len([row for row in manifest["files"] if row["role"] == "external_engine_file"]) == 2
    pointer_backup = [row for row in manifest["files"] if row["role"] == "current_pointer_backup"]
    assert len(pointer_backup) == 1
    assert pointer_backup[0]["backup_relative_path"] == "install/current.json.bak"
    assert pointer_backup[0]["size"] == (fixture.install / "current.json.bak").stat().st_size
    assert pointer_backup[0]["sha256"] == sha256_file(fixture.install / "current.json.bak")
    expected = (first / "backup_manifest.sha256").read_text(encoding="ascii").split()[0]
    assert sha256_file(first / "backup_manifest.json") == expected


def test_backup_blocks_when_current_pointer_backup_is_missing(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    (fixture.install / "current.json.bak").unlink()
    with pytest.raises(MaintenanceError, match="current.json.bak"):
        take_backup(fixture)
    incomplete = list(fixture.settings.backup_root.glob("*.incomplete"))
    assert len(incomplete) == 1
    assert (incomplete[0] / "backup_failure.json").is_file()


def test_tampered_backed_up_current_pointer_backup_blocks_maintenance(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = take_backup(fixture)
    (backup / "install/current.json.bak").write_bytes(b"tampered backup member\n")
    before = sha256_file(fixture.install / "current.json")
    with pytest.raises(MaintenanceBlocked, match="backup file verification failed"):
        fixture.tool.maintain(backup, f"{BUILD}:APPLY")
    assert sha256_file(fixture.install / "current.json") == before
    assert fixture.installer.calls == 0


def test_rollback_restores_original_current_pointer_backup_bytes(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    original = (fixture.install / "current.json.bak").read_bytes()
    original_hash = sha256_file(fixture.install / "current.json.bak")
    backup = _deploy_fixture_candidate(fixture)
    fixture.processes.records = []
    (fixture.install / "current.json.bak").write_bytes(b"installer overwrote historical pointer backup\n")
    result = fixture.tool.rollback(backup, f"{BUILD}:ROLLBACK")
    assert result["status"] == "PASS"
    assert (fixture.install / "current.json.bak").read_bytes() == original
    assert sha256_file(fixture.install / "current.json.bak") == original_hash


@pytest.mark.parametrize("checker", [FakeAdministrator(False), FakeAdministrator(error=OSError("token unreadable"))])
def test_admin_gate_blocks_before_any_formal_write(maintenance_fixture, checker: FakeAdministrator) -> None:
    fixture = maintenance_fixture
    backup = take_backup(fixture)
    protected = {
        "current": fixture.install / "current.json",
        "current_backup": fixture.install / "current.json.bak",
        "launcher": fixture.install / "Wuyou28Launcher.exe",
        "payload": fixture.install / ".runtime_payload/runtime_payload.zip",
        "engine": fixture.external / "vip100_production_v2.py",
    }
    before = {name: sha256_file(path) for name, path in protected.items()}
    tool = MaintenanceTool(
        fixture.settings,
        process_inspector=fixture.processes,
        installer_runner=fixture.installer,
        administrator_checker=checker,
    )
    with pytest.raises(MaintenanceBlocked, match="administrator"):
        tool.maintain(backup, f"{BUILD}:APPLY")
    assert {name: sha256_file(path) for name, path in protected.items()} == before
    assert not (backup / "maintenance_journal.jsonl").exists()
    assert fixture.installer.calls == 0


def test_admin_gate_allows_isolated_maintenance_with_verified_token(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = take_backup(fixture)
    result = fixture.tool.maintain(backup, f"{BUILD}:APPLY")
    assert result["status"] == "PASS"


@pytest.mark.parametrize("damage", ["locked", "corrupt"])
def test_maintain_blocks_on_unresolved_or_unreadable_rollback_lock(maintenance_fixture, damage: str) -> None:
    fixture = maintenance_fixture
    backup = take_backup(fixture)
    lock_root = fixture.settings.backup_root / "_rollback_locks"
    lock_root.mkdir(parents=True, exist_ok=True)
    lock = lock_root / "existing.json"
    if damage == "locked":
        write_json(lock, {"schema": 1, "status": "LOCKED", "backup_dir": str(backup.resolve())})
    else:
        lock.write_text("not-json", encoding="utf-8")
    before = sha256_file(fixture.install / "current.json")
    with pytest.raises(MaintenanceBlocked, match="rollback.*lock|cannot be read reliably"):
        fixture.tool.maintain(backup, f"{BUILD}:APPLY")
    assert sha256_file(fixture.install / "current.json") == before
    assert fixture.installer.calls == 0


def test_operation_guard_prevents_concurrent_maintenance(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = take_backup(fixture)
    guard = fixture.settings.backup_root / "_maintenance_operation.lock"
    guard.write_text("occupied\n", encoding="ascii")
    before = sha256_file(fixture.install / "current.json")
    with pytest.raises(MaintenanceBlocked, match="operation or stale guard"):
        fixture.tool.maintain(backup, f"{BUILD}:APPLY")
    assert sha256_file(fixture.install / "current.json") == before
    assert guard.read_text(encoding="ascii") == "occupied\n"


def test_lock_appearing_during_candidate_recheck_blocks_before_formal_write(maintenance_fixture, monkeypatch) -> None:
    fixture = maintenance_fixture
    backup = take_backup(fixture)
    original_verify = fixture.tool.verify_candidate
    calls = 0

    def verify_and_lock():
        nonlocal calls
        calls += 1
        result = original_verify()
        if calls == 2:
            lock_root = fixture.settings.backup_root / "_rollback_locks"
            lock_root.mkdir(parents=True, exist_ok=True)
            write_json(lock_root / "raced.json", {"schema": 1, "status": "LOCKED", "backup_dir": str(backup.resolve())})
        return result

    monkeypatch.setattr(fixture.tool, "verify_candidate", verify_and_lock)
    before = sha256_file(fixture.install / ".runtime_payload/runtime_payload.zip")
    with pytest.raises(MaintenanceBlocked, match="rollback failure lock"):
        fixture.tool.maintain(backup, f"{BUILD}:APPLY")
    assert sha256_file(fixture.install / ".runtime_payload/runtime_payload.zip") == before
    assert fixture.installer.calls == 0


def test_rollback_failure_stops_later_writes_and_reports_blocked_manifest(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = _deploy_fixture_candidate(fixture)
    fixture.processes.records = []
    restored = []
    fixture.install.joinpath("current.json.bak").write_bytes(b"force a required restore\n")
    candidate_pointer_hash = sha256_file(fixture.install / "current.json")

    def fail_pointer_backup(source: Path, target: Path) -> None:
        if target == fixture.install / "current.json.bak" and backup in source.parents:
            raise OSError("injected current.json.bak restore failure")
        restored.append(target)
        atomic_replace_from(source, target)

    tool = MaintenanceTool(
        fixture.settings,
        process_inspector=fixture.processes,
        installer_runner=fixture.installer,
        administrator_checker=fixture.administrator,
        replace_file=fail_pointer_backup,
    )
    with pytest.raises(RollbackFailed, match="current.json.bak restore failure"):
        tool.rollback(backup, f"{BUILD}:ROLLBACK")
    assert fixture.external / "vip100_production_v2.py" in restored
    assert (fixture.install / "current.json.bak").read_bytes() == b"force a required restore\n"
    assert sha256_file(fixture.install / "current.json") == candidate_pointer_hash
    lock = json.loads(tool._rollback_lock_path(backup).read_text(encoding="utf-8"))
    assert lock["status"] == "LOCKED"
    assert any("current_pointer_backup" in failure for failure in lock["failures"])
    journal = (backup / "maintenance_journal.jsonl").read_text(encoding="utf-8")
    assert "ROLLBACK_PASS" not in journal


@pytest.mark.parametrize(
    "damage",
    ["outer_zip", "outer_manifest", "runtime_manifest", "external_manifest", "external_file", "build_id"],
)
def test_candidate_binding_damage_blocks_before_formal_write(maintenance_fixture, damage: str) -> None:
    fixture = maintenance_fixture
    backup = take_backup(fixture)
    if damage == "outer_zip":
        fixture.settings.candidate_bundle_zip.write_bytes(b"tampered candidate bundle\n")
    elif damage == "outer_manifest":
        fixture.settings.candidate_bundle_manifest.write_bytes(
            fixture.settings.candidate_bundle_manifest.read_bytes() + b"\n"
        )
    elif damage == "runtime_manifest":
        fixture.settings.runtime_payload_manifest.write_text("{}\n", encoding="utf-8")
    elif damage == "external_manifest":
        fixture.settings.candidate_external_manifest.write_bytes(
            fixture.settings.candidate_external_manifest.read_bytes() + b"\n"
        )
    elif damage == "external_file":
        (fixture.settings.candidate_external_tree / "forward_gap_prevention_v1.py").write_bytes(b"tampered\n")
    else:
        manifest = json.loads(fixture.settings.runtime_payload_manifest.read_text(encoding="utf-8"))
        manifest["build_id"] = OLD_BUILD
        write_json(fixture.settings.runtime_payload_manifest, manifest)
    before = sha256_file(fixture.install / ".runtime_payload/runtime_payload.zip")
    with pytest.raises(MaintenanceError):
        fixture.tool.maintain(backup, f"{BUILD}:APPLY")
    assert sha256_file(fixture.install / ".runtime_payload/runtime_payload.zip") == before
    assert fixture.installer.calls == 0


def test_candidate_source_change_after_recheck_blocks_before_formal_write(maintenance_fixture, monkeypatch) -> None:
    fixture = maintenance_fixture
    backup = take_backup(fixture)
    original_verify = fixture.tool.verify_candidate
    calls = 0

    def verify_then_swap():
        nonlocal calls
        calls += 1
        result = original_verify()
        if calls == 2:
            fixture.settings.runtime_payload_zip.write_bytes(b"raced candidate\n")
        return result

    monkeypatch.setattr(fixture.tool, "verify_candidate", verify_then_swap)
    before = sha256_file(fixture.install / ".runtime_payload/runtime_payload.zip")
    with pytest.raises(MaintenanceBlocked, match="source changed"):
        fixture.tool.maintain(backup, f"{BUILD}:APPLY")
    assert sha256_file(fixture.install / ".runtime_payload/runtime_payload.zip") == before
    assert fixture.installer.calls == 0


def test_backup_failure_keeps_incomplete_evidence_and_changes_no_formal_file(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    original_current = sha256_file(fixture.install / "current.json")
    original_engine = sha256_file(fixture.external / "vip100_production_v2.py")
    calls = 0

    def failing_copy(source: Path, target: Path) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("injected backup failure")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())

    tool = MaintenanceTool(
        fixture.settings,
        process_inspector=fixture.processes,
        installer_runner=fixture.installer,
        administrator_checker=fixture.administrator,
        copy_file=failing_copy,
    )
    with pytest.raises(OSError, match="injected backup failure"):
        tool.backup(f"{BUILD}:BACKUP")
    incomplete = list(fixture.settings.backup_root.glob("*.incomplete"))
    assert len(incomplete) == 1
    assert (incomplete[0] / "backup_failure.json").is_file()
    assert sha256_file(fixture.install / "current.json") == original_current
    assert sha256_file(fixture.external / "vip100_production_v2.py") == original_engine


def test_processing_task_blocks_backup_before_directory_creation(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    connection = sqlite3.connect(fixture.queue)
    connection.execute("UPDATE issue_queue SET state='PROCESSING' WHERE target_issue='101'")
    connection.commit()
    connection.close()
    with pytest.raises(MaintenanceBlocked, match="PROCESSING"):
        fixture.tool.backup(f"{BUILD}:BACKUP")
    assert not fixture.settings.backup_root.exists()


@pytest.mark.parametrize(
    "record",
    [
        ProcessRecord(10, 1, "无忧28.exe", "C:\\runtime\\无忧28.exe", "无忧28.exe"),
        ProcessRecord(11, 10, "python.exe", "python.exe", "python vip100_production_v2.py run-loop"),
        ProcessRecord(12, 10, "python.exe", "python.exe", "python vip100_production_v2.py run-once"),
        ProcessRecord(13, 10, "python.exe", "python.exe", "python -m vip100_local_engine.cli run-loop"),
    ],
)
def test_any_production_process_blocks_mutation(maintenance_fixture, record: ProcessRecord) -> None:
    fixture = maintenance_fixture
    fixture.processes.records = [record]
    with pytest.raises(MaintenanceBlocked, match="processes"):
        fixture.tool.backup(f"{BUILD}:BACKUP")


def test_hash_mismatch_stops_maintenance_before_any_formal_write(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = take_backup(fixture)
    original_current = sha256_file(fixture.install / "current.json")
    original_engine = sha256_file(fixture.external / "vip100_production_v2.py")
    fixture.settings.runtime_payload_zip.write_bytes(b"tampered candidate")
    with pytest.raises(MaintenanceError, match="SHA256 mismatch"):
        fixture.tool.maintain(backup, f"{BUILD}:APPLY")
    assert fixture.installer.calls == 0
    assert sha256_file(fixture.install / "current.json") == original_current
    assert sha256_file(fixture.external / "vip100_production_v2.py") == original_engine


def test_installer_failure_restores_payload_and_pointer(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = take_backup(fixture)
    old_payload = sha256_file(fixture.install / ".runtime_payload" / "runtime_payload.zip")
    old_pointer = sha256_file(fixture.install / "current.json")
    failing = FakeInstaller(fail=True)
    tool = MaintenanceTool(
        fixture.settings,
        process_inspector=fixture.processes,
        installer_runner=failing,
        administrator_checker=fixture.administrator,
    )
    with pytest.raises(MaintenanceError, match="installer failed"):
        tool.maintain(backup, f"{BUILD}:APPLY")
    assert sha256_file(fixture.install / ".runtime_payload" / "runtime_payload.zip") == old_payload
    assert sha256_file(fixture.install / "current.json") == old_pointer
    assert sha256_file(fixture.external / "vip100_production_v2.py") == fixture.old_engine_hash
    journal = (backup / "maintenance_journal.jsonl").read_text(encoding="utf-8")
    assert "ROLLBACK_PASS" in journal


def test_engine_replacement_failure_rolls_back_installed_pointer(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = take_backup(fixture)
    old_pointer = sha256_file(fixture.install / "current.json")
    failed = False

    def fail_candidate_engine_once(source: Path, target: Path) -> None:
        nonlocal failed
        if target.name == "vip100_production_v2.py" and fixture.settings.candidate_external_tree in source.parents and not failed:
            failed = True
            raise OSError("injected engine replacement failure")
        atomic_replace_from(source, target)

    tool = MaintenanceTool(
        fixture.settings,
        process_inspector=fixture.processes,
        installer_runner=fixture.installer,
        administrator_checker=fixture.administrator,
        replace_file=fail_candidate_engine_once,
    )
    with pytest.raises(OSError, match="engine replacement failure"):
        tool.maintain(backup, f"{BUILD}:APPLY")
    assert sha256_file(fixture.install / "current.json") == old_pointer
    assert sha256_file(fixture.external / "vip100_production_v2.py") == fixture.old_engine_hash
    assert (fixture.install / "runtime" / BUILD).is_dir()


def test_rollback_failure_is_blocking_and_preserves_journal(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = take_backup(fixture)

    def fail_engine_and_pointer_restore(source: Path, target: Path) -> None:
        if target.name == "vip100_production_v2.py" and fixture.settings.candidate_external_tree in source.parents:
            raise OSError("injected engine replacement failure")
        if target.name == "current.json" and "backups" in str(source):
            raise OSError("injected rollback failure")
        atomic_replace_from(source, target)

    tool = MaintenanceTool(
        fixture.settings,
        process_inspector=fixture.processes,
        installer_runner=fixture.installer,
        administrator_checker=fixture.administrator,
        replace_file=fail_engine_and_pointer_restore,
    )
    with pytest.raises(RollbackFailed, match="rollback failed"):
        tool.maintain(backup, f"{BUILD}:APPLY")
    journal = (backup / "maintenance_journal.jsonl").read_text(encoding="utf-8")
    assert "ROLLBACK_FAILED" in journal
    assert (fixture.install / "runtime" / BUILD).is_dir()


def test_successful_maintenance_start_and_acceptance_are_separate(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = take_backup(fixture)
    result = fixture.tool.maintain(backup, f"{BUILD}:APPLY")
    assert result["status"] == "PASS"
    assert result["next_step"] == "start"
    assert sha256_file(fixture.external / "vip100_production_v2.py") == fixture.new_engine_hash

    gui = ProcessRecord(100, 1, "无忧28.exe", str(fixture.install / "runtime" / BUILD / "无忧28.exe"), "")
    local = ProcessRecord(101, 100, "python.exe", "python.exe", "python -m vip100_local_engine.cli run-loop")
    production = ProcessRecord(102, 100, "python.exe", "python.exe", "python vip100_production_v2.py run-loop")
    fixture.processes.records = [gui, local, production]
    state_path = fixture.external / "data" / "vip100_production_v2" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["pid"] = 102
    write_json(state_path, state)
    accepted = fixture.tool.acceptance(backup)
    assert accepted["status"] == "PASS"
    assert accepted["real_draw_cycle_validation"] == "NOT_TESTED"


def test_preserve_external_policy_installs_runtime_without_writing_formal_engine(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = take_backup(fixture)
    bundle_root = fixture.candidate / "bundle_root"
    candidate_external = bundle_root / "vip100"
    current_manifest = fixture.settings.current_external_manifest
    candidate_manifest = fixture.settings.candidate_external_manifest
    candidate_manifest.write_bytes(current_manifest.read_bytes())
    for relative in ("vip100_production_v2.py", "forward_gap_prevention_v1.py"):
        (candidate_external / relative).write_bytes((fixture.external / relative).read_bytes())
    (bundle_root / "external_engine_manifest.json").write_bytes(current_manifest.read_bytes())

    outer_manifest_path = fixture.settings.candidate_bundle_manifest
    outer_manifest = json.loads(outer_manifest_path.read_text(encoding="utf-8"))
    bundle_relatives = [str(item["relative_path"]) for item in outer_manifest["files"]]
    write_zip(fixture.settings.candidate_bundle_zip, bundle_root, bundle_relatives)
    outer_manifest["zip_sha256"] = sha256_file(fixture.settings.candidate_bundle_zip)
    outer_manifest["files"] = [file_entry(bundle_root, relative) for relative in bundle_relatives]
    write_json(outer_manifest_path, outer_manifest)

    settings = replace(
        fixture.settings,
        candidate_bundle_sha256=sha256_file(fixture.settings.candidate_bundle_zip),
        candidate_bundle_manifest_sha256=sha256_file(outer_manifest_path),
        candidate_external_manifest=current_manifest,
        external_engine_policy="preserve",
        executor_sha256=sha256_file(Path(maintenance_module.__file__).resolve()),
    )
    engine_before = {
        relative: sha256_file(fixture.external / relative)
        for relative in ("vip100_production_v2.py", "forward_gap_prevention_v1.py")
    }

    def reject_formal_engine_write(source: Path, target: Path) -> None:
        if target.is_relative_to(fixture.external):
            raise AssertionError(f"preserve policy attempted formal engine write: {target}")
        atomic_replace_from(source, target)

    tool = MaintenanceTool(
        settings,
        process_inspector=fixture.processes,
        installer_runner=fixture.installer,
        administrator_checker=fixture.administrator,
        replace_file=reject_formal_engine_write,
    )
    candidate = tool.verify_candidate()
    assert candidate["external_engine_policy"] == "preserve"
    assert candidate["external_change"] == {}
    result = tool.maintain(backup, f"{BUILD}:APPLY")

    assert result["status"] == "PASS"
    assert {relative: sha256_file(fixture.external / relative) for relative in engine_before} == engine_before
    tool._verify_expected_external_engine()
    journal = (backup / "maintenance_journal.jsonl").read_text(encoding="utf-8")
    assert "EXTERNAL_ENGINE_PRESERVED_PASS" in journal
    assert "EXTERNAL_ENGINE_REPLACE_PASS" not in journal


def test_acceptance_blocks_on_runtime_or_launcher_hash_mismatch(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = take_backup(fixture)
    fixture.tool.maintain(backup, f"{BUILD}:APPLY")
    runtime_exe = fixture.install / "runtime" / BUILD / "无忧28.exe"
    runtime_exe.write_bytes(b"tampered runtime")
    fixture.install.joinpath("Wuyou28Launcher.exe").write_bytes(b"tampered launcher")
    result = fixture.tool.acceptance(backup)
    assert result["status"] == "BLOCKED"
    assert any("Runtime verification failed" in failure for failure in result["failures"])
    assert "Launcher hash differs from maintenance backup" in result["failures"]


def _set_candidate_runtime_processes(fixture, *, launchers=0, duplicate_gui=False, duplicate_local=False,
                                     duplicate_production=False, run_once=False) -> None:
    gui_path = str(fixture.install / "runtime" / BUILD / "无忧28.exe")
    records = [
        ProcessRecord(100, 1, "无忧28.exe", gui_path, ""),
        ProcessRecord(101, 100, "python.exe", "python.exe", "python -m vip100_local_engine.cli run-loop"),
        ProcessRecord(102, 100, "python.exe", "python.exe", "python vip100_production_v2.py run-loop"),
    ]
    records.extend(
        ProcessRecord(200 + index, 1, "Wuyou28Launcher.exe", str(fixture.install / "Wuyou28Launcher.exe"), "")
        for index in range(launchers)
    )
    if duplicate_gui:
        records.append(ProcessRecord(110, 1, "无忧28.exe", gui_path, ""))
    if duplicate_local:
        records.append(ProcessRecord(111, 100, "python.exe", "python.exe", "python -m vip100_local_engine.cli run-loop"))
    if duplicate_production:
        records.append(ProcessRecord(112, 100, "python.exe", "python.exe", "python vip100_production_v2.py run-loop"))
    if run_once:
        records.append(ProcessRecord(113, 100, "python.exe", "python.exe", "python vip100_production_v2.py run-once"))
    fixture.processes.records = records
    state_path = fixture.external / "data" / "vip100_production_v2" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["pid"] = 102
    write_json(state_path, state)


def _deploy_fixture_candidate(fixture) -> Path:
    backup = take_backup(fixture)
    fixture.tool.maintain(backup, f"{BUILD}:APPLY")
    _set_candidate_runtime_processes(fixture)
    return backup


def test_audit_pointer_restore_failure_keeps_lock_and_never_reports_pass(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = _deploy_fixture_candidate(fixture)
    fixture.processes.records = []
    old_payload_hash = sha256_file(backup / "install/.runtime_payload/runtime_payload.zip")

    def fail_pointer_restore(source: Path, target: Path) -> None:
        if target == fixture.install / "current.json" and backup in source.parents:
            raise OSError("injected pointer restore failure")
        atomic_replace_from(source, target)

    tool = MaintenanceTool(
        fixture.settings,
        process_inspector=fixture.processes,
        installer_runner=fixture.installer,
        administrator_checker=fixture.administrator,
        replace_file=fail_pointer_restore,
    )
    with pytest.raises(RollbackFailed, match="pointer restore failure"):
        tool.rollback(backup, f"{BUILD}:ROLLBACK")
    assert sha256_file(fixture.install / ".runtime_payload/runtime_payload.zip") == old_payload_hash
    assert sha256_file(fixture.external / "vip100_production_v2.py") == fixture.old_engine_hash
    journal = (backup / "maintenance_journal.jsonl").read_text(encoding="utf-8")
    assert "ROLLBACK_FAILED" in journal
    assert "ROLLBACK_PASS" not in journal


def test_restore_skips_readonly_target_that_already_matches_without_replacement(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = take_backup(fixture)
    _manifest, records = fixture.tool._load_backup(backup)
    key = "external_engine_file:vip100_production_v2.py"
    record = records[key]
    target = fixture.external / "vip100_production_v2.py"
    original_attributes = maintenance_module.get_windows_file_attributes(target)
    if original_attributes is not None:
        maintenance_module.set_windows_file_attributes(
            target, original_attributes | maintenance_module._FILE_ATTRIBUTE_READONLY
        )

    def replacement_must_not_run(_source: Path, _target: Path) -> None:
        raise AssertionError("matching target must not be replaced")

    tool = MaintenanceTool(
        fixture.settings,
        process_inspector=fixture.processes,
        installer_runner=fixture.installer,
        administrator_checker=fixture.administrator,
        replace_file=replacement_must_not_run,
    )
    try:
        tool._restore_file(backup, key, record, target)
        if original_attributes is not None:
            assert maintenance_module.get_windows_file_attributes(target) == (
                original_attributes | maintenance_module._FILE_ATTRIBUTE_READONLY
            )
    finally:
        if original_attributes is not None and target.exists():
            maintenance_module.set_windows_file_attributes(target, original_attributes)
    rows = [
        json.loads(line)
        for line in (backup / "maintenance_journal.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert rows[-1]["action"] == "SKIP_ALREADY_MATCHES"
    assert rows[-1]["result"] == "PASS"


@pytest.mark.skipif(os.name != "nt", reason="Windows read-only attributes are Windows-specific")
def test_restore_different_readonly_target_restores_content_and_original_attributes(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = take_backup(fixture)
    _manifest, records = fixture.tool._load_backup(backup)
    key = "external_engine_file:vip100_production_v2.py"
    record = records[key]
    target = fixture.external / "vip100_production_v2.py"
    target.write_bytes(b"different content requiring restore\n")
    original_attributes = maintenance_module.get_windows_file_attributes(target)
    readonly_attributes = int(original_attributes) | maintenance_module._FILE_ATTRIBUTE_READONLY
    maintenance_module.set_windows_file_attributes(target, readonly_attributes)
    try:
        fixture.tool._restore_file(backup, key, record, target)
        assert sha256_file(target) == str(record["sha256"])
        assert target.stat().st_size == int(record["size"])
        assert maintenance_module.get_windows_file_attributes(target) == readonly_attributes
    finally:
        if target.exists():
            maintenance_module.set_windows_file_attributes(target, int(original_attributes))


@pytest.mark.parametrize("damage", ["missing", "hash_mismatch"])
def test_audit_invalid_backup_records_unique_diagnostic_and_lock(maintenance_fixture, damage: str) -> None:
    fixture = maintenance_fixture
    backup = take_backup(fixture)
    protected = backup / "install/.runtime_payload/runtime_payload.zip"
    journal = backup / "maintenance_journal.jsonl"
    if damage == "missing":
        protected.unlink()
    else:
        protected.write_bytes(b"tampered backup")
    with pytest.raises(MaintenanceBlocked, match="backup file verification failed"):
        fixture.tool.rollback(backup, f"{BUILD}:ROLLBACK")
    with pytest.raises(MaintenanceBlocked, match="backup file verification failed"):
        fixture.tool.rollback(backup, f"{BUILD}:ROLLBACK")
    assert not journal.exists()
    diagnostics = list((fixture.settings.backup_root / "_rollback_diagnostics").glob("*.json"))
    assert len(diagnostics) == 2
    lock = json.loads(fixture.tool._rollback_lock_path(backup).read_text(encoding="utf-8"))
    assert lock["status"] == "LOCKED"
    assert Path(lock["diagnostic_path"]) in diagnostics


def test_audit_partial_rollback_failure_locks_start_guard(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = _deploy_fixture_candidate(fixture)
    fixture.processes.records = []

    def fail_engine_and_pointer_restore(source: Path, target: Path) -> None:
        if backup in source.parents and target in {
            fixture.external / "vip100_production_v2.py",
            fixture.install / "current.json",
        }:
            raise OSError("injected critical rollback failure")
        atomic_replace_from(source, target)

    tool = MaintenanceTool(
        fixture.settings,
        process_inspector=fixture.processes,
        installer_runner=fixture.installer,
        administrator_checker=fixture.administrator,
        replace_file=fail_engine_and_pointer_restore,
    )
    with pytest.raises(RollbackFailed, match="critical rollback failure"):
        tool.rollback(backup, f"{BUILD}:ROLLBACK")
    launcher = FakeLauncher()
    restarted_tool = MaintenanceTool(
        fixture.settings,
        process_inspector=fixture.processes,
        installer_runner=fixture.installer,
        launcher_runner=launcher,
        administrator_checker=fixture.administrator,
    )
    with pytest.raises(MaintenanceBlocked, match="rollback failure lock"):
        restarted_tool.start(backup, f"{BUILD}:START")
    assert launcher.calls == 0
    lock = json.loads(tool._rollback_lock_path(backup).read_text(encoding="utf-8"))
    assert lock["status"] == "LOCKED"


def test_audit_start_allows_committed_candidate_when_no_lock_exists(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = _deploy_fixture_candidate(fixture)
    fixture.processes.records = []
    launcher = FakeLauncher()
    tool = MaintenanceTool(
        fixture.settings,
        process_inspector=fixture.processes,
        installer_runner=fixture.installer,
        launcher_runner=launcher,
        administrator_checker=fixture.administrator,
    )
    result = tool.start(backup, f"{BUILD}:START")
    assert result["status"] == "PASS"
    assert launcher.calls == 1


def test_audit_rollback_restores_launcher_and_all_external_files(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = _deploy_fixture_candidate(fixture)
    fixture.processes.records = []
    launcher = fixture.install / "Wuyou28Launcher.exe"
    original_hash = sha256_file(backup / "install/Wuyou28Launcher.exe")
    launcher.write_bytes(b"tampered launcher")
    companion = fixture.external / "forward_gap_prevention_v1.py"
    companion_hash = sha256_file(backup / "external_engine/forward_gap_prevention_v1.py")
    companion.write_bytes(b"tampered companion")
    result = fixture.tool.rollback(backup, f"{BUILD}:ROLLBACK")
    assert result["status"] == "PASS"
    assert sha256_file(launcher) == original_hash
    assert sha256_file(companion) == companion_hash


def test_audit_diagnostic_write_failure_blocks_before_restore(maintenance_fixture, monkeypatch) -> None:
    fixture = maintenance_fixture
    backup = take_backup(fixture)
    protected = backup / "install/.runtime_payload/runtime_payload.zip"
    protected.unlink()
    current_before = sha256_file(fixture.install / "current.json")

    def fail_diagnostic(path: Path, payload) -> None:
        raise OSError("injected diagnostic write failure")

    monkeypatch.setattr(fixture.tool, "_write_json_exclusive", fail_diagnostic)
    with pytest.raises(MaintenanceBlocked, match="diagnostic recording failed"):
        fixture.tool.rollback(backup, f"{BUILD}:ROLLBACK")
    assert sha256_file(fixture.install / "current.json") == current_before
    lock = json.loads(fixture.tool._rollback_lock_path(backup).read_text(encoding="utf-8"))
    assert lock["status"] == "LOCKED"


def test_audit_successful_full_retry_explicitly_resolves_rollback_lock(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = _deploy_fixture_candidate(fixture)
    fixture.processes.records = []

    def fail_engine_and_pointer_restore(source: Path, target: Path) -> None:
        if backup in source.parents and target in {
            fixture.external / "vip100_production_v2.py",
            fixture.install / "current.json",
        }:
            raise OSError("injected critical rollback failure")
        atomic_replace_from(source, target)

    failing_tool = MaintenanceTool(
        fixture.settings,
        process_inspector=fixture.processes,
        installer_runner=fixture.installer,
        administrator_checker=fixture.administrator,
        replace_file=fail_engine_and_pointer_restore,
    )
    with pytest.raises(RollbackFailed):
        failing_tool.rollback(backup, f"{BUILD}:ROLLBACK")
    assert json.loads(failing_tool._rollback_lock_path(backup).read_text(encoding="utf-8"))["status"] == "LOCKED"

    recovered = fixture.tool.rollback(backup, f"{BUILD}:ROLLBACK")
    assert recovered["status"] == "PASS"
    resolved = json.loads(fixture.tool._rollback_lock_path(backup).read_text(encoding="utf-8"))
    assert resolved["status"] == "RESOLVED"
    assert resolved["resolution"] == "FULL_RESTORE_VERIFIED"
    assert Path(resolved["resolution_diagnostic_path"]).is_file()


def test_audit_unreadable_rollback_lock_blocks_start(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = _deploy_fixture_candidate(fixture)
    fixture.processes.records = []
    lock_path = fixture.tool._rollback_lock_path(backup)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_text("not-json", encoding="utf-8")
    launcher = FakeLauncher()
    tool = MaintenanceTool(
        fixture.settings,
        process_inspector=fixture.processes,
        installer_runner=fixture.installer,
        launcher_runner=launcher,
        administrator_checker=fixture.administrator,
    )
    with pytest.raises(MaintenanceBlocked, match="cannot be read reliably"):
        tool.start(backup, f"{BUILD}:START")
    assert launcher.calls == 0


def test_audit_lock_from_another_backup_cannot_be_bypassed(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    failed_backup = take_backup(fixture)
    active_backup = take_backup(fixture)
    fixture.tool.maintain(active_backup, f"{BUILD}:APPLY")
    fixture.processes.records = []

    def fail_engine_and_pointer_restore(source: Path, target: Path) -> None:
        if failed_backup in source.parents and target in {
            fixture.external / "vip100_production_v2.py",
            fixture.install / "current.json",
        }:
            raise OSError("injected critical rollback failure")
        atomic_replace_from(source, target)

    failing_tool = MaintenanceTool(
        fixture.settings,
        process_inspector=fixture.processes,
        installer_runner=fixture.installer,
        administrator_checker=fixture.administrator,
        replace_file=fail_engine_and_pointer_restore,
    )
    with pytest.raises(RollbackFailed):
        failing_tool.rollback(failed_backup, f"{BUILD}:ROLLBACK")

    launcher = FakeLauncher()
    restarted_tool = MaintenanceTool(
        fixture.settings,
        process_inspector=fixture.processes,
        installer_runner=fixture.installer,
        launcher_runner=launcher,
        administrator_checker=fixture.administrator,
    )
    with pytest.raises(MaintenanceBlocked, match="rollback failure lock"):
        restarted_tool.start(active_backup, f"{BUILD}:START")
    assert launcher.calls == 0


def test_audit_acceptance_checks_running_gui_build_not_only_pointer(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = _deploy_fixture_candidate(fixture)
    fixture.processes.records[0] = ProcessRecord(
        100,
        1,
        "无忧28.exe",
        str(fixture.install / "runtime" / OLD_BUILD / "无忧28.exe"),
        "",
    )
    result = fixture.tool.acceptance(backup)
    assert result["status"] == "BLOCKED"
    assert "GUI executable is not from candidate runtime" in result["failures"]


@pytest.mark.parametrize(
    "variant,expected",
    [
        ("duplicate_gui", "expected exactly one gui"),
        ("duplicate_local", "expected exactly one local_v2"),
        ("duplicate_production", "expected exactly one production_loop"),
        ("run_once", "unexpected run-once count"),
    ],
)
def test_audit_acceptance_blocks_duplicate_or_run_once_processes(
    maintenance_fixture, variant: str, expected: str
) -> None:
    fixture = maintenance_fixture
    backup = _deploy_fixture_candidate(fixture)
    _set_candidate_runtime_processes(fixture, **{variant: True})
    result = fixture.tool.acceptance(backup)
    assert result["status"] == "BLOCKED"
    assert any(expected in failure for failure in result["failures"])


def test_audit_acceptance_blocks_duplicate_launcher(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = _deploy_fixture_candidate(fixture)
    _set_candidate_runtime_processes(fixture, launchers=2)
    result = fixture.tool.acceptance(backup)
    assert result["status"] == "BLOCKED"
    assert len(result["snapshot"]["processes"]["launcher"]) == 2
    assert any("expected at most one launcher" in failure for failure in result["failures"])


@pytest.mark.parametrize(
    "executable,gui_parent,expected",
    [
        ("", 200, "Launcher executable path is unreadable"),
        ("C:\\unexpected\\Wuyou28Launcher.exe", 200, "Launcher executable path is not the formal Launcher"),
        (None, 1, "GUI is not owned by the observed Launcher"),
    ],
)
def test_audit_acceptance_blocks_launcher_path_or_ownership(
    maintenance_fixture, executable: str | None, gui_parent: int, expected: str
) -> None:
    fixture = maintenance_fixture
    backup = _deploy_fixture_candidate(fixture)
    _set_candidate_runtime_processes(fixture, launchers=1)
    launcher = fixture.processes.records[3]
    fixture.processes.records[0] = ProcessRecord(
        100,
        gui_parent,
        "无忧28.exe",
        str(fixture.install / "runtime" / BUILD / "无忧28.exe"),
        "",
    )
    fixture.processes.records[3] = ProcessRecord(
        launcher.pid,
        launcher.parent_pid,
        launcher.name,
        str(fixture.install / "Wuyou28Launcher.exe") if executable is None else executable,
        launcher.command_line,
    )
    result = fixture.tool.acceptance(backup)
    assert result["status"] == "BLOCKED"
    assert expected in result["failures"]


def test_audit_acceptance_allows_one_verified_launcher_owner(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = _deploy_fixture_candidate(fixture)
    _set_candidate_runtime_processes(fixture, launchers=1)
    fixture.processes.records[0] = ProcessRecord(
        100,
        200,
        "无忧28.exe",
        str(fixture.install / "runtime" / BUILD / "无忧28.exe"),
        "",
    )
    result = fixture.tool.acceptance(backup)
    assert result["status"] == "PASS"


@pytest.mark.parametrize("failure", ["process", "state"])
def test_audit_acceptance_read_failure_never_returns_pass(maintenance_fixture, failure: str) -> None:
    fixture = maintenance_fixture
    backup = _deploy_fixture_candidate(fixture)
    if failure == "process":
        fixture.processes.list = lambda: (_ for _ in ()).throw(OSError("process table unavailable"))
        with pytest.raises(OSError, match="process table unavailable"):
            fixture.tool.acceptance(backup)
    else:
        state_path = fixture.external / "data" / "vip100_production_v2" / "state.json"
        state_path.unlink()
        with pytest.raises(MaintenanceBlocked, match="state file is missing"):
            fixture.tool.acceptance(backup)


@pytest.mark.parametrize(
    "error",
    [OSError("process table unavailable"), MaintenanceBlocked("state file is missing")],
)
def test_audit_cli_reports_acceptance_read_failure_as_blocked(monkeypatch, capsys, error: Exception) -> None:
    class FailingTool:
        def acceptance(self, backup_dir: Path):
            raise error

    monkeypatch.setattr(maintenance_module.Settings, "load", lambda *args, **kwargs: object())
    monkeypatch.setattr(maintenance_module, "MaintenanceTool", lambda settings: FailingTool())
    result = maintenance_module.main(["acceptance", "--backup-dir", "simulated-backup"])
    report = json.loads(capsys.readouterr().err)
    assert result == 2
    assert report["status"] == "BLOCKED"


def test_audit_acceptance_is_read_only_for_production_artifacts(maintenance_fixture) -> None:
    fixture = maintenance_fixture
    backup = _deploy_fixture_candidate(fixture)
    data = fixture.external / "data" / "vip100_production_v2"
    protected = {
        "current": fixture.install / "current.json",
        "queue": fixture.queue,
        "state": data / "state.json",
        "prediction": data / "prediction.json",
        "receipt": data / "receipt.json",
        "bundle": data / "bundle.json",
        "outcome": data / "outcome.json",
    }
    for name, path in protected.items():
        if not path.exists():
            path.write_bytes((name + " evidence\n").encode("ascii"))
    before = {name: sha256_file(path) for name, path in protected.items()}
    result = fixture.tool.acceptance(backup)
    after = {name: sha256_file(path) for name, path in protected.items()}
    assert result["status"] == "PASS"
    assert before == after


def test_launcher_override_is_child_only(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    captured = {}
    original = os.environ.get("WUYOU28_UPDATE_URL")
    os.environ["WUYOU28_UPDATE_URL"] = "https://configured.invalid/manifest.json"

    class Process:
        pid = 700

    def fake_popen(command, *, cwd, env):
        captured.update(command=command, cwd=cwd, env=dict(env))
        return Process()

    monkeypatch.setattr("maintenance.wuyou28_3870_maintenance.subprocess.Popen", fake_popen)
    try:
        launcher = tmp_path / "Wuyou28Launcher.exe"
        launcher.write_bytes(b"launcher")
        pid = LauncherRunner().start(launcher, tmp_path)
        assert pid == 700
        assert captured["env"]["WUYOU28_UPDATE_URL"] == ""
        assert os.environ["WUYOU28_UPDATE_URL"] == "https://configured.invalid/manifest.json"
    finally:
        if original is None:
            os.environ.pop("WUYOU28_UPDATE_URL", None)
        else:
            os.environ["WUYOU28_UPDATE_URL"] = original
