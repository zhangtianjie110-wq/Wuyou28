import hashlib
import importlib.util
import json
from pathlib import Path

import pytest


_MODULE_PATH = Path(__file__).parents[1] / "packaging" / "verify_external_engine_manifest.py"
_SPEC = importlib.util.spec_from_file_location("wuyou28_external_engine_manifest", _MODULE_PATH)
assert _SPEC and _SPEC.loader
_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)
load_manifest = _MODULE.load_manifest
normalize_relative_path = _MODULE.normalize_relative_path
sha256_file = _MODULE.sha256_file
verify_staging_tree = _MODULE.verify_staging_tree


def _manifest_for(root: Path, entries: dict[str, bytes], *, prerequisites=None):
    for relative, content in entries.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    return {
        "schema": 1,
        "entries": [
            {
                "path": relative,
                "size": len(content),
                "sha256": hashlib.sha256(content).hexdigest().upper(),
                "purpose": "isolated test input",
                "delivery_class": "required_source",
            }
            for relative, content in entries.items()
        ],
        "external_prerequisites": prerequisites or [],
        "excluded_patterns": ["**/*.db", "**/*.db-wal", "**/*.db-shm", "**/logs/**", "**/*credential*"],
    }


def test_matching_payload_passes_and_external_prerequisite_is_metadata_only(tmp_path):
    manifest = _manifest_for(
        tmp_path,
        {"pkg/engine.py": b"engine", "config.json": b"{}"},
        prerequisites=[{"id": "secure_store", "path": "C:/external/secure_store.py", "included_in_runtime": False}],
    )
    report = verify_staging_tree(tmp_path, manifest)
    assert report["ok"] is True
    assert sorted(report["verified"]) == ["config.json", "pkg/engine.py"]


@pytest.mark.parametrize(
    "mutator, expected",
    [
        (lambda root: (root / "pkg/engine.py").unlink(), "missing or non-regular entry"),
        (lambda root: (root / "pkg/engine.py").write_bytes(b"changed"), "sha256 mismatch"),
        (lambda root: (root / "pkg/engine.py").write_bytes(b"x"), "size mismatch"),
    ],
)
def test_missing_hash_or_size_mismatch_fails(tmp_path, mutator, expected):
    manifest = _manifest_for(tmp_path, {"pkg/engine.py": b"engine"})
    mutator(tmp_path)
    report = verify_staging_tree(tmp_path, manifest)
    assert report["ok"] is False
    assert any(expected in error for error in report["errors"])


def test_whitelist_and_excluded_production_files_fail(tmp_path):
    manifest = _manifest_for(tmp_path, {"pkg/engine.py": b"engine"})
    (tmp_path / "data.db").write_bytes(b"not production data")
    report = verify_staging_tree(tmp_path, manifest)
    assert report["ok"] is False
    assert any("whitelist violation" in error for error in report["errors"])


@pytest.mark.parametrize("value", ["../escape.py", "/absolute.py", "C:/absolute.py", "pkg/../escape.py", "pkg//engine.py"])
def test_path_boundaries_reject_traversal_and_absolute_paths(value):
    with pytest.raises(ValueError):
        normalize_relative_path(value)


def test_duplicate_paths_rejected(tmp_path):
    content = b"x"
    manifest = _manifest_for(tmp_path, {"engine.py": content})
    manifest["entries"].append(dict(manifest["entries"][0]))
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        load_manifest(manifest_path)


def test_runtime_data_is_not_accepted_as_payload(tmp_path):
    manifest = _manifest_for(tmp_path, {"engine.py": b"x"})
    data_root = tmp_path / "data"
    data_root.mkdir()
    (data_root / "state.json").write_text("{}", encoding="utf-8")
    report = verify_staging_tree(tmp_path, manifest)
    assert report["ok"] is False
    assert any("whitelist violation: data/state.json" in error for error in report["errors"])


def test_error_output_does_not_include_file_contents(tmp_path):
    secret = b"synthetic-secret-that-must-not-appear"
    manifest = _manifest_for(tmp_path, {"engine.py": b"expected"})
    (tmp_path / "engine.py").write_bytes(secret)
    report = verify_staging_tree(tmp_path, manifest)
    rendered = " ".join(report["errors"])
    assert secret.decode() not in rendered
    assert sha256_file(tmp_path / "engine.py") not in rendered
