import contextlib
import ctypes
import os
import shlex
import sys
from collections.abc import Iterator
from ctypes import wintypes
from itertools import count
from pathlib import PureWindowsPath

from .common import Browser, _get_engine

ASSOCF_INIT_IGNOREUNKNOWN = 0x0400
ASSOCF_IS_PROTOCOL = 0x1000
ASSOCSTR_EXECUTABLE = 2
ASSOCSTR_FRIENDLYAPPNAME = 4
ASSOCSTR_PROGID = 20
HRESULT_NO_ASSOCIATION = 0x80070483  # HRESULT_FROM_WIN32(ERROR_NO_ASSOCIATION)

WINDOWS_REGISTRY_BROWSER_NAMES = {
    "Ablaze Floorp": "floorp",
    "Basilisk": "basilisk",
    "Brave": "brave",
    "Brave Beta": "brave-beta",
    "Brave Nightly": "brave-nightly",
    "Chromium": "chromium",
    "Firefox": "firefox",
    "Firefox Developer Edition": "firefox-developer",
    "Firefox Nightly": "firefox-nightly",
    "Google Chrome": "chrome",
    "Google Chrome Canary": "chrome-canary",
    "Internet Explorer": "msie",
    "LibreWolf": "librewolf",
    "Microsoft Edge": "msedge",
    "Microsoft Edge Beta": "msedge-beta",
    "Microsoft Edge Dev": "msedge-dev",
    "Microsoft Edge Canary": "msedge-canary",
    "Mozilla Firefox": "firefox",
    "Opera Stable": "opera",
    "Opera beta": "opera-beta",
    "Opera developer": "opera-developer",
    "Pale Moon": "pale-moon",
    "Waterfox": "waterfox",
}


def _query_association(protocol: str, field: int) -> str | None:
    """Return None only for a missing association. Other query failures raise OSError."""
    if sys.platform != "win32":
        raise OSError("Windows associations are unavailable")

    # Indexing gives us a private function object without changing ctypes' shared prototype.
    try:
        query = ctypes.windll.shlwapi["AssocQueryStringW"]
    except AttributeError as error:
        raise OSError("AssocQueryStringW is unavailable") from error
    query.argtypes = (
        wintypes.DWORD,
        wintypes.INT,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        wintypes.LPDWORD,
    )
    query.restype = wintypes.LONG
    verb = "open" if field == ASSOCSTR_EXECUTABLE else None
    args = (ASSOCF_IS_PROTOCOL | ASSOCF_INIT_IGNOREUNKNOWN, field, protocol, verb)
    size = wintypes.DWORD()
    status = query(*args, None, ctypes.byref(size))
    if status & 0xFFFFFFFF == HRESULT_NO_ASSOCIATION:
        return None
    # A null output buffer returns S_FALSE and the required size in characters.
    if status != 1 or not size.value:
        raise OSError("Cannot determine association size")
    value = ctypes.create_unicode_buffer(size.value)
    if query(*args, value, ctypes.byref(size)) != 0 or not value.value:
        raise OSError("Cannot read association")
    return value.value


def get_default() -> Browser | None:
    protocol = "https"
    try:
        executable = _query_association(protocol, ASSOCSTR_EXECUTABLE)
        if executable is None:
            # A registered handler (e.g. a packaged app) need not expose an executable.
            if _query_association(protocol, ASSOCSTR_PROGID) is not None:
                return None
            protocol = "http"
            executable = _query_association(protocol, ASSOCSTR_EXECUTABLE)
    except OSError:
        return None
    if not executable or not PureWindowsPath(executable).is_absolute():
        return None

    for browser in browsers():
        if browser["path"] == executable:
            return browser
        # Let the filesystem resolve aliases and per-directory case sensitivity.
        with contextlib.suppress(OSError):
            if os.path.samefile(executable, browser["path"]):
                return browser

    # Modern protocol handlers need not register in the legacy StartMenuInternet list.
    if not os.path.isfile(executable):
        return None
    try:
        name = _query_association(protocol, ASSOCSTR_FRIENDLYAPPNAME)
    except OSError:
        return None
    if not name or name not in WINDOWS_REGISTRY_BROWSER_NAMES:
        return None
    return _browser_info(executable, name)


