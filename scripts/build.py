"""Build a distributable Lumora application with PyInstaller.

Produces a self-contained folder (default) or a single executable.  The
``assets`` folder and any installed ``vendor/mpv`` DLLs are bundled so the
packaged app looks and behaves like the source run.

Usage::

    python scripts/build.py             # one-folder build in dist/Lumora
    python scripts/build.py --onefile   # single dist/Lumora.exe
    python scripts/build.py --clean     # remove previous build/ and dist/

Requires ``pyinstaller`` (``python -m pip install pyinstaller``).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEP = ";" if os.name == "nt" else ":"
ASSETS = ROOT / "assets"
VENDOR_MPV = ROOT / "vendor" / "mpv"
ICON = ASSETS / "lumora.ico"

HIDDEN_IMPORTS = (
    "mpv",
    "pymupdf",
    "fitz",
    "docx",
    "openpyxl",
    "mutagen",
    "imageio_ffmpeg",
    "PIL._tkinter_finder",
)

COLLECT_DATA = ("imageio_ffmpeg",)


def _vendor_dlls() -> list[Path]:
    if not VENDOR_MPV.exists():
        return []
    return [path for path in VENDOR_MPV.glob("*.dll")]


def build(onefile: bool, clean: bool) -> int:
    try:
        from PyInstaller import __version__ as pyinstaller_version
    except ImportError:
        print("PyInstaller is not installed. Run: python -m pip install pyinstaller", file=sys.stderr)
        return 1
    print(f"Using PyInstaller {pyinstaller_version}")

    if clean:
        for folder in (ROOT / "build", ROOT / "dist"):
            if folder.exists():
                print(f"Removing {folder}")
                shutil.rmtree(folder, ignore_errors=True)

    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--windowed",
        "--name",
        "Lumora",
        "--distpath",
        str(ROOT / "dist"),
        "--workpath",
        str(ROOT / "build"),
        "--specpath",
        str(ROOT / "build"),
        "--add-data",
        f"{ASSETS}{SEP}assets",
        "--exclude-module",
        "pytest",
        "--exclude-module",
        "tkinter",
    ]
    if onefile:
        command.append("--onefile")
    if ICON.exists():
        command.extend(["--icon", str(ICON)])
    if VENDOR_MPV.exists():
        command.extend(["--add-data", f"{VENDOR_MPV}{SEP}vendor/mpv"])
    for module in HIDDEN_IMPORTS:
        command.extend(["--hidden-import", module])
    for module in COLLECT_DATA:
        try:
            __import__(module)
        except Exception:
            continue
        # imageio-ffmpeg ships its ffmpeg executable as package data, which
        # must live beside the module for get_ffmpeg_exe() to find it.
        command.extend(["--collect-data", module])
    command.append(str(ROOT / "main.py"))

    print("Running:", " ".join(command))
    result = subprocess.run(command, cwd=ROOT)
    if result.returncode != 0:
        return result.returncode

    if not onefile:
        target = ROOT / "dist" / "Lumora"
        dlls = _vendor_dlls()
        if dlls:
            destination = target / "vendor" / "mpv"
            destination.mkdir(parents=True, exist_ok=True)
            for dll in dlls:
                shutil.copy2(dll, destination / dll.name)
            print(f"Copied {len(dlls)} libmpv file(s) to {destination}")
        print(f"\nBuild complete: {target / 'Lumora.exe'}")
    else:
        print(f"\nBuild complete: {ROOT / 'dist' / 'Lumora.exe'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Package Lumora with PyInstaller.")
    parser.add_argument("--onefile", action="store_true", help="Build a single executable.")
    parser.add_argument("--clean", action="store_true", help="Remove previous build output first.")
    args = parser.parse_args(argv)
    return build(onefile=args.onefile, clean=args.clean)


if __name__ == "__main__":
    raise SystemExit(main())
