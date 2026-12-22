"""Build standalone desktop applications on the native Windows, Linux, or macOS host."""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SYSTEMS = {"Windows": "windows", "Linux": "linux", "Darwin": "macos"}
MACHINES = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}


def _host(system: str, machine: str) -> tuple[str, str]:
    name = SYSTEMS.get(system)
    arch = MACHINES.get(machine.lower())
    if name is None or arch is None:
        raise SystemExit(f"Unsupported desktop build host: {system} / {machine}")
    if struct.calcsize("P") != 8:
        raise SystemExit("The desktop build requires a 64-bit Python runtime.")
    if name != "macos" and arch != "x86_64":
        raise SystemExit(f"The {name} desktop build requires an x86_64 host, got {machine}")
    return name, arch


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _build(work: Path, env: dict[str, str], *, gui: bool) -> None:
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


def _verify(built: Path, work: Path) -> None:
    subprocess.run([str(built), "--version"], cwd=work, check=True, timeout=180)


def _copy_new(source: Path, target: Path) -> None:
    with source.open("rb") as reader, target.open("xb") as writer:
        shutil.copyfileobj(reader, writer)
    shutil.copymode(source, target)


def _archive(target: Path, members: Sequence[tuple[Path, str]]) -> None:
    with tarfile.open(target, "x:gz") as archive:
        for source, arcname in members:
            archive.add(source, arcname=arcname, recursive=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist" / "desktop")
    output = parser.parse_args().output_dir.resolve()
    system, arch = _host(platform.system(), platform.machine())
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    version = project["project"]["version"]
    stem = f"metriccontract-{version}-{system}-{arch}"
    if system == "windows":
        artifacts = [f"{stem}-gui.exe", f"{stem}.exe"]
    else:
        artifacts = [f"{stem}-gui.tar.gz"]
    manifest = output / f"SHA256SUMS-{system}-{arch}.txt"
    for name in (*artifacts, manifest.name):
        candidate = output / name
        if candidate.exists() or candidate.is_symlink():
            parser.error(f"Refusing to replace {candidate}; use a fresh --output-dir.")

    scratch = ROOT / ".tmp"
    scratch.mkdir(exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="desktop-", dir=scratch) as directory:
        work = Path(directory)
        env = {**os.environ, "PYINSTALLER_CONFIG_DIR": str(work / "cache")}
        if system == "windows":
            _build(work, env, gui=True)
            gui_built = work / "dist" / "metriccontract-gui.exe"
            _verify(gui_built, work)
            _copy_new(gui_built, output / artifacts[0])
            _build(work, env, gui=False)
            cli_built = work / "dist" / "metriccontract.exe"
            _verify(cli_built, work)
            _copy_new(cli_built, output / artifacts[1])
        elif system == "linux":
            _build(work, env, gui=True)
            built = work / "dist" / "metriccontract-gui"
            _verify(built, work)
            built.chmod(0o755)
            _archive(output / artifacts[0], [(built, f"{stem}-gui")])
        else:
            _build(work, env, gui=True)
            app = work / "dist" / "metriccontract.app"
            inner = app / "Contents" / "MacOS" / "metriccontract-gui"
            if not inner.is_file():
                raise SystemExit(f"macOS app bundle was not produced at {app}")
            _verify(inner, work)
            _archive(output / artifacts[0], [(app, "metriccontract.app")])

        lines = []
        for name in artifacts:
            target = output / name
            lines.append(f"{_sha256(target)}  {name}\n")
            print(f"Built: {target}")
        with manifest.open("x", encoding="ascii", newline="\n") as handle:
            handle.writelines(lines)
        print(f"SHA256: {manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
