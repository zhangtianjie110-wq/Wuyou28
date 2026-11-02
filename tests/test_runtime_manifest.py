from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from app.runtime_manifest import create_manifest, validate_runtime, write_manifest


class RuntimeManifestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        for relative in (
            "无忧28.exe",
            "_internal/PySide6/QtCore.pyd",
            "_internal/PySide6/Qt6Core.dll",
            "_internal/PySide6/Qt6Gui.dll",
            "_internal/PySide6/Qt6Widgets.dll",
            "_internal/PySide6/plugins/platforms/qwindows.dll",
        ):
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(relative.encode("utf-8"))

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_manifest_matches_complete_runtime(self) -> None:
        write_manifest(self.root, create_manifest(self.root, app_version="1.0.0"))
        self.assertEqual(validate_runtime(self.root)[0], True)

    def test_mismatch_and_missing_runtime_fail(self) -> None:
        payload = create_manifest(self.root, app_version="1.0.0")
        payload["build_id"] = "MISMATCH"
        write_manifest(self.root, payload)
        self.assertFalse(validate_runtime(self.root)[0])
        write_manifest(self.root, create_manifest(self.root, app_version="1.0.0"))
        (self.root / "_internal/PySide6/Qt6Core.dll").unlink()
        self.assertFalse(validate_runtime(self.root)[0])


if __name__ == "__main__":
    unittest.main()
