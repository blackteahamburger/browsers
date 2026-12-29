import ctypes
import os
import shlex
import sys
from collections.abc import Iterator
from ctypes import wintypes
from pathlib import PureWindowsPath
from typing import Any
from unittest.mock import MagicMock, call, patch

import pytest

from browsers import Browser, BrowserEngine, get_default, windows


@pytest.fixture
def association_query() -> Iterator[MagicMock]:
    with patch.object(windows, "sys", platform="win32"), patch.object(ctypes, "windll", create=True) as dll:
        yield dll.shlwapi["AssocQueryStringW"]


@pytest.mark.parametrize(
    "protocol,calls",
    [
        ("https", [("https", 2), ("https", 2)]),
        ("http", [("https", 2), ("https", 20), ("http", 2), ("http", 2)]),
    ],
)
def test_windows_default(association_query: MagicMock, protocol: str, calls: list[tuple[str, int]]) -> None:
    path = r"C:\Program Files\用户\Firefox\firefox.exe"
    expected = Browser(
        browser_type="firefox", engine="gecko", path=path, display_name="Mozilla Firefox", version="125.0"
    )
    other = dict(expected, path=r"C:\Firefox\firefox.exe")

    def query(flags: int, kind: int, scheme: str, verb: str | None, output: Any, size: Any) -> int:
        assert flags == 0x1400
        assert verb == ("open" if kind == 2 else None)
        if scheme != protocol:
            return -2147023741  # HRESULT_FROM_WIN32(ERROR_NO_ASSOCIATION), as a signed LONG
        if output is None:
            ctypes.cast(size, wintypes.LPDWORD).contents.value = len(path) + 1
            return 1
        output.value = path.upper()
        return 0

    association_query.side_effect = query
    with (
        patch.object(windows, "browsers", return_value=iter([other, expected])),
        patch("os.path.samefile", side_effect=[False, True]),
    ):
        assert windows.get_default() == expected
        assert [(c.args[2], c.args[1]) for c in association_query.call_args_list] == calls


@pytest.mark.parametrize("error", [-1, 1, PermissionError()])
def test_windows_query_failure_stops_lookup(association_query: MagicMock, error: int | OSError) -> None:
    association_query.side_effect = [error]
    with patch.object(windows, "browsers") as installed:
        assert windows.get_default() is None
        assert association_query.call_args.args[2] == "https"
        installed.assert_not_called()


def test_missing_shell_function() -> None:
    with patch.object(windows, "sys", platform="win32"), patch.object(ctypes, "windll", create=True) as dll:
        dll.shlwapi.__getitem__.side_effect = AttributeError("AssocQueryStringW")
        assert windows.get_default() is None


def test_failed_second_query_does_not_switch_to_http(association_query: MagicMock) -> None:
    def query(*args: Any) -> int:
        if args[-2] is None:
            ctypes.cast(args[-1], wintypes.LPDWORD).contents.value = 32
            return 1
        return -1

    association_query.side_effect = query
    assert windows.get_default() is None
    assert [c.args[2] for c in association_query.call_args_list] == ["https", "https"]


@pytest.mark.parametrize("progid", ["AppX123", OSError()])
def test_windows_unresolved_https_handler(progid: str | OSError) -> None:
    with patch.object(windows, "_query_association", side_effect=[None, progid]) as query:
        assert windows.get_default() is None
        assert query.call_args_list == [call("https", 2), call("https", 20)]


def test_windows_no_default(association_query: MagicMock) -> None:
    association_query.return_value = 0x80070483
    assert windows.get_default() is None
    assert [(c.args[2], c.args[1]) for c in association_query.call_args_list] == [
        ("https", 2),
        ("https", 20),
        ("http", 2),
    ]


def test_windows_default_file_alias() -> None:
    path = r"C:\PROGRA~1\Firefox\firefox.exe"
    expected = Browser(
        browser_type="firefox",
        engine="gecko",
        display_name="Mozilla Firefox",
        path=r"C:\Program Files\Firefox\firefox.exe",
        version="",
    )
    other = dict(expected, path=r"C:\Test\firefox.exe")
    with (
        patch.object(windows, "_query_association", return_value=path),
        patch.object(windows, "browsers", return_value=iter([other, expected])),
        patch("os.path.samefile", side_effect=[PermissionError(), True]) as samefile,
    ):
        assert windows.get_default() == expected
        assert samefile.call_args_list == [call(path, other["path"]), call(path, expected["path"])]


