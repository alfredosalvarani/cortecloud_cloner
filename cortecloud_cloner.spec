# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
import os

import playwright
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

datas = [
    ("assets", "assets"),
    ("config", "config"),
]
datas += collect_data_files("customtkinter")

playwright_browsers = (
    Path(playwright.__file__).parent / "driver" / "package" / ".local-browsers"
)
if not playwright_browsers.is_dir():
    raise FileNotFoundError(
        f"Chromium Playwright não encontrado em {playwright_browsers}. "
        "Defina PLAYWRIGHT_BROWSERS_PATH=0 e execute `python -m playwright install chromium` antes do build."
    )
datas.append((str(playwright_browsers), "playwright/driver/package/.local-browsers"))
console_mode = os.environ.get("CORTECLOUD_CONSOLE_BUILD") == "1"
application_name = "CorteCloudCloner-SmokeTest" if console_mode else "CorteCloudCloner"

hiddenimports = [
    "PIL._tkinter_finder",
    "customtkinter",
    "cryptography",
    "playwright",
]
hiddenimports += collect_submodules("src")

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=application_name,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=console_mode,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="assets/cloner.ico",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name=application_name,
)
