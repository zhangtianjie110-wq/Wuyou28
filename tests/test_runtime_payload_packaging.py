from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
import sys
import zipfile

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "packaging"))
from runtime_payload_files import (  # noqa: E402
    collect_payload_files,
    filesystem_path,
    manifest_entries,
    verify_payload_tree,
    verify_payload_zip,
    write_payload_zip,
)


_VALID_FILES = {
    "_internal/resources/vip100_canonical/VIP100LocalEngine/vip100_local_engine/evaluator.py": b"evaluator",
    "_internal/vip100_canonical/versions/VIP100_v2/algorithms.json": b"[]",
    "_internal/PySide6/Qt6Core.dll": b"qt-core",
    "_internal/resources/valid.pyc.data": b"not-bytecode-cache",
}
_CACHE_FILES = {
    "_internal/resources/vip100_canonical/VIP100LocalEngine/vip100_local_engine/__pycache__/evaluator.cpython-312.pyc": b"cache-312",
    "_internal/resources/vip100_canonical/VIP100LocalEngine/vip100_local_engine/__pycache__/evaluator.cpython-314.pyc": b"cache-314",
    "_internal/vip100_canonical/VIP100LocalEngine/vip100_local_engine/__pycache__/evaluator.cpython-312.pyc": b"cache-312",
    "_internal/vip100_canonical/VIP100LocalEngine/vip100_local_engine/__pycache__/evaluator.cpython-314.pyc": b"cache-314",
    "_internal/resources/standalone.pyc": b"cache",
}


def _write(root: Path, relative: str, content: bytes) -> None:
    target = filesystem_path(root / relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)


def _populate(root: Path) -> None:
    filesystem_path(root).mkdir(parents=True, exist_ok=True)
    for relative, content in {**_VALID_FILES, **_CACHE_FILES}.items():
        _write(root, relative, content)


def _file_map(root: Path) -> dict[str, tuple[int, str]]:
    return {
        item.relative_path: (item.size, item.sha256)
        for item in collect_payload_files(root)
    }


def test_short_and_long_roots_apply_identical_cache_filter(tmp_path: Path) -> None:
    short_root = tmp_path / "short"
    long_root = tmp_path / ("long-" + "a" * 90) / ("b" * 90) / ("c" * 90)
    _populate(short_root)
    _populate(long_root)
    try:
        short_files = _file_map(short_root)
        long_files = _file_map(long_root)
        assert len(str(long_root.absolute())) > 260
        assert short_files == long_files
        assert set(short_files) == set(_VALID_FILES)
        assert all("__pycache__" not in path for path in short_files)
        assert all(not path.endswith((".pyc", ".pyo")) for path in short_files)
    finally:
        shutil.rmtree(filesystem_path(long_root))


def test_zip_and_manifest_use_the_same_complete_file_set(tmp_path: Path) -> None:
    root = tmp_path / "runtime"
    archive = tmp_path / "runtime.zip"
    _populate(root)
    files = collect_payload_files(root)
    expected = manifest_entries(files)
    write_payload_zip(archive, files)

    assert verify_payload_tree(root, expected) == []
    assert verify_payload_zip(archive, expected) == []
    with zipfile.ZipFile(archive) as bundle:
        names = {item.filename for item in bundle.infolist() if not item.is_dir()}
    assert names == {item["relative_path"] for item in expected}
    assert names == set(_VALID_FILES)


@pytest.mark.parametrize(
    "mutation, expected_error",
    [
        ("extra", "whitelist violation"),
        ("missing", "missing"),
        ("hash", "sha256 mismatch"),
    ],
)
def test_tree_rejects_extra_missing_and_hash_mismatch(
    tmp_path: Path, mutation: str, expected_error: str
) -> None:
    root = tmp_path / mutation
    _populate(root)
    expected = manifest_entries(collect_payload_files(root))
    target = next(iter(_VALID_FILES))
    if mutation == "extra":
        _write(root, "_internal/resources/unlisted.txt", b"extra")
    elif mutation == "missing":
        filesystem_path(root / target).unlink()
    else:
        original = filesystem_path(root / target).read_bytes()
        filesystem_path(root / target).write_bytes(b"X" * len(original))

    errors = verify_payload_tree(root, expected)
    assert any(expected_error in error for error in errors)


@pytest.mark.parametrize(
    "mutation, expected_error",
    [
        ("extra", "whitelist violation"),
        ("missing", "missing ZIP entry"),
        ("hash", "sha256 mismatch"),
    ],
)
def test_zip_rejects_extra_missing_and_hash_mismatch(
    tmp_path: Path, mutation: str, expected_error: str
) -> None:
    expected_content = {"engine.py": b"engine", "config.json": b"{}"}
    expected = [
        {
            "relative_path": name,
            "size": len(content),
            "sha256": hashlib.sha256(content).hexdigest().upper(),
        }
        for name, content in expected_content.items()
    ]
    archive = tmp_path / f"{mutation}.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for name, content in expected_content.items():
            if mutation == "missing" and name == "engine.py":
                continue
            if mutation == "hash" and name == "engine.py":
                content = b"ENGINE"
            bundle.writestr(name, content)
        if mutation == "extra":
            bundle.writestr("extra.txt", b"extra")

    errors = verify_payload_zip(archive, expected)
    assert any(expected_error in error for error in errors)
