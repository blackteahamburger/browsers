import os
import sys
import unittest.mock
from unittest.mock import ANY

import pytest

import browsers
from browsers.common import _get_engine

from . import require_browser

# These paths and names match the browsers installed on GitHub Actions runners.
installed_browsers = pytest.mark.parametrize(
    ("browser", "details"),
    (
        pytest.param(
            "chrome",
            {
                "browser_type": "chrome",
                "engine": "chromium",
                "display_name": "Google Chrome",
                "path": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "version": ANY,
            },
            marks=pytest.mark.skipif(sys.platform != "darwin", reason="osx-only"),
            id="chrome-osx",
        ),
        pytest.param(
            "chrome-test",
            {
                "browser_type": "chrome-test",
                "engine": "chromium",
                "display_name": "Google Chrome for Testing",
                "path": "/Applications/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
                "version": ANY,
            },
            marks=pytest.mark.skipif(
                sys.platform != "darwin" or os.getenv("GITHUB_ACTIONS") != "true", reason="github-actions-only"
            ),
            id="chrome-test-osx",
        ),
        pytest.param(
            "firefox",
            {
                "browser_type": "firefox",
                "engine": "gecko",
                "display_name": "Firefox",
                "path": "/Applications/Firefox.app/Contents/MacOS/firefox",
                "version": ANY,
            },
            marks=pytest.mark.skipif(sys.platform != "darwin", reason="osx-only"),
            id="firefox-osx",
        ),
        pytest.param(
            "safari",
            {
                "browser_type": "safari",
                "engine": "webkit",
                "display_name": "Safari",
                "path": "/Applications/Safari.app",
                "version": ANY,
            },
            marks=pytest.mark.skipif(sys.platform != "darwin", reason="osx-only"),
            id="safari-osx",
        ),
        pytest.param(
            "msedge",
            {
                "browser_type": "msedge",
                "engine": "chromium",
                "display_name": "Microsoft Edge",
                "path": "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                "version": ANY,
            },
            marks=pytest.mark.skipif(sys.platform != "darwin", reason="osx-only"),
            id="msedge-osx",
        ),
        pytest.param(
            "chrome",
            {
                "browser_type": "chrome",
                "engine": "chromium",
                "display_name": "Google Chrome",
                "path": "/usr/bin/google-chrome-stable",
                "version": ANY,
            },
            marks=pytest.mark.skipif(sys.platform != "linux", reason="linux-only"),
            id="chrome-linux",
        ),
        pytest.param(
            "firefox",
            {
                "browser_type": "firefox",
                "engine": "gecko",
                "display_name": "Firefox Web Browser",
                "path": "/usr/bin/firefox",
                "version": ANY,
            },
            marks=pytest.mark.skipif(sys.platform != "linux", reason="linux-only"),
            id="firefox-linux",
        ),
        pytest.param(
            "chrome",
            {
                "browser_type": "chrome",
                "engine": "chromium",
                "display_name": "Google Chrome",
                "path": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                "version": ANY,
            },
            marks=pytest.mark.skipif(sys.platform != "win32", reason="windows-only"),
            id="chrome-win32",
        ),
        pytest.param(
            "firefox",
            {
                "browser_type": "firefox",
                "engine": "gecko",
                "display_name": "Mozilla Firefox",
                "path": r"C:\Program Files\Mozilla Firefox\firefox.exe",
                "version": ANY,
            },
            marks=pytest.mark.skipif(sys.platform != "win32", reason="windows-only"),
            id="firefox-win32",
        ),
        pytest.param(
            "msedge",
            {
                "browser_type": "msedge",
                "engine": "chromium",
                "display_name": "Microsoft Edge",
                "path": r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                "version": ANY,
            },
            marks=pytest.mark.skipif(sys.platform != "win32", reason="windows-only"),
            id="msedge-win32",
        ),
    ),
)


@pytest.mark.usefixtures("system_browser_dirs")
@installed_browsers
def test_browsers(browser: str, details: dict) -> None:
    require_browser(details["path"])
    available_browsers = [b["browser_type"] for b in browsers.browsers()]
    assert browser in available_browsers


@pytest.mark.parametrize("naive", [False, True] if sys.platform == "darwin" else [False])
@pytest.mark.usefixtures("system_browser_dirs")
@installed_browsers
def test_get(naive: bool, browser: str, details: dict) -> None:
    require_browser(details["path"])
    # Exercise macOS discovery both with and without Spotlight results.
    if naive:
        with unittest.mock.patch("subprocess.check_output", return_value=b""):
            result = browsers.get(browser)
    else:
        result = browsers.get(browser)
    assert result is not None
    if os.getenv("GITHUB_ACTIONS") == "true":
        assert result["version"]
    if browser == "safari":
        assert os.path.samefile(result["path"], details["path"])
        details = {**details, "path": result["path"]}
    assert result == details


@pytest.mark.parametrize(
    "browser,engine",
    [
        ("chrome-canary", "chromium"),
        ("msedge-dev", "chromium"),
        ("opera-gx", "chromium"),
        ("ungoogled-chromium", "chromium"),
        ("firefox-nightly", "gecko"),
        ("safari-technology-preview", "webkit"),
        ("pale-moon", "unknown"),
        ("unknown", "unknown"),
    ],
)
def test_browser_engine(browser: str, engine: browsers.BrowserEngine) -> None:
    assert _get_engine(browser) == engine


def test_get_by_version() -> None:
    older = browsers.Browser(
        browser_type="firefox", engine="gecko", display_name="Firefox", path="/old/firefox", version="128.1"
    )
    newer = browsers.Browser(
        browser_type="firefox", engine="gecko", display_name="Firefox", path="/new/firefox", version="130.2"
    )
    with unittest.mock.patch.object(browsers, "browsers", return_value=[older, newer]):
        assert browsers.get("firefox") == older
        assert browsers.get("firefox", "130.2") == newer
        assert browsers.get("firefox", "130.*") == newer
        assert browsers.get("firefox", "130") is None
        assert browsers.get("chrome", "130.*") is None
