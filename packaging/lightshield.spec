from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).parent
webview_datas, webview_binaries, webview_hiddenimports = collect_all("webview")

datas = [
    (str(ROOT / "lightshield" / "web" / "templates"), "lightshield/web/templates"),
    (str(ROOT / "lightshield" / "web" / "static"), "lightshield/web/static"),
    (str(ROOT / "lightshield" / "web" / "locales"), "lightshield/web/locales"),
    (str(ROOT / "lightshield" / "rules"), "lightshield/rules"),
    (str(ROOT / "lightshield" / "nuclei-templates"), "lightshield/nuclei-templates"),
    (str(ROOT / "packaging" / "icons"), "packaging/icons"),
] + webview_datas

a = Analysis(
    [str(ROOT / "lightshield" / "desktop.py")],
    pathex=[str(ROOT)],
    binaries=webview_binaries,
    datas=datas,
    hiddenimports=webview_hiddenimports,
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
    [],
    exclude_binaries=True,
    name="LightShield",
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
    icon=str(ROOT / "packaging" / "icons" / "app.ico"),
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="LightShield",
)
