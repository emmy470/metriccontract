# -*- mode: python ; coding: utf-8 -*-

import argparse
import sys
import tomllib
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules


spec_dir = Path(SPECPATH).resolve()
project_root = spec_dir.parent
asset_dir = project_root / "src" / "metriccontract" / "assets"
version = tomllib.loads((project_root / "pyproject.toml").read_text(encoding="utf-8"))["project"][
    "version"
]
parser = argparse.ArgumentParser()
parser.add_argument("--gui", action="store_true")
gui = parser.parse_args().gui
entry_name = "metriccontract_gui_entrypoint.py" if gui else "metriccontract_entrypoint.py"
app_name = "metriccontract-gui" if gui else "metriccontract"
bundle_icon = spec_dir / ("metriccontract.ico" if sys.platform == "win32" else "metriccontract.icns")
macos_app = sys.platform == "darwin" and gui

a = Analysis(
    [str(spec_dir / entry_name)],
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

if macos_app:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=app_name,
        icon=str(bundle_icon),
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        upx_exclude=[],
        console=False,
    )
    collection = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name="metriccontract",
    )
    app = BUNDLE(
        collection,
        name="metriccontract.app",
        icon=str(bundle_icon),
        bundle_identifier="io.github.emmy470.metriccontract",
        version=version,
        info_plist={
            "CFBundleShortVersionString": version,
            "CFBundleVersion": version,
            "NSHighResolutionCapable": True,
        },
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name=app_name,
        icon=str(spec_dir / "metriccontract.ico") if sys.platform == "win32" else None,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        upx_exclude=[],
        runtime_tmpdir=None,
        console=not gui or sys.platform != "win32",
    )
