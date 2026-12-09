"""Build standalone desktop executables on the native Windows or Linux host."""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist" / "desktop")
    output = parser.parse_args().output_dir.resolve()
    system = platform.system().lower()
    if system not in {"windows", "linux"}:
        parser.error("Build on a native Windows or Linux host.")
    if platform.machine().lower() not in {"amd64", "x86_64"} or struct.calcsize("P") != 8:
        parser.error("The desktop build requires an x86_64 host and Python runtime.")

    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    version = project["project"]["version"]
    suffix = ".exe" if system == "windows" else ""
    stem = f"metriccontract-{version}-{system}-x86_64"
    modes = (True, False) if system == "windows" else (True,)
    targets = {gui: output / f"{stem}{'-gui' if gui else ''}{suffix}" for gui in modes}
    checksum_file = output / f"SHA256SUMS-{system}-x86_64.txt"
    for target in (*targets.values(), checksum_file):
        if target.exists() or target.is_symlink():
            parser.error(f"Refusing to replace {target}; use a fresh --output-dir.")

    scratch = ROOT / ".tmp"
    scratch.mkdir(exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="desktop-", dir=scratch) as directory:
        work = Path(directory)
        env = {**os.environ, "PYINSTALLER_CONFIG_DIR": str(work / "cache")}
        builds: dict[Path, Path] = {}
        for gui, target in targets.items():
            name = "metriccontract-gui" if gui else "metriccontract"
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "PyInstaller",
                    "--noconfirm",
                    "--clean",
                    "--distpath",
                    str(work / "dist"),
                    "--workpath",
                    str(work / name),
                    str(ROOT / "packaging" / "metriccontract.spec"),
                    *(["--", "--gui"] if gui else []),
                ],
                cwd=ROOT,
                env=env,
                check=True,
            )
            built = work / "dist" / f"{name}{suffix}"
            subprocess.run([str(built), "--version"], cwd=work, check=True)
            builds[target] = built

        hashes = []
        for target, built in builds.items():
            with built.open("rb") as source, target.open("xb") as destination:
                shutil.copyfileobj(source, destination)
            shutil.copymode(built, target)
            with target.open("rb") as handle:
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
            hashes.append(f"{digest}  {target.name}\n")
            print(f"Built: {target}")
        with checksum_file.open("x", encoding="ascii", newline="\n") as manifest:
            manifest.writelines(hashes)
        print(f"SHA256: {checksum_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
