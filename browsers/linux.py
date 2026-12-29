import configparser
import getopt
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

from .common import Browser, _get_engine

IGNORE_LIST = ("kfmclient",)

LINUX_DESKTOP_BROWSER_NAMES = {
    "Brave": "brave",
    "Brave Web Browser": "brave",
    "Brave Web Browser (beta)": "brave-beta",
    "Brave Web Browser (nightly)": "brave-nightly",
    "Floorp": "floorp",
    "Google Chrome": "chrome",
    "Google Chrome dev": "chrome-dev",
    "Google Chrome (unstable)": "chrome-dev",
    "Chromium": "chromium",
    "Chromium Web Browser": "chromium",
    "Falkon": "falkon",
    "Firefox": "firefox",
    "Firefox Web Browser": "firefox",
    "Konqueror": "konqueror",
    "LibreWolf": "librewolf",
    "Microsoft Edge": "msedge",
    "Microsoft Edge (dev)": "msedge-dev",
    "Opera": "opera",
    "Opera beta": "opera-beta",
    "Opera developer": "opera-developer",
    "Ungoogled Chromium": "ungoogled-chromium",
    "Vivaldi": "vivaldi",
    "Waterfox": "waterfox",
    "Yandex Browser": "yandex",
    "Zen Browser": "zen",
}

# Also check Snap and Flatpak exports when they are missing from XDG_DATA_DIRS.
EXTRA_DATA_DIRS = (
    "/var/lib/snapd/desktop",
    "~/.local/share/flatpak/exports/share",
    "/var/lib/flatpak/exports/share",
)

VERSION_PATTERN = re.compile(r"\b(\S+\.\S+)\b")  # simple pattern assuming all version strings have a dot on them


