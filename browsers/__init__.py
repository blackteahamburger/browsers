import fnmatch
import logging
import subprocess
import sys
from collections.abc import Iterator, Sequence
from typing import Protocol

from . import linux, osx, windows
from .common import Browser, BrowserEngine

__all__ = ["Browser", "BrowserEngine", "browsers", "get", "get_default", "launch"]


class _BrowserBackend(Protocol):
    def browsers(self) -> Iterator[Browser]: ...
    def get_default(self) -> Browser | None: ...


_PLATFORMS: dict[str, _BrowserBackend] = {"linux": linux, "win32": windows, "darwin": osx}

logger = logging.getLogger(__name__)


def browsers() -> Iterator[Browser]:
    """Iterate over installed browsers."""
    if platform := _PLATFORMS.get(sys.platform):
        yield from platform.browsers()
    else:
        logger.info(
            "'%s' is currently not supported. Please open an issue or a PR at '%s'",
            sys.platform,
            "https://github.com/roniemartinez/browsers",
        )


def _matches(info: Browser, browser: str, version: str) -> bool:
    return info["browser_type"] == browser and fnmatch.fnmatch(info["version"], version)


def get(browser: str, version: str = "*") -> Browser | None:
    """
    Returns the information for the provided browser key.

    :param browser: Any of "chrome", "chrome-canary", "firefox", "firefox-developer", "firefox-nightly", "opera", ...
                    see LINUX_DESKTOP_BROWSER_NAMES, OSX_BROWSER_BUNDLE_LIST and WINDOWS_REGISTRY_BROWSER_NAMES.
    :param version: Version string (supports wildcard, e.g. 100.*)
    :return: The first matching Browser, or None if no installed browser matches.
    """
    for b in browsers():
        if _matches(b, browser, version):
            return b
    return None


def get_default() -> Browser | None:
    """Return the current user's default web browser, or None if it cannot be identified."""
    if platform := _PLATFORMS.get(sys.platform):
        return platform.get_default()
    return None


def launch(
    browser: str, version: str = "*", url: str | None = None, args: Sequence[str] | None = None
) -> subprocess.Popen | None:
    """
    Launches a web browser.

    :param browser: Browser key.
    :param version: Version string (supports wildcard, e.g. 100.*)
    :param url: URL.
    :param args: Arguments to be passed to the browser.
    """
    if args is None:
        args = []

    if sys.platform == "linux":
        # Keep the desktop entry's env prefix and working directory for launch.
        for command in linux.commands():
            if _matches(command.browser, browser, version):
                return _launch(browser, command.argv, args, url, command.cwd)
    elif b := get(browser, version):
        return _launch(browser, (b["path"],), args, url)

    logger.info("Cannot find browser '%s'", browser)
    return None


def _launch(
    browser: str, argv: tuple[str, ...], args: Sequence[str], url: str | None = None, cwd: str | None = None
) -> subprocess.Popen:
    url_arg = []

    if browser == "firefox" and url is not None:  # NOTE: this does not happen on firefox-developer and firefox-nightly
        if args:
            args = (*args, url)
        else:
            args = ("-new-tab", url)
    elif url is not None:
        url_arg.append(url)

    if browser.startswith("safari"):
        if args:
            logger.warning("Safari does not accept command line arguments. %s will be ignored.", str(args))
        command = ["open", "--wait-apps", "--new", "--fresh", "-a", *argv, *url_arg]
    else:
        command = [*argv, *url_arg, *args]

    return subprocess.Popen(command, cwd=cwd)
