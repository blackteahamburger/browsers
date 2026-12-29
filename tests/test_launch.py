import os
import sys
from unittest import mock

import pytest

import browsers

from . import require_browser


@pytest.mark.usefixtures("system_browser_dirs")
@pytest.mark.parametrize(
    "chrome_path",
    (
        pytest.param(
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            id="osx",
            marks=pytest.mark.skipif(sys.platform != "darwin", reason="osx-only"),
        ),
        pytest.param(
            "/usr/bin/google-chrome-stable",
            id="linux",
            marks=pytest.mark.skipif(sys.platform != "linux", reason="linux-only"),
        ),
        pytest.param(
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            id="windows",
            marks=pytest.mark.skipif(sys.platform != "win32", reason="windows-only"),
        ),
    ),
)
@mock.patch.object(browsers, "subprocess")
def test_launch(mock_launch: mock.MagicMock, chrome_path: str) -> None:
    require_browser(chrome_path)
    browsers.launch("chrome", url="https://github.com/roniemartinez/browsers")
    mock_launch.Popen.assert_called_once_with([chrome_path, "https://github.com/roniemartinez/browsers"], cwd=None)


@pytest.mark.skipif(sys.platform != "darwin" or os.getenv("GITHUB_ACTIONS") != "true", reason="github-actions-only")
@mock.patch.object(browsers, "subprocess")
def test_launch_chrome_test(mock_launch: mock.MagicMock) -> None:
    browsers.launch("chrome-test", url="https://github.com/roniemartinez/browsers")
    mock_launch.Popen.assert_called_once_with(
        [
            "/Applications/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
            "https://github.com/roniemartinez/browsers",
        ],
        cwd=None,
    )


@mock.patch.object(browsers, "subprocess")
def test_launch_no_browser(mock_launch: mock.MagicMock) -> None:
    browsers.launch("hello", url="https://github.com/roniemartinez/browsers")
    mock_launch.Popen.assert_not_called()


@pytest.mark.parametrize(
    "args, url, expected_command",
    (
        pytest.param(
            ["--private-window"],
            "https://example.com",
            ["/usr/bin/firefox", "--private-window", "https://example.com"],
            id="private-window-with-url",
        ),
        pytest.param(
            [],
            "https://example.com",
            ["/usr/bin/firefox", "-new-tab", "https://example.com"],
            id="url-only",
        ),
        pytest.param(
            [],
            None,
            ["/usr/bin/firefox"],
            id="no-args-no-url",
        ),
        pytest.param(
            ["--private-window"],
            None,
            ["/usr/bin/firefox", "--private-window"],
            id="private-window-no-url",
        ),
    ),
)
@mock.patch("subprocess.Popen")
def test_firefox_command_construction(
    mock_popen: mock.MagicMock, args: list[str], url: str | None, expected_command: list[str]
) -> None:
    browsers._launch("firefox", ("/usr/bin/firefox",), args, url)
    mock_popen.assert_called_once_with(expected_command, cwd=None)


def test_launch_specific_version() -> None:
    firefox = browsers.Browser(
        browser_type="firefox", engine="gecko", display_name="Firefox", path="/new/firefox", version="130.2"
    )
    command = browsers.linux._BrowserCommand(firefox, ("env", "-i", "firefox"), "/new")
    with (
        mock.patch.object(browsers, "sys", platform="linux"),
        mock.patch.object(browsers.linux, "commands", return_value=[command]),
        mock.patch("subprocess.Popen") as run,
    ):
        assert browsers.launch("firefox", "128.*") is None
        run.assert_not_called()
        assert browsers.launch("firefox", "130.*", args=["-private"]) is run.return_value
        run.assert_called_once_with(["env", "-i", "firefox", "-private"], cwd="/new")


@pytest.mark.parametrize("browser", ["safari", "safari-technology-preview"])
def test_launch_safari(browser: str) -> None:
    info = browsers.Browser(
        browser_type=browser, engine="webkit", display_name="Safari", path="/Safari.app", version="20"
    )
    with (
        mock.patch.object(browsers, "sys", platform="darwin"),
        mock.patch.object(browsers.osx, "browsers", return_value=[info]),
        mock.patch("subprocess.Popen") as run,
    ):
        browsers.launch(browser, url="https://example.org", args=["--ignored"])
        run.assert_called_once_with(
            ["open", "--wait-apps", "--new", "--fresh", "-a", "/Safari.app", "https://example.org"], cwd=None
        )


def test_launch_chromium_arguments() -> None:
    info = browsers.Browser(
        browser_type="chrome", engine="chromium", display_name="Chrome", path="chrome.exe", version="100"
    )
    args = ["--incognito"]
    with (
        mock.patch.object(browsers, "sys", platform="win32"),
        mock.patch.object(browsers.windows, "browsers", return_value=[info]),
        mock.patch("subprocess.Popen") as run,
    ):
        browsers.launch("chrome", args=args, url="https://example.org")
        run.assert_called_once_with(["chrome.exe", "https://example.org", "--incognito"], cwd=None)
    assert args == ["--incognito"]
