# -*- mode: python ; coding: utf-8 -*-
# Build:  pyinstaller TwitchGameChanger.spec
# Output: dist\TwitchGameChanger\TwitchGameChanger.exe  (+ its _internal folder)
#
# Folder build ("onedir") instead of one big exe: starts faster (nothing is unpacked
# to %TEMP% on every launch) and antivirus tools flag it far less often.
# The installer packs the whole folder, so users never see the difference.
import re

# Version comes from the app itself - one place to change it.
with open('TwitchGameChanger.py', encoding='utf-8') as f:
    src = f.read()
APP_VERSION = re.search(r'^APP_VERSION = "([^"]+)"', src, re.M).group(1)
if not (re.search(r'^KICK_CLIENT_ID = "\w', src, re.M) and re.search(r'^KICK_RELAY = "https://', src, re.M)):
    raise SystemExit('Set KICK_CLIENT_ID and KICK_RELAY in TwitchGameChanger.py first (see relay/worker.mjs)')
v = tuple(int(x) for x in (APP_VERSION.split('.') + ['0', '0', '0'])[:4])

import sys
version_info = None  # Windows file details (Properties > Details); only buildable on Windows
if sys.platform == 'win32':
    from PyInstaller.utils.win32.versioninfo import (VSVersionInfo, FixedFileInfo, StringFileInfo,
                                                      StringTable, StringStruct, VarFileInfo, VarStruct)
    version_info = VSVersionInfo(
        ffi=FixedFileInfo(filevers=v, prodvers=v, mask=0x3f, flags=0x0, OS=0x40004,
                          fileType=0x1, subtype=0x0, date=(0, 0)),
        kids=[
            StringFileInfo([StringTable('040904B0', [
                StringStruct('CompanyName', 'M84T1'),
                StringStruct('FileDescription', 'GameCue'),
                StringStruct('FileVersion', APP_VERSION),
                StringStruct('InternalName', 'TwitchGameChanger'),
                StringStruct('LegalCopyright', 'MIT License'),
                StringStruct('OriginalFilename', 'TwitchGameChanger.exe'),
                StringStruct('ProductName', 'GameCue'),
                StringStruct('ProductVersion', APP_VERSION)])]),
            VarFileInfo([VarStruct('Translation', [1033, 1200])]),
        ])

a = Analysis(
    ['TwitchGameChanger.py'],
    pathex=[],
    binaries=[],
    datas=[('Gamecue.ico', '.')],
    hiddenimports=['icons'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # trim modules the app never uses -> smaller download, faster start
    excludes=['unittest', 'pydoc', 'doctest', 'test', 'lib2to3', 'sqlite3', 'asyncio',
              'multiprocessing', 'xmlrpc', 'pdb', 'tkinter.tix', 'turtle', 'turtledemo',
              'idlelib', 'distutils', 'setuptools', 'pkg_resources',
              # never needed by the app (cryptography is only tried for old 1.x sign-ins):
              'PIL', 'cryptography', 'cffi', 'numpy'],
    noarchive=False,
    optimize=2,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='TwitchGameChanger',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,            # UPX-packed exes trigger antivirus false alarms
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['Gamecue.ico'],
    version=version_info,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name='TwitchGameChanger',
)