def _application_dirs() -> Iterator[str]:
    data_home = os.environ.get("XDG_DATA_HOME", "")
    if not os.path.isabs(data_home):
        data_home = os.path.expanduser("~/.local/share")

    data_dirs = (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(os.pathsep)
    directories = [data_home, *data_dirs, *map(os.path.expanduser, EXTRA_DATA_DIRS)]
    paths = (os.path.join(directory, "applications") for directory in directories if os.path.isabs(directory))
    yield from dict.fromkeys(paths)


def _desktop_files() -> Iterator[tuple[str, str]]:
    """Yield desktop IDs and paths in XDG search order."""
    seen: set[str] = set()
    for directory in _application_dirs():
        for root, _, files in os.walk(directory):
            # Desktop IDs replace subdirectory separators with hyphens.
            relative = os.path.relpath(root, directory)
            prefix = "" if relative == "." else relative.replace(os.sep, "-") + "-"
            for name in files:
                if not name.endswith(".desktop") or name.startswith("."):
                    continue
                desktop_id = prefix + name
                path = os.path.join(root, name)
                if desktop_id in seen or not os.path.isfile(path):
                    continue
                # Even a Hidden=true entry masks lower-priority copies of the same ID.
                seen.add(desktop_id)
                yield desktop_id, path


class _BrowserCommand(NamedTuple):
    """Keep the launch arguments and working directory out of the public Browser."""

    browser: Browser
    argv: tuple[str, ...]
    cwd: str | None = None


def commands(desktop_id: str | None = None) -> Iterator[_BrowserCommand]:
    versions = {}
    for candidate, desktop_file in _desktop_files():
        if desktop_id is not None and candidate != desktop_id:
            continue
        command = _browser_from_desktop_file(desktop_file, selected=desktop_id is not None)
        if not command:
            continue
        # Desktop entries can share a command but have different display names.
        browser, argv, cwd = command
        key = browser["browser_type"], argv, cwd
        if key not in versions:
            versions[key] = _get_version(argv, cwd)
        browser["version"] = versions[key]
        yield command


def browsers() -> Iterator[Browser]:
    if sys.platform != "linux":
        return
    for command in commands():
        yield command.browser


def _default_desktop_id() -> str | None:
    for command in (
        ["xdg-settings", "get", "default-web-browser"],
        ["xdg-mime", "query", "default", "x-scheme-handler/https"],
        ["xdg-mime", "query", "default", "x-scheme-handler/http"],
    ):
        try:
            desktop_id = subprocess.check_output(command, stderr=subprocess.DEVNULL, text=True, timeout=5).strip()
        except (OSError, subprocess.SubprocessError, UnicodeError):
            continue
        if re.fullmatch(r"[^/\x00\r\n]+\.desktop", desktop_id):
            return desktop_id
    return None


def get_default() -> Browser | None:
    desktop_id = _default_desktop_id()
    if not desktop_id:
        return None

    command = next(commands(desktop_id), None)
    return command.browser if command else None


def _browser_from_desktop_file(desktop_file: str, *, selected: bool) -> _BrowserCommand | None:
    config = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        config.read(desktop_file, encoding="utf-8")
        if "Desktop Entry" not in config:
            return None

        entry = config["Desktop Entry"]
        if entry.getboolean("Hidden", False) or entry.get("Type", "Application") != "Application":
            return None
        if (
            not selected
            and "WebBrowser" not in entry.get("Categories", "").split(";")
            and entry.get("GenericName") != "Web Browser"
        ):
            return None

        display_name = entry.get("Name", "")
        browser_type = LINUX_DESKTOP_BROWSER_NAMES.get(display_name)
        if not browser_type:
            return None

        # TryExec is an installation check in the desktop's environment, before env or Path take effect.
        check = entry.get("TryExec", "")
        if check.startswith('"'):
            [check] = shlex.split(check)
        if check and not _find_executable(check):
            return None

        cwd = entry.get("Path") or None
        if cwd and not (os.path.isdir(cwd) and os.access(cwd, os.X_OK)):
            return None
        command = _get_executable(desktop_file, entry, cwd)
    except (configparser.Error, getopt.GetoptError, ValueError):
        # Ignore malformed desktop files and unsupported env options.
        return None

    if not command:
        return None
    executable, argv = command
    browser = Browser(
        browser_type=browser_type,
        path=executable,
        display_name=display_name,
        version="",
        engine=_get_engine(browser_type),
    )
    return _BrowserCommand(browser, argv, cwd)


def _get_executable(
    desktop_file: str, entry: configparser.SectionProxy, cwd: str | None
) -> tuple[str, tuple[str, ...]] | None:
    if flatpak_name := entry.get("X-Flatpak"):
        if os.path.basename(flatpak_name) != flatpak_name:
            return None
        # A user's applications directory can contain a symlink to the exported desktop file.
        for path in (desktop_file, os.path.realpath(desktop_file)):
            wrapper = Path(path).parent.parent.parent / "bin" / flatpak_name
            if wrapper.is_file() and os.access(wrapper, os.X_OK):
                return str(wrapper), (str(wrapper),)
        return None

    command = entry.get("Exec", "")
    if "\x00" in command:
        return None
    # Substitute once, after tokenization, so paths with spaces or percent signs remain a single argument.
    fields = {"%k": desktop_file, "%c": entry["Name"], "%%": "%"}
    args = []
    for word in shlex.split(command):
        if word in ("%u", "%U", "%f", "%F"):  # URL and file arguments cannot supply the program.
            break
        args.append(re.sub(r"%[%kc]", lambda match: fields[match[0]], word))
    if not args:
        return None

    executable = _find_executable(args[0], cwd)
    if not executable:
        return None
    if os.path.basename(args[0]) == "env":
        return _env_command([executable, *args[1:]], cwd)
    return executable, (executable,)


def _env_command(args: list[str], cwd: str | None) -> tuple[str, tuple[str, ...]] | None:
    """Resolve the program while preserving the env prefix for version checks and launch."""
    options, operands = getopt.getopt(args[1:], "iu:C:a:", ["ignore-environment", "unset=", "chdir=", "argv0="])
    search_path = os.environ.get("PATH", os.defpath)
    chdir = None
    for option, value in options:
        if option in ("-i", "--ignore-environment"):
            search_path = os.defpath
        elif option in ("-u", "--unset"):
            if not value or "=" in value:
                return None
            if value == "PATH":
                search_path = os.defpath
        elif option in ("-C", "--chdir"):
            chdir = value

    # Adjust lookup only. env applies the last -C itself when running the command.
    if chdir is not None:
        cwd = os.path.join(cwd or "", chdir)
        if not chdir or not os.path.isdir(cwd) or not os.access(cwd, os.X_OK):
            return None

    i = len(args) - len(operands)
    if i < len(args) and args[i] == "-":
        search_path = os.defpath
        i += 1
    while i < len(args) and "=" in args[i]:
        name, _, value = args[i].partition("=")
        if not name or name.startswith("-"):
            return None
        if name == "PATH":
            search_path = value
        i += 1
    if i == len(args) or args[i].startswith("-") or os.path.basename(args[i]) == "env":
        return None
    program = _find_executable(args[i], cwd, search_path)
    if not program:
        return None
    # Pin the selected file so env cannot fall back to another browser in PATH.
    if "=" not in program:
        args[i] = program
    elif os.sep not in args[i] and os.pathsep in search_path:
        # env treats paths containing '=' as assignments. A bare name must be unambiguous.
        return None
    return program, tuple(args[: i + 1])


def _find_executable(program: str, cwd: str | None = None, path: str | None = None) -> str | None:
    if not program or os.path.basename(program) in IGNORE_LIST:
        return None
    if path is None:
        path = os.environ.get("PATH", os.defpath)
    directories = [""] if os.sep in program else path.split(os.pathsep)
    for directory in directories:
        candidate = os.path.join(cwd or "", directory, program)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            # Preserve symlink/.. semantics when making the reported path absolute.
            return str(Path(candidate).absolute())
    return None


def _get_version(argv: tuple[str, ...], cwd: str | None) -> str:
    try:
        result = subprocess.run([*argv, "--version"], cwd=cwd, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        return ""

    if result.returncode:
        return ""
    version = result.stdout.strip()
    match = VERSION_PATTERN.search(version)
    return match[0] if match else version
