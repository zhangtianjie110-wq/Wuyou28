"""User-bound Windows DPAPI files when the native credential store is full."""
import ctypes
from ctypes import wintypes
import hashlib
import os
from pathlib import Path
import tempfile

from app.secure_store import SecureStoreError


class Blob(ctypes.Structure):
    _fields_=[('size',wintypes.DWORD),('data',ctypes.c_void_p)]


def crypt(raw, scope, *, decrypt=False):
    if os.name!='nt':raise SecureStoreError('加密凭据仅支持 Windows')
    library=ctypes.WinDLL('Crypt32',use_last_error=True)
    kernel=ctypes.WinDLL('Kernel32',use_last_error=True)
    kernel.LocalFree.argtypes=[ctypes.c_void_p];kernel.LocalFree.restype=ctypes.c_void_p
    buffer=ctypes.create_string_buffer(raw)
    entropy=ctypes.create_string_buffer(hashlib.sha256(scope.encode('utf-8')).digest())
    source=Blob(len(raw),ctypes.cast(buffer,ctypes.c_void_p))
    binding=Blob(32,ctypes.cast(entropy,ctypes.c_void_p));output=Blob()
    if decrypt:
        function=library.CryptUnprotectData
        function.argtypes=[ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(Blob)]
        description=None
    else:
        function=library.CryptProtectData
        function.argtypes=[ctypes.POINTER(Blob),wintypes.LPCWSTR,ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(Blob)]
        description='Wuyou28 website credentials'
    function.restype=wintypes.BOOL
    # UI forbidden; no LOCAL_MACHINE flag: only this Windows user's identity.
    if not function(ctypes.byref(source),description,ctypes.byref(binding),None,None,1,ctypes.byref(output)):
        raise SecureStoreError('Windows 加密凭据'+('读取' if decrypt else '保存')+'失败（'+str(ctypes.get_last_error())+'）')
    try:return ctypes.string_at(output.data,output.size)
    finally:kernel.LocalFree(output.data)


def restrict(path):
    api=ctypes.WinDLL('Advapi32',use_last_error=True)
    convert=api.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,ctypes.POINTER(ctypes.c_void_p),ctypes.c_void_p]
    convert.restype=wintypes.BOOL
    apply=api.SetFileSecurityW
    apply.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,ctypes.c_void_p];apply.restype=wintypes.BOOL
    descriptor=ctypes.c_void_p()
    # Protected DACL: file owner, administrators and SYSTEM only.
    if not convert('D:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;OW)',1,ctypes.byref(descriptor),None):
        raise SecureStoreError('无法设置加密凭据权限（'+str(ctypes.get_last_error())+'）')
    kernel=ctypes.WinDLL('Kernel32',use_last_error=True)
    kernel.LocalFree.argtypes=[ctypes.c_void_p];kernel.LocalFree.restype=ctypes.c_void_p
    try:
        if not apply(str(path),0x80000004,descriptor):
            raise SecureStoreError('无法限制加密凭据访问（'+str(ctypes.get_last_error())+'）')
    finally:kernel.LocalFree(descriptor)


def save(path, raw, scope):
    """Encrypt before any write; apply restrictive permissions before writing."""
    protected=crypt(raw,scope)
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix='.telegram-protected-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as stream:
            restrict(name)
            stream.write(protected);stream.flush();os.fsync(stream.fileno())
        os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)


def load(path, scope):
    return crypt(Path(path).read_bytes(),scope,decrypt=True)
