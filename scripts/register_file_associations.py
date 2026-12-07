"""Register Lumora as a Windows handler for its supported file types.

Windows does not allow an app to silently force itself to be the default.  This
script advertises Lumora in ``Default apps`` and adds it to the Explorer "Open
with" menu; the final choice is always confirmed by the user.

Usage::

    python scripts/register_file_associations.py                    # register + open Default Apps
    python scripts/register_file_associations.py --no-open-settings # register only
    python scripts/register_file_associations.py --exe dist\\Lumora\\Lumora.exe
    python scripts/register_file_associations.py --uninstall

Running it as administrator is not required: everything is written per user.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.associations import (  # noqa: E402
    is_registered,
    open_default_apps_settings,
    register,
    supported_extensions,
    unregister,
)


def _default_executable() -> Path | None:
    for candidate in (ROOT / "dist" / "Lumora" / "Lumora.exe", ROOT / "dist" / "Lumora.exe"):
        if candidate.exists():
            return candidate
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Register Lumora for Windows file associations (per user)."
    )
    parser.add_argument("--exe", type=Path, help="Path to Lumora.exe. Defaults to dist build if present.")
    parser.add_argument("--uninstall", action="store_true", help="Remove Lumora association keys.")
    parser.add_argument(
        "--no-open-settings",
        action="store_true",
        help="Do not open Windows Default Apps after registering.",
    )
    args = parser.parse_args(argv)

    if sys.platform != "win32":
        print("File associations are only supported on Windows.", file=sys.stderr)
        return 1

    if args.uninstall:
        unregister()
        print("Lumora file associations removed.")
        return 0

    executable = args.exe or _default_executable()
    command = register(executable)
    print("Lumora registered for:")
    for ext in supported_extensions():
        print(f"  {ext}")
    print(f"\nOpen command: {command}")
    if not getattr(sys, "frozen", False) and executable is None:
        print("\nNote: no packaged build was found, so the Python + main.py command was registered.")
        print("For a distributable app run: python scripts\\build.py")
    if is_registered():
        print("\nLumora now appears in Settings > Apps > Default apps.")
    if not args.no_open_settings:
        # Opening the page is the only supported way to complete the choice.
        if open_default_apps_settings():
            print("Opened Windows Default Apps. Select Lumora, then choose the file types.")
        else:
            print("Open Settings > Apps > Default apps and select Lumora to finish.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
