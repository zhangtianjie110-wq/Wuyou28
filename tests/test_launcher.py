from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from app.launcher import Launcher, UpdatePackage
from app.runtime_manifest import create_manifest, write_manifest


@dataclass
class _Result:
    returncode: int = 0


class _Process:
    def __init__(self, returncode: int | None = None):
        self.returncode = returncode

    def poll(self):
        return self.returncode


def _runtime(root: Path, build_id: str, version: str) -> Path:
    runtime = root / build_id
    (runtime / "_internal" / "PySide6" / "plugins" / "platforms").mkdir(
        parents=True, exist_ok=True
    )
    files = {
        "无忧28.exe": b"MZ app " + build_id.encode(),
        "_internal/PySide6/QtCore.pyd": b"qtcore",
        "_internal/PySide6/Qt6Core.dll": b"qt6core",
        "_internal/PySide6/Qt6Gui.dll": b"qt6gui",
        "_internal/PySide6/Qt6Widgets.dll": b"qt6widgets",
        "_internal/PySide6/plugins/platforms/qwindows.dll": b"qwindows",
    }
    for relative, payload in files.items():
        path = runtime / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    manifest = create_manifest(runtime, app_version=version)
    write_manifest(runtime, manifest)
    actual = root / manifest["build_id"]
    if actual != runtime:
        runtime.rename(actual)
        return actual
    return runtime


def _zip_runtime(runtime: Path, archive: Path) -> None:
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for path in runtime.rglob("*"):
            if path.is_file():
                bundle.write(path, path.relative_to(runtime).as_posix())


class _MapOpener:
    def __init__(self, values: dict[str, bytes]):
        self.values = values

    def __call__(self, request, **_kwargs):
        key = request.full_url
        return io.BytesIO(self.values[key])


class LauncherTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.install = self.root / "Program Files" / "无忧28"
        self.home = self.root / "Local AppData" / "无忧28"
        self.runtime = self.install / "runtime"
        self.old = _runtime(self.runtime, "BUILD-A", "1.0.0")
        old_manifest = json.loads((self.old / "runtime_manifest.json").read_text(encoding="utf-8"))
        self.current = {
            "app_version": "1.0.0",
            "current_build_id": old_manifest["build_id"],
            "previous_build_id": "",
            "runtime_path": f"runtime/{old_manifest['build_id']}",
            "last_known_good_build_id": old_manifest["build_id"],
            "updated_at": "2026-10-10T00:00:00+00:00",
        }
        self.install.mkdir(parents=True, exist_ok=True)
        (self.install / "current.json").write_text(
            json.dumps(self.current), encoding="utf-8"
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _launcher(self, **kwargs) -> Launcher:
        return Launcher(
            install_root=self.install,
            app_home=self.home,
            health_seconds=0,
            command_runner=lambda *_a, **_k: _Result(0),
            **kwargs,
        )

    def test_current_json_and_unicode_runtime_resolution(self):
        state = self._launcher().read_current()
        self.assertEqual(state["current_build_id"], self.current["current_build_id"])
        self.assertEqual(self._launcher()._runtime_path(state), self.old.resolve())

    def test_migrates_legacy_runtime_without_touching_user_home(self):
        legacy = self.root / "legacy"
        legacy.mkdir()
        source = _runtime(legacy, "BUILD-A", "1.0.0")
        for item in source.iterdir():
            destination = self.install / item.name
            if item.is_dir():
                shutil.copytree(item, destination)
            else:
                shutil.copy2(item, destination)
        shutil.rmtree(self.runtime)
        (self.install / "current.json").unlink()
        marker = self.home / "data" / "strategy_lab.db"
        marker.parent.mkdir(parents=True)
        marker.write_bytes(b"user-data")
        state = self._launcher().migrate_legacy_install()
        self.assertTrue((self.install / "current.json").is_file())
        self.assertTrue((self.install / "runtime" / state["current_build_id"]).is_dir())
        self.assertEqual(marker.read_bytes(), b"user-data")

    def test_check_update_accepts_legacy_file_size_field(self):
        manifest_url = "https://updates.invalid/manifest.json"
        payload = {
            "app_version": "1.0.1",
            "build_id": "B" * 24,
            "package_url": "https://updates.invalid/build-b.zip",
            "package_sha256": "A" * 64,
            "file_size": 12345,
        }
        launcher = self._launcher(
            manifest_url=manifest_url,
            opener=_MapOpener(
                {manifest_url: json.dumps(payload).encode("utf-8")}
            ),
        )

        package = launcher.check_update()

        self.assertIsNotNone(package)
        self.assertEqual(package.package_size, 12345)
        self.assertEqual(package.package_sha256, "A" * 64)

    def test_known_legacy_server_manifest_url_is_migrated(self):
        for old_url in (
            "http://202.61.72.76/version.json",
            "http://202.61.72.76/updates/version.json",
        ):
            with self.subTest(old_url=old_url):
                launcher = self._launcher(manifest_url=old_url)
                self.assertEqual(
                    "http://202.61.72.76/updates/update_manifest.json",
                    launcher.manifest_url,
                )

        custom = self._launcher(manifest_url="https://updates.invalid/version.json")
        self.assertEqual("https://updates.invalid/version.json", custom.manifest_url)

    def test_check_update_rejects_missing_versioned_runtime_fields(self):
        manifest_url = "https://updates.invalid/manifest.json"
        legacy = {
            "version": "1.0.1",
            "download_url": "https://updates.invalid/legacy.exe",
            "file_size": 12345,
        }
        launcher = self._launcher(
            manifest_url=manifest_url,
            opener=_MapOpener({manifest_url: json.dumps(legacy).encode("utf-8")}),
        )

        self.assertIsNone(launcher.check_update())
        self.assertIn("LEGACY_MANIFEST_IGNORED", launcher.log_path.read_text(encoding="utf-8"))
        self.assertNotIn("UPDATE_CHECK_FAILED", launcher.log_path.read_text(encoding="utf-8"))

    def test_check_update_rejects_invalid_package_size_types(self):
        manifest_url = "https://updates.invalid/manifest.json"
        base = {
            "app_version": "1.0.1",
            "build_id": "B" * 24,
            "package_url": "https://updates.invalid/build-b.zip",
        }
        for invalid in (True, 12.5, 0, -1, "12.5", {}, []):
            payload = {**base, "package_size": invalid}
            launcher = self._launcher(
                manifest_url=manifest_url,
                opener=_MapOpener(
                    {manifest_url: json.dumps(payload).encode("utf-8")}
                ),
            )
            with self.subTest(package_size=invalid):
                self.assertIsNone(launcher.check_update())

    def test_check_update_rejects_invalid_or_unsafe_build_ids(self):
        manifest_url = "https://updates.invalid/manifest.json"
        base = {
            "app_version": "1.0.1",
            "package_url": "https://updates.invalid/build.zip",
            "package_size": 123,
        }
        invalid_build_ids = (
            "",
            "B" * 23,
            "B" * 25,
            "b" * 24,
            "G" * 24,
            "../outside",
            "..\\outside",
        )
        for build_id in invalid_build_ids:
            launcher = self._launcher(
                manifest_url=manifest_url,
                opener=_MapOpener(
                    {
                        manifest_url: json.dumps(
                            {**base, "build_id": build_id}
                        ).encode("utf-8")
                    }
                ),
            )
            with self.subTest(build_id=build_id):
                self.assertIsNone(launcher.check_update())

    def test_stage_package_rejects_unsafe_build_id_before_staging(self):
        launcher = self._launcher()
        package = UpdatePackage(
            app_version="1.0.1",
            build_id="..\\outside",
            package_url="https://updates.invalid/build.zip",
        )

        with self.assertRaisesRegex(ValueError, "build_id"):
            launcher.stage_package(package)

        self.assertFalse((self.home / "outside").exists())

    def test_check_update_version_and_build_matching_rules(self):
        manifest_url = "https://updates.invalid/manifest.json"

        def check(version: str, build_id: str, published_at: str = "2026-10-11T00:00:00+00:00"):
            payload = {
                "app_version": version,
                "build_id": build_id,
                "package_url": "https://updates.invalid/build.zip",
                "package_size": "123",
                "published_at": published_at,
            }
            return self._launcher(
                manifest_url=manifest_url,
                opener=_MapOpener(
                    {manifest_url: json.dumps(payload).encode("utf-8")}
                ),
            ).check_update()

        self.assertIsNone(check("0.9.9", "OLDER-BUILD"))
        self.assertIsNone(check("1.0.0", self.current["current_build_id"]))
        same_version_new_build = check("1.0.0", "B" * 24)
        self.assertIsNotNone(same_version_new_build)
        self.assertEqual(123, same_version_new_build.package_size)
        self.assertIsNone(
            check("1.0.0", "C" * 24, "2026-10-09T23:59:59+00:00")
        )
        self.assertIsNone(check("1.0.0", "D" * 24, ""))

    def test_full_package_stage_hash_manifest_and_self_test(self):
        package_runtime = _runtime(self.root / "package", "BUILD-B", "1.0.1")
        archive = self.root / "build-b.zip"
        _zip_runtime(package_runtime, archive)
        package = UpdatePackage(
            app_version="1.0.1",
            build_id=json.loads(
                (package_runtime / "runtime_manifest.json").read_text(encoding="utf-8")
            )["build_id"],
            package_url="https://updates.invalid/build-b.zip",
            package_sha256=hashlib.sha256(archive.read_bytes()).hexdigest().upper(),
            package_size=archive.stat().st_size,
            runtime_manifest_sha256=hashlib.sha256(
                (package_runtime / "runtime_manifest.json").read_bytes()
            ).hexdigest().upper(),
        )
        launcher = self._launcher(
            opener=_MapOpener({package.package_url: archive.read_bytes()})
        )
        staged = launcher.stage_package(package)
        launcher.self_test(staged)
        installed = launcher.install_runtime(staged, package)
        self.assertTrue(installed.is_dir())
        self.assertEqual(launcher._validate_runtime(installed), package.build_id)

    def test_atomic_switch_preserves_previous_runtime(self):
        package_runtime = _runtime(self.root / "package", "BUILD-B", "1.0.1")
        manifest = json.loads((package_runtime / "runtime_manifest.json").read_text(encoding="utf-8"))
        package = UpdatePackage("1.0.1", manifest["build_id"], "file:///build-b.zip")
        launcher = self._launcher()
        state = launcher._switch_state(self.current, package)
        self.assertEqual(state["previous_build_id"], self.current["current_build_id"])
        payload = json.loads((self.install / "current.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["current_build_id"], package.build_id)
        self.assertEqual(payload["previous_build_id"], self.current["current_build_id"])
        self.assertTrue((self.install / "current.json.bak").is_file())

    def test_reinstall_same_build_preserves_previous_pointer_without_rewrite(self):
        current = {
            **self.current,
            "previous_build_id": "KNOWN-PREVIOUS-BUILD",
            "updated_at": "2026-10-07T00:00:00+00:00",
        }
        launcher = self._launcher()
        package = UpdatePackage(
            current["app_version"],
            current["current_build_id"],
            "file:///same-build.zip",
        )
        with patch.object(launcher, "_write_json_atomic") as write:
            state = launcher._switch_state(current, package)
        write.assert_not_called()
        self.assertEqual(state, current)
        self.assertEqual(state["previous_build_id"], "KNOWN-PREVIOUS-BUILD")

    def test_startup_failure_rolls_back(self):
        launcher = self._launcher(process_factory=lambda *_a, **_k: _Process(1))
        failed = launcher._switch_state(
            self.current,
            UpdatePackage("1.0.1", "BUILD-B", "file:///build-b.zip"),
        )
        # Use the existing valid runtime as the previous target for a direct
        # rollback test; no process or database is started.
        failed["previous_build_id"] = self.current["current_build_id"]
        restored = launcher.rollback(failed)
        self.assertEqual(restored["current_build_id"], self.current["current_build_id"])

if __name__ == "__main__":
    unittest.main()
