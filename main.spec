# -*- mode: python ; coding: utf-8 -*-
# One-file SyncWork.exe:  .\.venv\Scripts\pyinstaller.exe main.spec   (writes dist\SyncWork.exe)
# Keep it one file: the update (syncwork/updater.py) replaces just this exe. The exe's Windows version resource is
# written from syncwork/__init__.py, so an update can read a new exe's version without running it.
import os
import re

with open(os.path.join(SPECPATH, 'syncwork', '__init__.py'), encoding='utf-8') as source:
    VERSION = re.search(r'''^__version__\s*=\s*['"]([^'"]+)['"]''', source.read(), re.M).group(1)
NUMBERS = tuple((list(map(int, VERSION.split('.'))) + [0, 0, 0, 0])[:4])
VERSION_FILE = os.path.join(SPECPATH, 'build', 'version_info.txt')
os.makedirs(os.path.dirname(VERSION_FILE), exist_ok=True)
with open(VERSION_FILE, 'w', encoding='utf-8') as out:
    out.write(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={NUMBERS}, prodvers={NUMBERS}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('FileDescription', 'SyncWork'), StringStruct('FileVersion', '{VERSION}'),
      StringStruct('InternalName', 'SyncWork'), StringStruct('OriginalFilename', 'SyncWork.exe'),
      StringStruct('ProductName', 'SyncWork'), StringStruct('ProductVersion', '{VERSION}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""")


a = Analysis(
    ['SyncWork.py'],
    pathex=[],
    binaries=[],
    datas=[   # read from files at run time: the logos/icons and the user guide with its pictures
        (os.path.join(SPECPATH, 'syncwork', 'assets'), os.path.join('syncwork', 'assets')),
        (os.path.join(SPECPATH, 'syncwork', 'manual'), os.path.join('syncwork', 'manual')),
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='SyncWork',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=VERSION_FILE,
    icon=[os.path.join(SPECPATH, 'syncwork', 'assets', 'logo.ico')],   # made by logo/make_logo.py
)
