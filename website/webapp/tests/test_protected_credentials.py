"""Actual Windows DPAPI and synthetic native-store errors; no real credentials."""
import ctypes
import os
from types import SimpleNamespace

import pytest

from app.secure_store import SecureStoreError
from webapp.vault import TelegramVault
from webapp import protected_credentials

pytestmark=pytest.mark.skipif(os.name!='nt',reason='Windows DPAPI')
VALUE={'api_id':12345,'api_hash':'a'*32,'session':'synthetic-secret-session'}


def native_error(monkeypatch,code):
    def write(*_):ctypes.set_last_error(code);return False
    monkeypatch.setattr('app.secure_store._api',lambda:SimpleNamespace(CredWriteW=write))


def test_full_native_store_uses_user_and_directory_bound_encrypted_file(tmp_path,monkeypatch):
    native_error(monkeypatch,8)
    first=TelegramVault(tmp_path/'one');first.save(VALUE)
    assert TelegramVault(tmp_path/'one').load()==VALUE
    raw=first.protected_path.read_bytes()
    assert VALUE['session'].encode() not in raw and VALUE['session'].encode('utf-16-le') not in raw
    assert not first.path.exists()
    second=TelegramVault(tmp_path/'two');second.protected_path.parent.mkdir()
    second.protected_path.write_bytes(raw)
    with pytest.raises(SecureStoreError):second.load()
    first.protected_path.write_bytes(raw[:20]+b'corrupt'+raw[27:])
    with pytest.raises(SecureStoreError):first.load()


def test_updates_and_revocation_do_not_fall_back_to_stale_native_session(tmp_path,monkeypatch):
    native_error(monkeypatch,8)
    vault=TelegramVault(tmp_path);vault.save(VALUE)
    monkeypatch.setattr('app.secure_store._api',lambda:pytest.fail('Protected scope must not read stale native state'))
    vault.save({'api_id':12345,'api_hash':'a'*32})
    assert 'session' not in TelegramVault(tmp_path).load()


def test_other_native_errors_do_not_create_fallback(tmp_path,monkeypatch):
    native_error(monkeypatch,5)
    vault=TelegramVault(tmp_path)
    with pytest.raises(SecureStoreError,match='5'):vault.save(VALUE)
    assert not vault.protected_path.exists() and not vault.path.exists()


def test_oversized_update_preserves_existing_protected_session(tmp_path,monkeypatch):
    native_error(monkeypatch,8)
    vault=TelegramVault(tmp_path);vault.save(VALUE)
    previous=vault.protected_path.read_bytes()
    with pytest.raises(SecureStoreError,match='过长'):
        vault.save({'session':'x'*2561})
    assert vault.protected_path.read_bytes()==previous
    assert vault.load()==VALUE


def test_failed_permission_setup_preserves_previous_ciphertext(tmp_path,monkeypatch):
    native_error(monkeypatch,8)
    vault=TelegramVault(tmp_path);vault.save(VALUE)
    previous=vault.protected_path.read_bytes()
    def fail(*_):raise SecureStoreError('permission setup failed')
    monkeypatch.setattr(protected_credentials,'restrict',fail)
    with pytest.raises(SecureStoreError,match='permission'):vault.save({'session':'replacement'})
    assert vault.protected_path.read_bytes()==previous
    assert vault.load()==VALUE
    assert list(tmp_path.glob('.telegram-protected-*'))==[]