def _browser_info(path: str, display_name: str) -> Browser:
    browser_type = WINDOWS_REGISTRY_BROWSER_NAMES.get(display_name, "unknown")
    version = ""
    with contextlib.suppress(OSError):
        version = _get_file_version(path)
    return Browser(
        browser_type=browser_type,
        path=path,
        display_name=display_name,
        version=version,
        engine=_get_engine(browser_type),
    )


def browsers() -> Iterator[Browser]:
    seen = set()
    for entry in _registry_entries():
        if entry not in seen:
            seen.add(entry)
            yield _browser_info(*entry)


def _registry_entries() -> Iterator[tuple[str, str]]:
    if sys.platform != "win32":
        return
    import winreg

    # Software\Clients is shared between the 32-bit and 64-bit views.
    for tree in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        # OpenKey can fail for an entire hive and EnumKey raises OSError at the end.
        with contextlib.suppress(OSError), winreg.OpenKey(tree, r"Software\Clients\StartMenuInternet") as hkey:
            for i in count():
                subkey = winreg.EnumKey(hkey, i)
                try:
                    display_name = winreg.QueryValue(hkey, subkey)
                    if not isinstance(display_name, str) or not display_name:
                        display_name = subkey
                except OSError:
                    display_name = subkey

                try:
                    with winreg.OpenKey(hkey, rf"{subkey}\shell\open\command") as command:
                        cmd, kind = winreg.QueryValueEx(command, "")
                    # shlex.split(None) reads stdin on Python 3.10 and 3.11.
                    if not isinstance(cmd, str) or kind not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                        continue
                    if kind == winreg.REG_EXPAND_SZ:
                        cmd = winreg.ExpandEnvironmentStrings(cmd)
                    args = shlex.split(cmd, posix=False)
                except (OSError, ValueError):
                    continue

                if args:
                    path = args[0].strip('"')
                    if PureWindowsPath(path).is_absolute() and os.path.isfile(path):
                        yield path, display_name


class VS_FIXEDFILEINFO(ctypes.Structure):
    _fields_ = [
        ("dwSignature", wintypes.DWORD),
        ("dwStrucVersion", wintypes.DWORD),
        ("dwFileVersionMS", wintypes.DWORD),
        ("dwFileVersionLS", wintypes.DWORD),
        ("dwProductVersionMS", wintypes.DWORD),
        ("dwProductVersionLS", wintypes.DWORD),
        ("dwFileFlagsMask", wintypes.DWORD),
        ("dwFileFlags", wintypes.DWORD),
        ("dwFileOS", wintypes.DWORD),
        ("dwFileType", wintypes.DWORD),
        ("dwFileSubtype", wintypes.DWORD),
        ("dwFileDateMS", wintypes.DWORD),
        ("dwFileDateLS", wintypes.DWORD),
    ]


def _get_file_version(file_path: str) -> str:
    if sys.platform != "win32":
        return ""

    version = ctypes.windll.version
    size = version.GetFileVersionInfoSizeW(file_path, None)
    if not size:
        return ""
    buffer = ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(file_path, 0, size, buffer):
        return ""

    info = ctypes.POINTER(VS_FIXEDFILEINFO)()
    length = wintypes.UINT()
    if not version.VerQueryValueW(buffer, "\\", ctypes.byref(info), ctypes.byref(length)):
        return ""
    if not info or length.value < ctypes.sizeof(VS_FIXEDFILEINFO):
        return ""

    ms = info.contents.dwFileVersionMS
    ls = info.contents.dwFileVersionLS
    return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"
