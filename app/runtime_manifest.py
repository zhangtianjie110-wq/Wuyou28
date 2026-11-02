"""Build and validate the immutable PyInstaller runtime payload.

The executable and its ``_internal`` directory are one release unit.  This
module deliberately uses only the standard library so it can run from the
PyInstaller runtime hook before PySide6 is imported.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import platform
import sys
from typing import Any


MANIFEST_NAME = "runtime_manifest.json"
KEY_FILES = (
    "无忧28.exe",
    "_internal/PySide6/QtCore.pyd",
    "_internal/PySide6/Qt6Core.dll",
    "_internal/PySide6/Qt6Gui.dll",
    "_internal/PySide6/Qt6Widgets.dll",
    "_internal/PySide6/plugins/platforms/qwindows.dll",
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _normal_key(path: str) -> str:
    return path.replace("\\", "/")


def runtime_file_hashes(root: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for relative in KEY_FILES:
        path = root / Path(relative)
        if not path.is_file():
            raise FileNotFoundError(f"runtime file missing: {relative}")
        hashes[_normal_key(relative)] = sha256_file(path)
    return hashes


def runtime_hash(file_hashes: dict[str, str]) -> str:
    payload = "".join(
        f"{name}={file_hashes[name]}\n" for name in sorted(file_hashes)
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest().upper()


def build_id(exe_sha256: str, runtime_digest: str) -> str:
    payload = f"{exe_sha256.upper()}:{runtime_digest.upper()}".encode("ascii")
    return hashlib.sha256(payload).hexdigest()[:24].upper()


def create_manifest(
    root: Path,
    *,
    app_version: str,
    python_version: str | None = None,
    pyinstaller_version: str = "",
    pyside6_version: str = "",
    shiboken6_version: str = "",
    qt_version: str = "",
    build_timestamp: str = "",
) -> dict[str, Any]:
    hashes = runtime_file_hashes(root)
    exe_sha256 = hashes["无忧28.exe"]
    digest = runtime_hash(hashes)
    critical_files = [
        {
            "relative_path": relative,
            "size": (root / Path(relative)).stat().st_size,
            "sha256": digest,
        }
        for relative, digest in sorted(hashes.items())
    ]
    return {
        "app_version": str(app_version),
        "build_id": build_id(exe_sha256, digest),
        "python_version": python_version or platform.python_version(),
        "pyinstaller_version": str(pyinstaller_version),
        "pyside6_version": str(pyside6_version),
        "shiboken6_version": str(shiboken6_version),
        "qt_version": str(qt_version),
        "exe_sha256": exe_sha256,
        "runtime_hash": digest,
        "build_timestamp": build_timestamp,
        "files": hashes,
        # ``files`` is retained for compatibility with existing package
        # validators; ``critical_files`` is the explicit launcher contract.
        "critical_files": critical_files,
    }


def write_manifest(root: Path, payload: dict[str, Any]) -> Path:
    path = root / MANIFEST_NAME
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def load_manifest(root: Path) -> dict[str, Any]:
    path = root / MANIFEST_NAME
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict):
        raise ValueError("runtime manifest must be an object")
    return payload


def validate_runtime(root: Path | None = None) -> tuple[bool, str]:
    """Validate the executable and all Qt identity files before GUI import."""
    runtime_root = Path(root or Path(sys.executable).resolve().parent)
    try:
        manifest = load_manifest(runtime_root)
        expected_files = manifest.get("files")
        if not isinstance(expected_files, dict):
            raise ValueError("runtime manifest has no file hashes")
        actual_files = runtime_file_hashes(runtime_root)
        for relative, expected in expected_files.items():
            if relative in actual_files and str(expected).upper() != actual_files[relative]:
                raise ValueError(f"runtime hash mismatch: {relative}")
        critical_files = manifest.get("critical_files", [])
        if critical_files:
            if not isinstance(critical_files, list):
                raise ValueError("runtime manifest critical_files must be a list")
            for item in critical_files:
                if not isinstance(item, dict):
                    raise ValueError("runtime manifest critical file entry is invalid")
                relative = _normal_key(str(item.get("relative_path", "")))
                path = runtime_root / Path(relative)
                if not path.is_file():
                    raise FileNotFoundError(relative)
                if int(item.get("size", -1)) != path.stat().st_size:
                    raise ValueError(f"critical file size mismatch: {relative}")
                if str(item.get("sha256", "")).upper() != sha256_file(path):
                    raise ValueError(f"critical file hash mismatch: {relative}")
        actual_runtime_hash = runtime_hash(actual_files)
        actual_exe_hash = actual_files["无忧28.exe"]
        if str(manifest.get("exe_sha256", "")).upper() != actual_exe_hash:
            raise ValueError("executable hash mismatch")
        if str(manifest.get("runtime_hash", "")).upper() != actual_runtime_hash:
            raise ValueError("runtime hash mismatch")
        expected_id = build_id(actual_exe_hash, actual_runtime_hash)
        if str(manifest.get("build_id", "")).upper() != expected_id:
            raise ValueError("RUNTIME_VERSION_MISMATCH")
        return True, expected_id
    except Exception as exc:
        return False, str(exc)


__all__ = [
    "KEY_FILES",
    "MANIFEST_NAME",
    "build_id",
    "create_manifest",
    "load_manifest",
    "runtime_file_hashes",
    "runtime_hash",
    "sha256_file",
    "validate_runtime",
    "write_manifest",
]
