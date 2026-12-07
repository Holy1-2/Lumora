"""Windows file-association registration for Lumora.

Windows 10/11 deliberately prevents an application from silently making itself
the default handler.  The supported flow is to advertise the app and its
supported extensions (``RegisteredApplications`` + ``Capabilities``) and then
send the user to the Default Apps page, where they confirm the choice.

The helpers here are shared by ``scripts/register_file_associations.py`` and
the Settings page so both paths behave identically.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from app.constants import (
    ALL_EXTS,
    APP_NAME,
    APP_TAGLINE,
    AUDIO_EXTS,
    DOCUMENT_EXTS,
    IMAGE_EXTS,
    VIDEO_EXTS,
)
from app.paths import ASSETS_DIR

log = logging.getLogger(__name__)

PROG_ID = "Lumora.Media"
REGISTERED_NAME = APP_NAME
CAPABILITIES_KEY = rf"Software\{APP_NAME}\Capabilities"
REGISTERED_KEY = r"Software\RegisteredApplications"
APPLICATIONS_KEY = rf"Software\Classes\Applications\{APP_NAME}.exe"
PROG_ID_KEY = rf"Software\Classes\{PROG_ID}"
ICON_PATH = ASSETS_DIR / "lumora.ico"


def supported_extensions() -> list[str]:
    """Every extension Lumora can open, in a stable order."""
    groups = (VIDEO_EXTS, AUDIO_EXTS, IMAGE_EXTS, DOCUMENT_EXTS)
    ordered: list[str] = []
    for group in groups:
        ordered.extend(sorted(group))
    if set(ordered) != set(ALL_EXTS):  # keep the catalog authoritative
        ordered.extend(sorted(set(ALL_EXTS) - set(ordered)))
    return ordered


def install_target() -> tuple[str, str]:
    """Return ``(program, arguments)`` used in the shell open command.

    Packaged builds point at ``Lumora.exe``.  Source runs point at the current
    interpreter plus ``main.py`` so the registration is still useful during
    development.
    """
    if getattr(sys, "frozen", False):
        return str(Path(sys.executable).resolve()), '"%1"'
    main_py = Path(__file__).resolve().parent.parent / "main.py"
    return str(Path(sys.executable).resolve()), f'"{main_py}" "%1"'


def open_command(executable: str | os.PathLike[str] | None = None) -> str:
    """Build the quoted ``shell\\open\\command`` value."""
    if executable:
        program = str(Path(executable).expanduser().resolve())
        return f'"{program}" "%1"'
    program, arguments = install_target()
    return f'"{program}" {arguments}'


def _icon_value(executable: str | os.PathLike[str] | None = None) -> str:
    if executable:
        return f'"{Path(executable).expanduser().resolve()}",0'
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}",0'
    if ICON_PATH.exists():
        return f'"{ICON_PATH}",0'
    return f'"{Path(sys.executable).resolve()}",0'


def register(executable: str | os.PathLike[str] | None = None) -> str:
    """Advertise Lumora as a handler for all supported extensions.

    Returns the open command that was written.  Only per-user (HKCU) keys are
    touched, so no administrator rights are required.
    """
    if os.name != "nt":
        raise RuntimeError("File associations are only supported on Windows.")
    import winreg

    command = open_command(executable)
    icon = _icon_value(executable)

    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, PROG_ID_KEY, 0, winreg.KEY_WRITE) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, f"{APP_NAME} media file")
        winreg.SetValueEx(key, "FriendlyTypeName", 0, winreg.REG_SZ, f"{APP_NAME} media file")
        winreg.SetValueEx(key, "AlwaysShowExt", 0, winreg.REG_SZ, "")
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER, PROG_ID_KEY + r"\DefaultIcon", 0, winreg.KEY_WRITE
    ) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, icon)
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER, PROG_ID_KEY + r"\shell\open\command", 0, winreg.KEY_WRITE
    ) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, command)

    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER, CAPABILITIES_KEY, 0, winreg.KEY_WRITE
    ) as key:
        winreg.SetValueEx(key, "ApplicationName", 0, winreg.REG_SZ, APP_NAME)
        winreg.SetValueEx(key, "ApplicationDescription", 0, winreg.REG_SZ, APP_TAGLINE)
        winreg.SetValueEx(key, "ApplicationIcon", 0, winreg.REG_SZ, icon)
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER, CAPABILITIES_KEY + r"\FileAssociations", 0, winreg.KEY_WRITE
    ) as key:
        for ext in supported_extensions():
            winreg.SetValueEx(key, ext, 0, winreg.REG_SZ, PROG_ID)

    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER, REGISTERED_KEY, 0, winreg.KEY_WRITE
    ) as key:
        winreg.SetValueEx(key, REGISTERED_NAME, 0, winreg.REG_SZ, CAPABILITIES_KEY)

    # Make Lumora appear under "Open with" for every supported type.  Other
    # apps keep their own entries; only our ProgID value is added.
    for ext in supported_extensions():
        path = rf"Software\Classes\{ext}\OpenWithProgids"
        try:
            with winreg.CreateKeyEx(
                winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_WRITE
            ) as key:
                winreg.SetValueEx(key, PROG_ID, 0, winreg.REG_NONE, b"")
        except OSError:
            log.debug("Could not register OpenWithProgids for %s", ext, exc_info=True)

    if getattr(sys, "frozen", False):
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, APPLICATIONS_KEY + r"\shell\open\command", 0, winreg.KEY_WRITE
        ) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, command)
        for ext in supported_extensions():
            with winreg.CreateKeyEx(
                winreg.HKEY_CURRENT_USER,
                APPLICATIONS_KEY + r"\SupportedTypes",
                0,
                winreg.KEY_WRITE,
            ) as key:
                winreg.SetValueEx(key, ext, 0, winreg.REG_SZ, "")

    log.info("Registered Lumora file associations: %s", command)
    return command


def unregister() -> None:
    """Remove the Lumora-owned association keys (user choice is preserved)."""
    if os.name != "nt":
        return
    import winreg

    _delete_tree(winreg.HKEY_CURRENT_USER, PROG_ID_KEY)
    _delete_tree(winreg.HKEY_CURRENT_USER, rf"Software\{APP_NAME}")
    _delete_tree(winreg.HKEY_CURRENT_USER, APPLICATIONS_KEY)
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, REGISTERED_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.DeleteValue(key, REGISTERED_NAME)
    except FileNotFoundError:
        pass
    except OSError:
        log.debug("Could not remove RegisteredApplications entry", exc_info=True)
    for ext in supported_extensions():
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                rf"Software\Classes\{ext}\OpenWithProgids",
                0,
                winreg.KEY_SET_VALUE,
            ) as key:
                winreg.DeleteValue(key, PROG_ID)
        except FileNotFoundError:
            continue
        except OSError:
            log.debug("Could not clean OpenWithProgids for %s", ext, exc_info=True)


def is_registered() -> bool:
    if os.name != "nt":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGISTERED_KEY) as key:
            value, _ = winreg.QueryValueEx(key, REGISTERED_NAME)
        return str(value) == CAPABILITIES_KEY
    except OSError:
        return False


def default_apps_uri() -> str:
    return f"ms-settings:defaultapps?registeredAppUser={REGISTERED_NAME}"


def open_default_apps_settings() -> bool:
    """Open Windows Default Apps focused on Lumora (falls back to the list)."""
    if os.name != "nt":
        return False
    try:
        os.startfile(default_apps_uri())  # noqa: S606 - documented Windows URI
        return True
    except OSError:
        try:
            os.startfile("ms-settings:defaultapps")  # noqa: S606
            return True
        except OSError:
            log.debug("Could not open Windows Default Apps", exc_info=True)
            return False


def _delete_tree(root, path: str) -> None:
    import winreg

    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_ALL_ACCESS) as key:
            while True:
                try:
                    child = winreg.EnumKey(key, 0)
                except OSError:
                    break
                _delete_tree(root, path + "\\" + child)
    except FileNotFoundError:
        return
    except OSError:
        log.debug("Could not open registry key %s", path, exc_info=True)
        return
    try:
        winreg.DeleteKey(root, path)
    except OSError:
        log.debug("Could not delete registry key %s", path, exc_info=True)
