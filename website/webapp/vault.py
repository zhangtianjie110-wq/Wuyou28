"""Server-side credential storage. Keys never enter browser responses."""
from __future__ import annotations
import ctypes
import hashlib
import json
import os
from pathlib import Path

from app.secure_store import validate_yu28_api_key

TARGET = 'Wuyou28Web/YU28ApiKey'


class KeyVault:
    def __init__(self, root, user_id=None):
        self.path = Path(root) / 'rain-api-key'
        self.scoped = user_id is not None
        self.target = TARGET if user_id is None else TARGET+'/users/'+hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest()[:24]

    def load(self):
        value = '' if self.scoped else os.environ.get('YU28_API_KEY', '').strip()
        if value:
            return validate_yu28_api_key(value)
        if os.name == 'nt':
            from app.secure_store import _load_credential, load_yu28_api_key
            return _load_credential(self.target) or ('' if self.scoped else load_yu28_api_key())
        return validate_yu28_api_key(self.path.read_text().strip()) if self.path.exists() else ''

    def save(self, value):
        key = validate_yu28_api_key(value)
        if not self.scoped and os.environ.get('YU28_API_KEY'):
            raise ValueError('当前密钥由服务器环境变量设置，请在服务器上更换')
        if os.name == 'nt':
            from app.secure_store import _Credential, _api, SecureStoreError
            encoded = key.encode('utf-16-le')
            blob = (ctypes.c_ubyte * len(encoded)).from_buffer_copy(encoded)
            credential = _Credential()
            credential.Type, credential.TargetName, credential.Persist = 1, self.target, 2
            credential.CredentialBlobSize = len(encoded)
            credential.CredentialBlob = ctypes.cast(blob, ctypes.POINTER(ctypes.c_ubyte))
            credential.UserName = 'YU28'
            if not _api().CredWriteW(ctypes.byref(credential), 0):
                raise SecureStoreError('保存网站密钥失败')
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, 'w') as stream:
                stream.write(key)
            self.path.chmod(0o600)


class MemoryVault:
    """Explicitly injected test credential store; never selected in production."""
    def __init__(self, value=''):
        self.value = value
    def load(self):
        return self.value
    def save(self, value):
        self.value = validate_yu28_api_key(value)


class TelegramVault:
    """Website-only Telegram credentials, scoped to one private workspace."""
    def __init__(self, root):
        self.path = Path(root) / 'telegram-credentials.json'
        self.protected_path = Path(root) / 'telegram-credentials.dpapi'
        self.target = 'Wuyou28Web/Telegram/'+hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest()[:32]

    def load(self):
        if os.name == 'nt':
            if self.protected_path.exists():
                from .protected_credentials import load
                return json.loads(load(self.protected_path,self.target).decode('utf-8'))
            from app.secure_store import _Credential, _api, SecureStoreError
            pointer = ctypes.POINTER(_Credential)()
            api = _api()
            if not api.CredReadW(self.target, 1, 0, ctypes.byref(pointer)):
                if ctypes.get_last_error() == 1168:
                    return {}
                raise SecureStoreError('读取 Telegram 登录凭据失败')
            try:
                credential = pointer.contents
                raw = ctypes.string_at(credential.CredentialBlob, credential.CredentialBlobSize).decode('utf-16-le')
            finally:
                api.CredFree(pointer)
        else:
            raw = self.path.read_text(encoding='utf-8') if self.path.exists() else ''
        return json.loads(raw) if raw else {}

    def save(self, value):
        raw = json.dumps(value)
        if os.name == 'nt':
            from app.secure_store import SecureStoreError
            if len(raw.encode('utf-16-le'))>2560:
                raise SecureStoreError('Telegram 登录凭据过长，无法保存')
            if self.protected_path.exists():
                from .protected_credentials import save
                save(self.protected_path,raw.encode('utf-8'),self.target)
                return
            from app.secure_store import _Credential, _api, SecureStoreError
            encoded = raw.encode('utf-16-le')
            blob = (ctypes.c_ubyte * len(encoded)).from_buffer_copy(encoded)
            credential = _Credential()
            credential.Type, credential.TargetName, credential.Persist = 1, self.target, 2
            credential.CredentialBlobSize = len(encoded)
            credential.CredentialBlob = ctypes.cast(blob, ctypes.POINTER(ctypes.c_ubyte))
            credential.UserName = 'Telegram'
            if not _api().CredWriteW(ctypes.byref(credential), 0):
                error=ctypes.get_last_error()
                if error==8:
                    from .protected_credentials import save
                    save(self.protected_path,raw.encode('utf-8'),self.target)
                    return
                raise SecureStoreError('保存 Telegram 登录凭据失败（'+str(error)+'）')
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                stream.write(raw)
            self.path.chmod(0o600)
