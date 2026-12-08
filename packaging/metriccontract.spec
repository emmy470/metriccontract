# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules


spec_dir = Path(SPECPATH).resolve()
project_root = spec_dir.parent
asset_dir = project_root / "src" / "metriccontract" / "assets"

a = Analysis(
    [str(spec_dir / "metriccontract_entrypoint.py")],
    pathex=[str(project_root / "src")],
    binaries=[],
    datas=[(str(asset_dir), "metriccontract/assets")],
    hiddenimports=[*collect_submodules("sqlglot"), "metriccontract.gui"],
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
    name="metriccontract",
    icon=str(spec_dir / "metriccontract.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
)
