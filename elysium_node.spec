# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec file for Elysium Node - One-Click Installer
Build command: pyinstaller elysium_node.spec
"""

import os
import sys

block_cipher = None

# Collect all Python files needed
a = Analysis(
    ['elysium_launcher.py'],
    pathex=['.'],
    binaries=[],
    datas=[
        ('elysium_config.json', '.'),
        ('els', 'els'),  # Include ELS library
    ],
    hiddenimports=[
        'elysium_node',
        'elysium_crypto',
        'elysium_security',
        'elysium_geo',
        'elysium_coordinator',
        'els',
        'els.llm',
        'els.data',
        'els.utils',
        'pystray',
        'PIL',
        'PIL.Image',
        'PIL.ImageDraw',
        'requests',
        'psutil',
        'tkinter',
        'tkinter.ttk',
        'tkinter.messagebox',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'torch',  # Too large - will be installed at runtime
        'transformers',
        'datasets',
        'accelerate',
    ],
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='ElysiumNode',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,  # No console window - runs in tray
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='images/elysium_icon.ico' if os.path.exists('images/elysium_icon.ico') else None,
    version='file_version_info.txt' if os.path.exists('file_version_info.txt') else None,
)
