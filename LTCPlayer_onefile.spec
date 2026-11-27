# -*- mode: python ; coding: utf-8 -*-
# 单文件（onefile）打包配置：产出单个 LTCPlayer.exe，无 _internal 文件夹。
from PyInstaller.utils.hooks import collect_data_files

datas = []
datas += collect_data_files('sounddevice')
datas += collect_data_files('soundfile')
datas += [('resources/app.ico', 'resources')]


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=['soundfile', 'aalink'],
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
    a.zipfiles,
    a.datas,
    [],
    name='LTCPlayer',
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
    icon='resources/app.ico',
)