def test_windows_case_sensitive_directory() -> None:
    expected = Browser(
        browser_type="firefox", engine="gecko", display_name="Firefox", path=r"C:\Apps\browser.exe", version="125"
    )
    other = dict(expected, path=r"C:\Apps\Browser.exe", version="124")
    with (
        patch.object(windows, "_query_association", return_value=expected["path"]),
        patch.object(windows, "browsers", return_value=iter([other, expected])),
        patch("os.path.samefile", return_value=False) as samefile,
    ):
        assert windows.get_default() == expected
        samefile.assert_called_once_with(expected["path"], other["path"])


@pytest.mark.parametrize(
    "name,browser_type,engine", [("Firefox", "firefox", "gecko"), ("Google Chrome", "chrome", "chromium")]
)
def test_windows_default_without_start_menu_entry(name: str, browser_type: str, engine: BrowserEngine) -> None:
    path = r"C:\Portable\browser.exe"
    with (
        patch.object(windows, "_query_association", side_effect=[path, name]) as query,
        patch.object(windows, "browsers", return_value=iter([])),
        patch("os.path.isfile", return_value=True),
        patch.object(windows, "_get_file_version", side_effect=OSError()),
    ):
        assert windows.get_default() == Browser(
            browser_type=browser_type, engine=engine, display_name=name, path=path, version=""
        )
        assert query.call_args_list == [call("https", 2), call("https", 4)]


@pytest.mark.parametrize(
    "path,exists", [(r"C:\External\firefox.exe", False), ("firefox.exe", True), (r"C:\a.exe", True)]
)
def test_windows_unknown_default(path: str, exists: bool) -> None:
    with (
        patch.object(windows, "_query_association", side_effect=[path, "Other"]) as query,
        patch.object(windows, "browsers", return_value=iter([])),
        patch("os.path.isfile", return_value=exists),
    ):
        assert windows.get_default() is None
        assert all(c.args[0] == "https" for c in query.call_args_list)


def test_windows_unavailable_application_name() -> None:
    with (
        patch.object(windows, "_query_association", side_effect=[r"C:\Apps\browser.exe", PermissionError()]),
        patch.object(windows, "browsers", return_value=iter([])),
        patch("os.path.isfile", return_value=True),
    ):
        assert windows.get_default() is None


@pytest.mark.parametrize("error", [PermissionError(), FileNotFoundError()])
@pytest.mark.parametrize("expand", [False, True])
def test_default_matches_machine_registry(error: OSError, expand: bool) -> None:
    path = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
    command = f'"{path}" --single-argument "%1"'
    registry = MagicMock()
    registry.OpenKey.side_effect = [error, MagicMock(), MagicMock()]
    registry.EnumKey.side_effect = ["MSEdge", OSError()]
    registry.QueryValue.return_value = "Microsoft Edge"
    if expand:
        registry.QueryValueEx.return_value = (
            r'"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"',
            registry.REG_EXPAND_SZ,
        )
        registry.ExpandEnvironmentStrings.return_value = command
    else:
        registry.QueryValueEx.return_value = (command, registry.REG_SZ)

    with (
        patch.object(windows, "sys", platform="win32"),
        patch.dict(sys.modules, winreg=registry),
        patch.object(windows, "os") as filesystem,
        patch.object(windows, "_query_association", return_value=path),
        patch.object(windows, "_get_file_version", return_value="120.1"),
    ):
        assert windows.get_default() == Browser(
            browser_type="msedge", engine="chromium", display_name="Microsoft Edge", path=path, version="120.1"
        )
        key = r"Software\Clients\StartMenuInternet"
        assert registry.OpenKey.call_args_list[:2] == [
            call(registry.HKEY_CURRENT_USER, key),
            call(registry.HKEY_LOCAL_MACHINE, key),
        ]
        filesystem.path.isfile.assert_called_once_with(path)
        filesystem.path.samefile.assert_not_called()


def test_registry_checks_each_hive_once() -> None:
    registry = MagicMock()
    registry.EnumKey.side_effect = OSError()
    with patch.object(windows, "sys", platform="win32"), patch.dict(sys.modules, winreg=registry):
        assert list(windows.browsers()) == []
    assert [c.args[0] for c in registry.OpenKey.call_args_list] == [
        registry.HKEY_CURRENT_USER,
        registry.HKEY_LOCAL_MACHINE,
    ]


@pytest.mark.parametrize("name,engine", [("Firefox", "gecko"), ("Custom Browser", "unknown")])
def test_registry_duplicate_and_relative_commands(name: str, engine: str) -> None:
    path = r"C:\Apps\firefox.exe"
    registry = MagicMock(REG_SZ=1)
    registry.EnumKey.side_effect = ["Firefox", OSError(), "Firefox", "Relative", OSError()]
    registry.QueryValue.return_value = name
    registry.QueryValueEx.side_effect = [(path, 1), (path, 1), ("firefox.exe", 1)]
    with (
        patch.object(windows, "sys", platform="win32"),
        patch.dict(sys.modules, winreg=registry),
        patch("os.path.isfile", return_value=True),
        patch.object(windows, "_get_file_version", return_value="123.0") as version,
    ):
        assert [(b["path"], b["engine"]) for b in windows.browsers()] == [(path, engine)]
        version.assert_called_once_with(path)


