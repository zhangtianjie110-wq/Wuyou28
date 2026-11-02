from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from app.launcher import Launcher, UpdatePackage
from app.runtime_manifest import create_manifest, validate_runtime, write_manifest


@dataclass
class _Result:
    returncode: int = 0


class _Process:
    def __init__(self, returncode: int | None = None):
        self.returncode = returncode

    def poll(self):
        return self.returncode


class _MapOpener:
    def __init__(self, values: dict[str, bytes]):
        self.values = values

    def __call__(self, request, **_kwargs):
        return io.BytesIO(self.values[request.full_url])


class _InterruptedResponse(io.BytesIO):
    def __init__(self, payload: bytes):
        super().__init__(payload)
        self._reads = 0

    def read(self, size: int = -1) -> bytes:
        self._reads += 1
        if self._reads > 1:
            raise OSError("INTERRUPTED_DOWNLOAD")
        return super().read(size)


class _InterruptedOpener:
    def __init__(self, payload: bytes):
        self.payload = payload

    def __call__(self, _request, **_kwargs):
        return _InterruptedResponse(self.payload)


class _RouteOpener:
    def __init__(self, manifest_url: str, manifest: bytes, package_url: str, package: Path):
        self.manifest_url = manifest_url
        self.manifest = manifest
        self.package_url = package_url
        self.package = package

    def __call__(self, request, **_kwargs):
        if request.full_url == self.manifest_url:
            return io.BytesIO(self.manifest)
        if request.full_url == self.package_url:
            return self.package.open("rb")
        raise KeyError(request.full_url)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _write_runtime(root: Path, seed: str, version: str) -> Path:
    runtime = root / seed
    files = {
        "无忧28.exe": b"MZ app " + seed.encode("ascii"),
        "_internal/PySide6/QtCore.pyd": b"qtcore-" + seed.encode("ascii"),
        "_internal/PySide6/Qt6Core.dll": b"qt6core-" + seed.encode("ascii"),
        "_internal/PySide6/Qt6Gui.dll": b"qt6gui-" + seed.encode("ascii"),
        "_internal/PySide6/Qt6Widgets.dll": b"qt6widgets-" + seed.encode("ascii"),
        "_internal/PySide6/plugins/platforms/qwindows.dll": b"qwindows-" + seed.encode("ascii"),
    }
    for relative, payload in files.items():
        path = runtime / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    manifest = create_manifest(runtime, app_version=version)
    write_manifest(runtime, manifest)
    destination = root / manifest["build_id"]
    runtime.rename(destination)
    return destination


def _zip_runtime(runtime: Path, archive: Path, *, compression=zipfile.ZIP_DEFLATED) -> None:
    with zipfile.ZipFile(archive, "w", compression) as bundle:
        for path in runtime.rglob("*"):
            if path.is_file():
                bundle.write(path, path.relative_to(runtime).as_posix())


def _state(runtime: Path, version: str) -> dict[str, str]:
    build_id = runtime.name
    return {
        "app_version": version,
        "current_build_id": build_id,
        "previous_build_id": "",
        "runtime_path": f"runtime/{build_id}",
        "last_known_good_build_id": build_id,
    }


