"""Download a libmpv build into ``vendor/mpv``.

Lumora uses libmpv for colour-accurate video, 10-band EQ, shaders and
frame-accurate seeking.  Python's ``python-mpv`` package only ships bindings;
the native ``libmpv-2.dll`` must be supplied separately.  This script fetches
the latest *dev* archive from the maintained shinchiro/mpv-winbuild-cmake
project and copies the DLL (plus its runtime companions) into the project.

Usage::

    python scripts/install_mpv.py            # latest build for this CPU
    python scripts/install_mpv.py --force    # re-download even if present
    python scripts/install_mpv.py --arch x86_64

Requires ``py7zr`` (``python -m pip install py7zr``).
"""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / "vendor" / "mpv"
REPO = "shinchiro/mpv-winbuild-cmake"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
DLL_NAMES = ("libmpv-2.dll", "mpv-2.dll", "mpv-1.dll")
USER_AGENT = "Lumora-mpv-installer/1.0"


def detect_arch(requested: str) -> str:
    if requested and requested != "auto":
        return requested
    machine = platform.machine().lower()
    if machine in {"arm64", "aarch64"}:
        return "aarch64"
    return "x86_64"


def _request(url: str) -> urllib.request.Request:
    return urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})


def latest_release() -> dict:
    with urllib.request.urlopen(_request(API_LATEST), timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def pick_asset(release: dict, arch: str) -> dict:
    marker = f"mpv-dev-{arch}"
    candidates = [
        asset
        for asset in release.get("assets", [])
        if marker in asset.get("name", "") and asset.get("name", "").endswith(".7z")
    ]
    if not candidates:
        # Some releases name assets ``mpv-dev-x86_64-v3-...``; widen the match.
        candidates = [
            asset
            for asset in release.get("assets", [])
            if "mpv-dev" in asset.get("name", "")
            and arch in asset.get("name", "")
            and asset.get("name", "").endswith(".7z")
        ]
    if not candidates:
        names = ", ".join(asset.get("name", "?") for asset in release.get("assets", []))
        raise SystemExit(
            f"No dev archive for '{arch}' in release {release.get('tag_name', '?')}.\n"
            f"Available assets: {names or '(none)'}"
        )
    # Prefer the plain build over the -v3 variant, then the newest by name.
    candidates.sort(key=lambda a: ("-v3" in a["name"], a["name"]))
    return candidates[0]


def download(url: str, destination: Path) -> None:
    print(f"Downloading {url}")
    with urllib.request.urlopen(_request(url), timeout=120) as response, destination.open("wb") as handle:
        total = int(response.headers.get("Content-Length") or 0)
        read = 0
        chunk = 1 << 20
        while True:
            block = response.read(chunk)
            if not block:
                break
            handle.write(block)
            read += len(block)
            if total:
                percent = read * 100 // total
                sys.stdout.write(f"\r  {percent:3d}%  {read / 1_048_576:6.1f} / {total / 1_048_576:.1f} MiB")
                sys.stdout.flush()
        if total:
            sys.stdout.write("\n")
    print(f"Saved {destination.name}")


def _existing_dll() -> Path | None:
    for name in DLL_NAMES:
        candidate = VENDOR / name
        if candidate.exists():
            return candidate
    return None


def extract(archive: Path, arch: str) -> Path:
    try:
        import py7zr
    except ImportError:
        raise SystemExit(
            "py7zr is required to unpack .7z archives.\n"
            "Install it with:  python -m pip install py7zr"
        )

    VENDOR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="lumora-mpv-") as temp:
        temp_path = Path(temp)
        print("Extracting…")
        with py7zr.SevenZipFile(archive, mode="r") as bundle:
            bundle.extractall(path=temp_path)

        found: Path | None = None
        for name in DLL_NAMES:
            matches = list(temp_path.rglob(name))
            if matches:
                found = matches[0]
                break
        if found is None:
            raise SystemExit(
                "The archive did not contain libmpv-2.dll. "
                "Try a different release asset or install MPV manually (see README)."
            )

        # Copy the DLL together with every sibling DLL it may depend on.
        dll_found = False
        for candidate in found.parent.glob("*.dll"):
            if candidate.name.lower() in {name.lower() for name in DLL_NAMES}:
                shutil.copy2(candidate, VENDOR / candidate.name)
                dll_found = True
        if not dll_found:
            shutil.copy2(found, VENDOR / found.name)

    # Bundle version marker for support diagnostics.
    (VENDOR / "VERSION.txt").write_text(f"{arch}\n", encoding="utf-8")
    return VENDOR / found.name


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install libmpv into vendor/mpv for Lumora.")
    parser.add_argument("--arch", default="auto", choices=["auto", "x86_64", "aarch64"])
    parser.add_argument("--force", action="store_true", help="Re-download even if a DLL already exists.")
    args = parser.parse_args(argv)

    arch = detect_arch(args.arch)
    existing = _existing_dll()
    if existing and not args.force:
        print(f"libmpv already present: {existing}\nUse --force to replace it.")
        return 0

    try:
        release = latest_release()
    except Exception as exc:  # noqa: BLE001 - network/API failures are user-facing
        raise SystemExit(f"Could not reach GitHub: {exc}")

    asset = pick_asset(release, arch)
    print(f"Release: {release.get('tag_name', '?')}   asset: {asset['name']}")

    with tempfile.TemporaryDirectory(prefix="lumora-dl-") as temp:
        archive = Path(temp) / asset["name"]
        download(asset["browser_download_url"], archive)
        installed = extract(archive, arch)

    print()
    print(f"Installed libmpv at: {installed}")
    print("Lumora will pick it up automatically. Restart the app to enable MPV playback.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
