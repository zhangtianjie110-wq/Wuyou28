from __future__ import annotations

from unittest.mock import patch

from app import secure_store


def test_migrate_legacy_credential_uses_current_save_path():
    reads = {
        secure_store.TARGET_NAME: "",
        secure_store.LEGACY_TARGET_NAME: "yu28_0123456789abcdef",
    }

    def save(value: str) -> None:
        reads[secure_store.TARGET_NAME] = value

    with (
        patch("app.secure_store._load_credential", side_effect=lambda target: reads[target]),
        patch("app.secure_store.save_yu28_api_key", side_effect=save) as save_key,
    ):
        assert secure_store.migrate_legacy_yu28_api_key() is True

    save_key.assert_called_once_with("yu28_0123456789abcdef")


def test_migration_does_not_overwrite_current_credential():
    with (
        patch("app.secure_store.load_yu28_api_key", return_value="yu28_aaaaaaaaaaaaaaaa"),
        patch("app.secure_store._load_credential") as load_legacy,
        patch("app.secure_store.save_yu28_api_key") as save_key,
    ):
        assert secure_store.migrate_legacy_yu28_api_key() is False

    load_legacy.assert_not_called()
    save_key.assert_not_called()


def test_missing_legacy_credential_is_a_noop():
    with (
        patch("app.secure_store.load_yu28_api_key", return_value=""),
        patch("app.secure_store._load_credential", return_value=""),
        patch("app.secure_store.save_yu28_api_key") as save_key,
    ):
        assert secure_store.migrate_legacy_yu28_api_key() is False

    save_key.assert_not_called()
