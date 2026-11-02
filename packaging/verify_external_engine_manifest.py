"""Validate a staged external VIP100 engine payload without reading production data.

The manifest describes only immutable delivery inputs. Runtime data and external
prerequisites (such as Windows Credential Manager) are intentionally validated
outside the payload tree.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import ntpath
import os
from pathlib import Path
from typing import Any


_SHA256_LENGTH = 64
_DELIVERY_CLASSES = {"required_source", "required_metadata", "optional_source", "optional_metadata"}


def sha256_file(path: Path, *, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def normalize_relative_path(value: str) -> str:
    """Return a safe manifest path or raise ValueError for an unsafe path."""

    if not isinstance(value, str) or not value.strip():
        raise ValueError("manifest path must be a non-empty string")
    candidate = value.replace("\\", "/")
    if candidate.startswith("/") or ntpath.splitdrive(candidate)[0]:
        raise ValueError(f"manifest path must be relative: {value!r}")
    parts = candidate.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError(f"manifest path contains unsafe segment: {value!r}")
    normalized = "/".join(parts)
    if normalized != candidate:
        raise ValueError(f"manifest path is not normalized: {value!r}")
    return normalized


def _validate_hash(value: Any, label: str) -> str:
    if not isinstance(value, str) or len(value) != _SHA256_LENGTH:
        raise ValueError(f"{label} must be a 64-character SHA256")
    try:
        int(value, 16)
    except ValueError as exc:
        raise ValueError(f"{label} is not hexadecimal") from exc
    return value.upper()


def validate_manifest_schema(manifest: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(manifest, dict):
        raise ValueError("manifest must be an object")
    if manifest.get("schema") != 1:
        raise ValueError("unsupported manifest schema")
    entries = manifest.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ValueError("manifest entries must be a non-empty list")

    seen: set[str] = set()
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ValueError(f"entry {index} must be an object")
        path = normalize_relative_path(entry.get("path"))
        if path in seen:
            raise ValueError(f"duplicate manifest path: {path}")
        seen.add(path)
        if not isinstance(entry.get("size"), int) or isinstance(entry["size"], bool) or entry["size"] < 0:
            raise ValueError(f"invalid size for {path}")
        _validate_hash(entry.get("sha256"), f"sha256 for {path}")
        if entry.get("delivery_class") not in _DELIVERY_CLASSES:
            raise ValueError(f"invalid delivery class for {path}")
        if not isinstance(entry.get("purpose"), str) or not entry["purpose"].strip():
            raise ValueError(f"missing purpose for {path}")

    for prerequisite in manifest.get("external_prerequisites", []):
        if not isinstance(prerequisite, dict):
            raise ValueError("external prerequisite must be an object")
        if not isinstance(prerequisite.get("id"), str) or not prerequisite["id"].strip():
            raise ValueError("external prerequisite id is required")
        if prerequisite.get("path") is not None and not isinstance(prerequisite["path"], str):
            raise ValueError("external prerequisite path must be text")
        if prerequisite.get("sha256") is not None:
            _validate_hash(prerequisite["sha256"], f"sha256 for prerequisite {prerequisite['id']}")

    if not isinstance(manifest.get("excluded_patterns", []), list):
        raise ValueError("excluded_patterns must be a list")
    return manifest


def load_manifest(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        manifest = json.load(handle)
    return validate_manifest_schema(manifest)


def _excluded(relative_path: str, patterns: list[str]) -> bool:
    for pattern in patterns:
        normalized = str(pattern).replace("\\", "/")
        if fnmatch.fnmatch(relative_path, normalized) or fnmatch.fnmatch(relative_path, normalized.removeprefix("**/")):
            return True
    return False


def _is_reparse_or_symlink(path: Path) -> bool:
    if path.is_symlink():
        return True
    try:
        attributes = getattr(path.stat(follow_symlinks=False), "st_file_attributes", 0)
    except OSError:
        return False
    return bool(attributes & 0x40000000)  # FILE_ATTRIBUTE_REPARSE_POINT


def verify_staging_tree(root: Path, manifest: dict[str, Any], *, allow_extra: bool = False) -> dict[str, Any]:
    """Verify a staged payload and return a JSON-safe report.

    Only regular files explicitly listed in ``entries`` are accepted. External
    prerequisites are metadata and are never required to be copied into staging.
    """

    manifest = validate_manifest_schema(manifest)
    root = Path(root)
    errors: list[str] = []
    entries = {normalize_relative_path(entry["path"]): entry for entry in manifest["entries"]}
    patterns = manifest.get("excluded_patterns", [])

    if not root.exists() or not root.is_dir() or _is_reparse_or_symlink(root):
        return {"ok": False, "errors": ["staging root is not a regular directory"], "verified": []}

    for relative_path, entry in entries.items():
        target = root.joinpath(*relative_path.split("/"))
        try:
            target.relative_to(root)
        except ValueError:
            errors.append(f"entry escapes staging root: {relative_path}")
            continue
        if _excluded(relative_path, patterns):
            errors.append(f"entry is excluded: {relative_path}")
            continue
        if not target.exists() or not target.is_file() or _is_reparse_or_symlink(target):
            errors.append(f"missing or non-regular entry: {relative_path}")
            continue
        actual_size = target.stat().st_size
        actual_hash = sha256_file(target)
        if actual_size != entry["size"]:
            errors.append(f"size mismatch: {relative_path}")
        if actual_hash != entry["sha256"].upper():
            errors.append(f"sha256 mismatch: {relative_path}")

    listed = set(entries)
    if not allow_extra:
        for current_root, directories, files in os.walk(root, followlinks=False):
            current = Path(current_root)
            for name in list(directories):
                target = current / name
                if _is_reparse_or_symlink(target):
                    errors.append(f"non-regular extra entry: {target.relative_to(root).as_posix()}")
                    directories.remove(name)
            for name in files:
                target = current / name
                if _is_reparse_or_symlink(target):
                    errors.append(f"non-regular extra entry: {target.relative_to(root).as_posix()}")
                    continue
                relative_path = target.relative_to(root).as_posix()
                if relative_path not in listed:
                    errors.append(f"whitelist violation: {relative_path}")

    verified = []
    for relative_path, entry in entries.items():
        target = root.joinpath(*relative_path.split("/"))
        if target.is_file() and not _is_reparse_or_symlink(target) and target.stat().st_size == entry["size"]:
            if sha256_file(target) == entry["sha256"].upper() and not _excluded(relative_path, patterns):
                verified.append(relative_path)
    return {"ok": not errors, "errors": errors, "verified": sorted(verified)}


__all__ = [
    "load_manifest",
    "normalize_relative_path",
    "sha256_file",
    "validate_manifest_schema",
    "verify_staging_tree",
]
