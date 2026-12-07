# -*- mode: python ; coding: utf-8 -*-
# EazySD 1.1: native window (pywebview) + web UI in ui/
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

block_cipher = None

datas = [('ui', 'ui')]
datas += collect_data_files('webview', subdir='js')     # pywebview's own JS (not bundled by its hook on macOS)

hiddenimports = [
    'webview', 'webview.platforms.cocoa', 'webview.http', 'bottle', 'proxy_tools',
    'objc', 'AppKit', 'Foundation', 'WebKit', 'Quartz', 'Security', 'UniformTypeIdentifiers',
    'PyObjCTools', 'PyObjCTools.AppHelper',
    'PIL', 'PIL.Image', 'PIL.ImageOps',
]
hiddenimports += collect_submodules('webview.platforms', filter=lambda n: n.endswith('cocoa'))

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['customtkinter', 'tkinter', 'PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'gi', 'clr', 'cefpython3'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='EazySD',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='EazySD',
)

app = BUNDLE(
    coll,
    name='EazySD.app',
    icon='AppIcon.icns',
    bundle_identifier='com.eazysd.app',
    info_plist={
        'NSHighResolutionCapable': True,
        'CFBundleShortVersionString': '1.1.0',
        'CFBundleVersion': '1.1.0',
        'CFBundleName': 'EazySD',
        'NSRequiresAquaSystemAppearance': True,
        'LSMinimumSystemVersion': '11.0',
    },
)