class Stage3FailureInjectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.install = self.root / "Program Files" / "无忧28"
        self.home = self.root / "Local AppData" / "无忧28"
        self.runtime_root = self.install / "runtime"
        self.old = _write_runtime(self.runtime_root, "BUILD-A", "1.0.0")
        self.current = _state(self.old, "1.0.0")
        self.install.mkdir(parents=True, exist_ok=True)
        self.current_path = self.install / "current.json"
        self.current_path.write_text(json.dumps(self.current), encoding="utf-8")
        self.user_files = {
            "VIP100": self.home / "data" / "vip100_history.sqlite3",
            "YU28": self.home / "data" / "yu28.db",
            "DATABASE": self.home / "data" / "strategy_lab.db",
            "CONFIG": self.home / "config" / "settings.json",
            "EXPERIMENTS": self.home / "data" / "experiment_history.bin",
        }
        for label, path in self.user_files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(("protected-" + label).encode("ascii"))
        self.user_snapshot = {
            label: hashlib.sha256(path.read_bytes()).hexdigest()
            for label, path in self.user_files.items()
        }

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _launcher(self, **overrides) -> Launcher:
        options = {
            "install_root": self.install,
            "app_home": self.home,
            "health_seconds": 0,
            "command_runner": lambda *_a, **_k: _Result(0),
            "process_factory": lambda *_a, **_k: _Process(None),
            "sleep": lambda _seconds: None,
        }
        options.update(overrides)
        return Launcher(**options)

    def _package(self, seed: str = "BUILD-B", version: str = "1.0.1"):
        runtime = _write_runtime(self.root / "packages" / seed, seed, version)
        archive = self.root / f"{seed}.zip"
        _zip_runtime(runtime, archive)
        manifest_path = runtime / "runtime_manifest.json"
        package = UpdatePackage(
            app_version=version,
            build_id=runtime.name,
            package_url=f"https://updates.invalid/{seed}.zip",
            package_sha256=_sha256(archive),
            package_size=archive.stat().st_size,
            runtime_manifest_sha256=_sha256(manifest_path),
        )
        return runtime, archive, package

    def _assert_current(self, build_id: str) -> dict:
        payload = json.loads(self.current_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["current_build_id"], build_id)
        valid, detail = validate_runtime(self.install / payload["runtime_path"])
        self.assertTrue(valid, detail)
        return payload

    def _assert_user_data_safe(self) -> None:
        actual = {
            label: hashlib.sha256(path.read_bytes()).hexdigest()
            for label, path in self.user_files.items()
        }
        self.assertEqual(actual, self.user_snapshot)

    def test_bad_sha_and_bad_size_are_rejected(self):
        _runtime, archive, package = self._package()
        payload = archive.read_bytes()
        launcher = self._launcher(opener=_MapOpener({package.package_url: payload}))
        bad_sha = UpdatePackage(
            package.app_version, package.build_id, package.package_url,
            "0" * 64, package.package_size, package.runtime_manifest_sha256,
        )
        with self.assertRaisesRegex(ValueError, "PACKAGE_SHA256_MISMATCH"):
            launcher.stage_package(bad_sha)
        bad_size = UpdatePackage(
            package.app_version, package.build_id, package.package_url,
            package.package_sha256, package.package_size + 1,
            package.runtime_manifest_sha256,
        )
        with self.assertRaisesRegex(ValueError, "PACKAGE_SIZE_MISMATCH"):
            launcher.stage_package(bad_size)
        self._assert_current(self.old.name)
        self._assert_user_data_safe()

    def test_bad_manifest_and_missing_qt_files_are_rejected(self):
        for index, missing in enumerate(
            (None, "_internal/PySide6/Qt6Core.dll", "_internal/PySide6/plugins/platforms/qwindows.dll")
        ):
            seed = f"BROKEN-{index}"
            runtime = _write_runtime(self.root / "broken" / seed, seed, "1.0.1")
            build_id = runtime.name
            if missing is None:
                (runtime / "runtime_manifest.json").write_text("{invalid-json", encoding="utf-8")
            else:
                (runtime / missing).unlink()
            archive = self.root / f"broken-{index}.zip"
            _zip_runtime(runtime, archive)
            package = UpdatePackage(
                "1.0.1", build_id, f"https://updates.invalid/broken-{index}.zip",
                _sha256(archive), archive.stat().st_size,
                _sha256(runtime / "runtime_manifest.json"),
            )
            launcher = self._launcher(opener=_MapOpener({package.package_url: archive.read_bytes()}))
            with self.assertRaises(ValueError):
                launcher.stage_package(package)
        self._assert_current(self.old.name)
        self._assert_user_data_safe()

    def test_self_test_failure_rejects_update(self):
        _runtime, archive, package = self._package()
        launcher = self._launcher(
            opener=_MapOpener({package.package_url: archive.read_bytes()}),
            command_runner=lambda *_a, **_k: _Result(78),
        )
        launcher.check_update = lambda _current: package
        result = launcher.run()
        self.assertEqual(result["status"], "STARTED")
        self._assert_current(self.old.name)
        self.assertFalse((self.runtime_root / package.build_id).exists())
        self._assert_user_data_safe()

    def test_startup_failure_rolls_back_and_restores_last_known_good(self):
        _runtime, archive, package = self._package()
        processes = iter((_Process(1), _Process(None)))
        launcher = self._launcher(
            opener=_MapOpener({package.package_url: archive.read_bytes()}),
            process_factory=lambda *_a, **_k: next(processes),
            health_seconds=0.001,
        )
        launcher.check_update = lambda _current: package
        result = launcher.run()
        self.assertEqual(result["status"], "ROLLED_BACK")
        state = self._assert_current(self.old.name)
        self.assertEqual(state["previous_build_id"], package.build_id)
        self.assertEqual(state["last_known_good_build_id"], self.old.name)
        self.assertTrue((self.runtime_root / package.build_id).is_dir())
        self._assert_user_data_safe()

    def test_interrupted_download_extract_and_current_switch_are_safe(self):
        _runtime, archive, package = self._package()
        payload = archive.read_bytes()

        download_launcher = self._launcher(opener=_InterruptedOpener(payload))
        download_launcher.check_update = lambda _current: package
        self.assertEqual(download_launcher.run()["status"], "STARTED")
        self._assert_current(self.old.name)

        extract_launcher = self._launcher(opener=_MapOpener({package.package_url: payload}))
        extract_launcher.check_update = lambda _current: package
        with patch.object(Launcher, "_safe_extract", side_effect=OSError("INTERRUPTED_EXTRACT")):
            self.assertEqual(extract_launcher.run()["status"], "STARTED")
        self._assert_current(self.old.name)

        switch_launcher = self._launcher(opener=_MapOpener({package.package_url: payload}))
        switch_launcher.check_update = lambda _current: package
        real_replace = os.replace

        def interrupted_replace(source, destination):
            if Path(destination).resolve() == self.current_path.resolve():
                raise OSError("INTERRUPTED_CURRENT_SWITCH")
            return real_replace(source, destination)

        with patch("app.launcher.os.replace", side_effect=interrupted_replace):
            self.assertEqual(switch_launcher.run()["status"], "STARTED")
        self._assert_current(self.old.name)
        self.assertFalse(self.current_path.with_name("current.json.tmp").exists())
        backup = json.loads(self.current_path.with_name("current.json.bak").read_text(encoding="utf-8"))
        self.assertEqual(backup["current_build_id"], self.old.name)
        self._assert_user_data_safe()

    def test_interrupted_runtime_install_never_exposes_partial_build(self):
        runtime, _archive, package = self._package()
        launcher = self._launcher()
        real_copytree = shutil.copytree

        def interrupted_copytree(source, destination, *args, **kwargs):
            Path(destination).mkdir(parents=True, exist_ok=True)
            shutil.copy2(Path(source) / "无忧28.exe", Path(destination) / "无忧28.exe")
            raise OSError("INTERRUPTED_RUNTIME_INSTALL")

        with patch("app.launcher.shutil.copytree", side_effect=interrupted_copytree):
            with self.assertRaisesRegex(OSError, "INTERRUPTED_RUNTIME_INSTALL"):
                launcher.install_runtime(runtime, package)
        self.assertFalse((self.runtime_root / package.build_id).exists())
        self.assertFalse((self.runtime_root / f"{package.build_id}.installing").exists())
        self._assert_current(self.old.name)
        self._assert_user_data_safe()
        self.assertIsNotNone(real_copytree)

    def test_invalid_current_and_missing_runtime_recover_to_valid_runtime(self):
        self.current_path.write_text("{broken", encoding="utf-8")
        state = self._launcher().migrate_legacy_install()
        self.assertEqual(state["current_build_id"], self.old.name)
        self._assert_current(self.old.name)

        missing = dict(state)
        missing["current_build_id"] = "MISSING-BUILD"
        missing["runtime_path"] = "runtime/MISSING-BUILD"
        missing["last_known_good_build_id"] = ""
        self.current_path.write_text(json.dumps(missing), encoding="utf-8")
        backup = self.current_path.with_name("current.json.bak")
        if backup.exists():
            backup.unlink()
        recovered = self._launcher().migrate_legacy_install()
        self.assertEqual(recovered["current_build_id"], self.old.name)
        self._assert_current(self.old.name)
        self._assert_user_data_safe()

    def test_unicode_path_and_view_only_user_data_boundary(self):
        launcher = self._launcher()
        state = launcher.read_current()
        resolved = launcher._runtime_path(state)
        self.assertIn("无忧28", str(resolved))
        self.assertNotIn("??28", str(resolved))
        self.assertNotIn("鏃犲咖28", str(resolved))
        self._assert_user_data_safe()


