"""Shared file selection and verification for immutable Runtime payloads."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import shutil
from typing import Iterable
import zipfile


_CACHE_DIRECTORIES = {"__pycache__"}
_CACHE_SUFFIXES = {".pyc", ".pyo"}


@dataclass(frozen=True)
class PayloadFile:
    relative_path: str
    source_path: Path
    size: int
    sha256: str

    def manifest_entry(self) -> dict[str, object]:
        return {
            "relative_path": self.relative_path,
            "size": self.size,
            "sha256": self.sha256,
        }


def filesystem_path(path: Path) -> Path:
    """Return an I/O path that supports long Windows paths."""

    absolute = os.path.abspath(os.fspath(path))
    if os.name != "nt" or absolute.startswith("\\\\?\\"):
        return Path(absolute)
    if absolute.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + absolute.lstrip("\\"))
    return Path("\\\\?\\" + absolute)


def excluded_cache_path(relative: Path) -> bool:
    parts = {part.casefold() for part in relative.parts[:-1]}
    return bool(parts & _CACHE_DIRECTORIES) or relative.suffix.casefold() in _CACHE_SUFFIXES


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest().upper()


def collect_payload_files(root: Path) -> list[PayloadFile]:
    """Collect release files by paths relative to ``root``.

    The absolute path is used only through the Windows extended-path form for
    filesystem I/O. Selection and archive names always use relative paths.
    """

    root = filesystem_path(root)
    if not root.is_dir() or root.is_symlink():
        raise ValueError(f"payload root is not a regular directory: {root}")

    files: list[PayloadFile] = []
    for current_value, directories, filenames in os.walk(root, followlinks=False):
        current = Path(current_value)
        relative_directory = current.relative_to(root)

        retained_directories: list[str] = []
        for name in sorted(directories):
            relative = relative_directory / name
            if excluded_cache_path(relative / "placeholder"):
                continue
            source = current / name
            if source.is_symlink():
                raise ValueError(f"payload contains a directory symlink: {relative.as_posix()}")
            retained_directories.append(name)
        directories[:] = retained_directories

        for name in sorted(filenames):
            relative = relative_directory / name
            if excluded_cache_path(relative):
                continue
            source = current / name
            if source.is_symlink() or not source.is_file():
                raise ValueError(f"payload entry is not a regular file: {relative.as_posix()}")
            files.append(
                PayloadFile(
                    relative_path=relative.as_posix(),
                    source_path=source,
                    size=source.stat().st_size,
                    sha256=sha256_file(source),
                )
            )
    return sorted(files, key=lambda item: item.relative_path)


def manifest_entries(files: Iterable[PayloadFile]) -> list[dict[str, object]]:
    return [item.manifest_entry() for item in files]


def copy_payload_tree(source: Path, destination: Path) -> list[PayloadFile]:
    files = collect_payload_files(source)
    destination = filesystem_path(destination)
    if destination.exists() and any(destination.iterdir()):
        raise FileExistsError(f"payload destination is not empty: {destination}")
    destination.mkdir(parents=True, exist_ok=True)
    for item in files:
        target = destination / Path(item.relative_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(item.source_path, target)
    return files


def write_payload_zip(destination: Path, files: Iterable[PayloadFile]) -> None:
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(
        destination,
        "x",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=9,
    ) as archive:
        for item in files:
            archive.write(item.source_path, item.relative_path)


def verify_payload_tree(root: Path, expected: list[dict[str, object]]) -> list[str]:
    errors: list[str] = []
    wanted = {str(item["relative_path"]): item for item in expected}
    actual = {item.relative_path: item for item in collect_payload_files(root)}
    for relative, item in wanted.items():
        current = actual.get(relative)
        if current is None:
            errors.append(f"missing: {relative}")
            continue
        if current.size != int(item["size"]):
            errors.append(f"size mismatch: {relative}")
        if current.sha256 != str(item["sha256"]).upper():
            errors.append(f"sha256 mismatch: {relative}")
    for relative in sorted(set(actual) - set(wanted)):
        errors.append(f"whitelist violation: {relative}")
    return errors


def verify_payload_zip(path: Path, expected: list[dict[str, object]]) -> list[str]:
    errors: list[str] = []
    wanted = {str(item["relative_path"]): item for item in expected}
    with zipfile.ZipFile(path) as archive:
        names: list[str] = []
        for info in archive.infolist():
            if info.is_dir():
                continue
            relative = info.filename
            names.append(relative)
            item = wanted.get(relative)
            if item is None:
                errors.append(f"whitelist violation: {relative}")
                continue
            digest = hashlib.sha256()
            with archive.open(info) as handle:
                for block in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(block)
            if info.file_size != int(item["size"]):
                errors.append(f"size mismatch: {relative}")
            if digest.hexdigest().upper() != str(item["sha256"]).upper():
                errors.append(f"sha256 mismatch: {relative}")
        if len(names) != len(set(names)):
            errors.append("duplicate ZIP path")
        for relative in sorted(set(wanted) - set(names)):
            errors.append(f"missing ZIP entry: {relative}")
    return errors


__all__ = [
    "PayloadFile",
    "collect_payload_files",
    "copy_payload_tree",
    "excluded_cache_path",
    "filesystem_path",
    "manifest_entries",
    "sha256_file",
    "verify_payload_tree",
    "verify_payload_zip",
    "write_payload_zip",
]