def test_registry_skips_non_string_commands_before_parsing() -> None:
    path = r"C:\Apps\firefox.exe"
    registry = MagicMock(REG_SZ=1, REG_EXPAND_SZ=2)
    registry.EnumKey.side_effect = ["Empty", "Binary", "BadString", "BadType", "Firefox", OSError(), OSError()]
    registry.QueryValue.return_value = "Firefox"
    registry.QueryValueEx.side_effect = [(None, 0), (b"binary", 3), (None, 1), (path, 3), (path, 1)]
    with (
        patch.object(windows, "sys", platform="win32"),
        patch.dict(sys.modules, winreg=registry),
        patch("shlex.split", return_value=[path]) as split,
        patch("os.path.isfile", return_value=True),
        patch.object(windows, "_get_file_version", return_value="125"),
    ):
        assert [b["path"] for b in windows.browsers()] == [path]
        split.assert_called_once_with(path, posix=False)


def test_registry_skips_malformed_or_missing_commands() -> None:
    registry = MagicMock(REG_SZ=1)
    registry.EnumKey.side_effect = ["Empty", "Broken", "Missing", OSError(), OSError()]
    registry.QueryValue.side_effect = ["", OSError(), "Firefox"]
    registry.QueryValueEx.side_effect = [("", 1), ('"unmatched', 1), (r"C:\Missing\firefox.exe", 1)]
    with (
        patch.object(windows, "sys", platform="win32"),
        patch.dict(sys.modules, winreg=registry),
        patch("os.path.isfile", return_value=False),
    ):
        assert list(windows.browsers()) == []


@pytest.mark.parametrize("success,size_ok,expected", [(True, True, "130.1.2.3"), (True, False, ""), (False, True, "")])
def test_file_version(success: bool, size_ok: bool, expected: str) -> None:
    info = windows.VS_FIXEDFILEINFO(dwFileVersionMS=(130 << 16) | 1, dwFileVersionLS=(2 << 16) | 3)

    def query(buffer: Any, block: str, output: Any, size: Any) -> bool:
        assert block == "\\"
        ctypes.cast(output, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.addressof(info)
        ctypes.cast(size, wintypes.PUINT)[0] = ctypes.sizeof(info) if size_ok else 0
        return success

    with patch.object(windows, "sys", platform="win32"), patch.object(ctypes, "windll", create=True) as dll:
        dll.version.GetFileVersionInfoSizeW.return_value = ctypes.sizeof(info)
        dll.version.GetFileVersionInfoW.return_value = True
        dll.version.VerQueryValueW.side_effect = query
        assert windows._get_file_version("browser.exe") == expected


def test_windows_native_default() -> None:
    if sys.platform != "win32":
        pytest.skip("windows-only")

    # Ask the shell for the whole command independently of the library's executable query.
    browser = get_default()
    value = ctypes.create_unicode_buffer(32768)
    query = ctypes.windll.shlwapi.AssocQueryStringW
    for protocol in ("https", "http"):
        size = wintypes.DWORD(len(value))
        status = query(0x1400, 1, protocol, "open", value, ctypes.byref(size))
        if status & 0xFFFFFFFF == 0x80070483:
            # A packaged HTTPS handler without an open command must still block HTTP.
            size = wintypes.DWORD(len(value))
            status = query(0x1400, 20, protocol, None, value, ctypes.byref(size))
            if status & 0xFFFFFFFF == 0x80070483:
                continue
            assert status == 0 and browser is None
            return
        assert status == 0
        path = shlex.split(os.path.expandvars(value.value), posix=False)[0].strip('"')

        ci_browsers = {"chrome.exe": "chrome", "firefox.exe": "firefox", "msedge.exe": "msedge"}
        expected = ci_browsers.get(PureWindowsPath(path).name.lower())
        if os.getenv("GITHUB_ACTIONS") == "true" and expected:
            assert browser is not None and browser["browser_type"] == expected
        else:
            size = wintypes.DWORD(len(value))
            status = query(0x1400, 4, protocol, None, value, ctypes.byref(size))
            known_name = status == 0 and value.value in windows.WINDOWS_REGISTRY_BROWSER_NAMES
            if not os.path.isfile(path) or (
                not known_name and not any(os.path.samefile(path, b["path"]) for b in windows.browsers())
            ):
                assert browser is None
                return
        assert browser is not None, path
        assert os.path.samefile(browser["path"], path)
        return
    assert browser is None