@unittest.skipUnless(os.name == "nt", "Packaged runtime acceptance is Windows-only")
class Stage3RealRuntimeUpgradeTests(unittest.TestCase):
    def test_real_full_runtime_a_to_b_to_c(self):
        repository = Path(__file__).resolve().parents[1]
        app_name = chr(0x65E0) + chr(0x5FE7) + "28"
        runtime_a = repository / "dist" / app_name
        runtime_b = repository / "dist" / "phase3" / "runtime" / "E8E33E47DA6DCF9DBEA314F7"
        runtime_c = repository / "dist" / "phase3" / "runtime" / "B8B3513E065454C5950FB132"
        runtimes = (runtime_a, runtime_b, runtime_c)
        if not all((runtime / "runtime_manifest.json").is_file() for runtime in runtimes):
            self.skipTest("legacy A/B/C runtime fixtures are not part of the source checkout")
        identities = []
        for runtime in runtimes:
            valid, detail = validate_runtime(runtime)
            self.assertTrue(valid, detail)
            identities.append(detail)
        self.assertEqual(len(set(identities)), 3)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            install = root / "Program Files" / app_name
            home = root / "Local AppData" / app_name
            installed_a = install / "runtime" / identities[0]
            shutil.copytree(runtime_a, installed_a)
            install.mkdir(parents=True, exist_ok=True)
            current_path = install / "current.json"
            current_path.write_text(json.dumps(_state(installed_a, "1.0.0")), encoding="utf-8")
            marker = home / "data" / "strategy_lab.db"
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_bytes(b"formal-user-data-sentinel")
            marker_hash = hashlib.sha256(marker.read_bytes()).hexdigest()

            previous = identities[0]
            for sequence, (runtime, identity) in enumerate(zip(runtimes[1:], identities[1:]), 1):
                archive = root / f"runtime-{sequence}.zip"
                _zip_runtime(runtime, archive, compression=zipfile.ZIP_STORED)
                package_url = f"https://updates.invalid/runtime-{sequence}.zip"
                manifest_url = f"https://updates.invalid/update-{sequence}.json"
                package = {
                    "app_version": "1.0.0",
                    "build_id": identity,
                    "package_url": package_url,
                    "package_sha256": _sha256(archive),
                    "package_size": archive.stat().st_size,
                    "runtime_manifest_sha256": _sha256(runtime / "runtime_manifest.json"),
                }
                route = _RouteOpener(
                    manifest_url,
                    json.dumps(package).encode("utf-8"),
                    package_url,
                    archive,
                )
                launcher = Launcher(
                    install_root=install,
                    app_home=home,
                    manifest_url=manifest_url,
                    opener=route,
                    process_factory=lambda *_a, **_k: _Process(None),
                    command_runner=subprocess.run,
                    health_seconds=0,
                )
                result = launcher.run()
                self.assertEqual(result["status"], "UPDATED")
                state = json.loads(current_path.read_text(encoding="utf-8"))
                self.assertEqual(state["current_build_id"], identity)
                self.assertEqual(state["previous_build_id"], previous)
                self.assertEqual(state["last_known_good_build_id"], identity)
                self.assertEqual(
                    launcher._runtime_path(state),
                    (install / "runtime" / identity).resolve(),
                )
                self.assertTrue((install / "runtime" / identity / "_internal").is_dir())
                valid, detail = validate_runtime(install / "runtime" / identity)
                self.assertTrue(valid, detail)
                self.assertEqual(hashlib.sha256(marker.read_bytes()).hexdigest(), marker_hash)
                previous = identity


if __name__ == "__main__":
    unittest.main()
