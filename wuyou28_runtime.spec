# -*- mode: python ; coding: utf-8 -*-
import json
from pathlib import Path
import re

ROOT = Path(SPECPATH)
VERSION_FILE = ROOT / 'resources' / 'version.json'
VERSION_PAYLOAD = json.loads(VERSION_FILE.read_text(encoding='utf-8-sig'))
VERSION = str(VERSION_PAYLOAD.get('version', '')).strip()
VERSION_MATCH = re.fullmatch(r'(\d+)\.(\d+)\.(\d+)', VERSION)
if VERSION_MATCH is None:
    raise ValueError(f'Invalid release version in {VERSION_FILE}: {VERSION!r}')
VERSION_PARTS = tuple(int(value) for value in VERSION_MATCH.groups()) + (0,)
VERSION_INFO = ROOT / 'build' / 'generated_version_info.txt'
VERSION_INFO.parent.mkdir(parents=True, exist_ok=True)
VERSION_INFO.write_text(
    f"""VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={VERSION_PARTS}, prodvers={VERSION_PARTS}, mask=0x3f,
    flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)
  ),
  kids=[StringFileInfo([StringTable('080404b0', [
    StringStruct('CompanyName', '无忧28'),
    StringStruct('FileDescription', '无忧28桌面应用'),
    StringStruct('FileVersion', '{VERSION}'),
    StringStruct('InternalName', 'wuyou28'),
    StringStruct('OriginalFilename', '无忧28.exe'),
    StringStruct('ProductName', '无忧28'),
    StringStruct('ProductVersion', '{VERSION}')
  ])]), VarFileInfo([VarStruct('Translation', [2052, 1200])])]
)
""",
    encoding='utf-8',
)

a = Analysis(
    ['main.py'],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[
        (str(ROOT / 'resources'), 'resources'),
        (str(ROOT / 'resources' / 'vip100_canonical'), 'vip100_canonical'),
    ],
    hiddenimports=['app.runtime_manifest', 'app.package_self_test'],
    hookspath=[], hooksconfig={},
    runtime_hooks=[str(ROOT / 'packaging' / 'qt_runtime_hook.py')],
    excludes=[], noarchive=False, optimize=0,
)
pyz = PYZ(a.pure)
api_set_binaries = [
    entry for entry in a.binaries
    if Path(entry[0]).name.lower().startswith(('api-ms-win-', 'ext-ms-win-'))
]
(ROOT / 'build' / 'generated_api_set_binaries.json').write_text(
    json.dumps(
        [{'destination': entry[0], 'source': entry[1]} for entry in api_set_binaries],
        ensure_ascii=False,
        indent=2,
    ),
    encoding='utf-8',
)
collect_binaries = [
    entry for entry in a.binaries
    if not Path(entry[0]).name.lower().startswith(('api-ms-win-', 'ext-ms-win-'))
    and entry[0].lower() not in {
        'ucrtbase.dll', 'icuuc.dll', 'icudt78.dll',
        'vcruntime140.dll', 'vcruntime140_1.dll',
        'pyside6\\msvcp140.dll', 'pyside6\\msvcp140_1.dll',
        'pyside6\\msvcp140_2.dll', 'pyside6\\vcruntime140.dll',
        'pyside6\\vcruntime140_1.dll',
        'shiboken6\\msvcp140.dll', 'shiboken6\\vcruntime140.dll',
        'shiboken6\\vcruntime140_1.dll',
    }
]
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name='无忧28',
    icon=str(ROOT / 'resources' / 'app_icon.ico'), version=str(VERSION_INFO),
    debug=False, bootloader_ignore_signals=False, strip=False, upx=True,
    console=False, disable_windowed_traceback=False, argv_emulation=False,
    target_arch=None, codesign_identity=None, entitlements_file=None,
)
coll = COLLECT(
    exe, collect_binaries, a.datas, strip=False, upx=True, upx_exclude=[],
    name='无忧28',
)
