import os
import plistlib
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from browsers import get_default, osx


@pytest.fixture
def app_dir(tmp_path: Path) -> Path:
    app = tmp_path / "Custom Browser.app"
    executable = app / "Contents" / "MacOS" / "browser"
    executable.parent.mkdir(parents=True)
    executable.touch()
    executable.chmod(0o755)
    return app


@pytest.mark.parametrize(
    ("bundle_id", "browser_type", "engine", "version", "schemes"),
    [
        ("com.google.chrome", "chrome", "chromium", "120.0", ["https:"]),
        ("com.apple.Safari", "safari", "webkit", "120.0", ["https:", "http:"]),
        ("com.brave.Browser", "brave", "chromium", "1.75.181", ["https:"]),
        ("net.librewolf.librewolf", "librewolf", "gecko", "120.0", ["https:"]),
        ("org.mozilla.librewolf", "librewolf", "gecko", "120.0", ["https:"]),
        ("org.servo.Servo", "servo", "unknown", "120.0", ["https:"]),
    ],
)
def test_default_app(
    app_dir: Path, bundle_id: str, browser_type: str, engine: str, version: str, schemes: list[str]
) -> None:
    contents = app_dir / "Contents"
    plist = {
        "CFBundleIdentifier": bundle_id,
        "CFBundleExecutable": "browser",
        "CFBundleDisplayName": "Custom Browser",
        "CFBundleShortVersionString": "120.0",
        "CFBundleVersion": "175.181",
    }
    (contents / "Info.plist").write_bytes(plistlib.dumps(plist, fmt=plistlib.FMT_BINARY))
    responses = [f"{app_dir}\n"] if len(schemes) == 1 else ["\n", f"{app_dir}\n"]
    with patch("subprocess.check_output", side_effect=responses) as query:
        result = osx.get_default()

    assert [call.args[0][-1] for call in query.call_args_list] == schemes
    assert result is not None
    assert result["browser_type"] == browser_type
    assert result["engine"] == engine
    assert result["display_name"] == "Custom Browser"
    assert result["version"] == version
    assert Path(result["path"]) == (app_dir if browser_type == "safari" else contents / "MacOS" / "browser")


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(None, id="missing"),
        pytest.param(b"invalid", id="invalid"),
        pytest.param(plistlib.dumps(["unexpected"]), id="non-dictionary"),
        pytest.param(b'<?xml version="1.0"?><plist>', id="truncated-xml"),
        pytest.param(b"<plist><key>x</key></plist>", id="misplaced-key"),
        pytest.param(b"<plist><dict><key>x</key><date>bad</date></dict></plist>", id="invalid-date"),
        pytest.param(b'<?xml version="1.0" encoding="unknown-encoding"?><plist/>', id="unknown-encoding"),
        pytest.param(plistlib.dumps({"CFBundleIdentifier": "com.apple.Safari"}), id="missing-executable"),
        pytest.param(plistlib.dumps({"CFBundleIdentifier": "unknown", "CFBundleExecutable": "browser"}), id="unknown"),
        pytest.param(plistlib.dumps({"CFBundleIdentifier": 1, "CFBundleExecutable": "browser"}), id="invalid-id"),
    ],
)
def test_unrecognized_https_app(app_dir: Path, data: bytes | None) -> None:
    if data is not None:
        (app_dir / "Contents" / "Info.plist").write_bytes(data)
    with patch("subprocess.check_output", return_value=str(app_dir)) as query:
        assert osx.get_default() is None
        query.assert_called_once()


def test_special_plist_is_never_opened(app_dir: Path) -> None:
    plist = app_dir / "Contents" / "Info.plist"
    if hasattr(os, "mkfifo"):
        os.mkfifo(plist)
    else:
        plist.mkdir()
    with (
        patch("subprocess.check_output", return_value=str(app_dir)),
        patch("builtins.open", side_effect=AssertionError),
        patch("io.open", side_effect=AssertionError),
    ):
        assert osx.get_default() is None


def test_deeply_nested_plist(app_dir: Path) -> None:
    (app_dir / "Contents" / "Info.plist").touch()
    with (
        patch("subprocess.check_output", return_value=str(app_dir)),
        patch("plistlib.load", side_effect=RecursionError) as load,
    ):
        assert osx.get_default() is None
        load.assert_called_once()


def _firefox_plist(app_dir: Path, executable: str | int) -> None:
    data = {"CFBundleIdentifier": "org.mozilla.firefox", "CFBundleExecutable": executable}
    (app_dir / "Contents" / "Info.plist").write_bytes(plistlib.dumps(data))


def test_invalid_executable(app_dir: Path) -> None:
    outside = app_dir.parent / "outside"
    outside.touch()
    outside.chmod(0o755)
    (app_dir / "Contents" / "MacOS" / "folder").mkdir()
    for name in (1, "", "missing", "folder", "../MacOS/browser", "../../../outside", str(outside)):
        _firefox_plist(app_dir, name)
        with patch("subprocess.check_output", return_value=str(app_dir)):
            assert osx.get_default() is None, name


@pytest.mark.skipif(sys.platform == "win32", reason="requires POSIX execute bits")
def test_non_executable_file(app_dir: Path) -> None:
    _firefox_plist(app_dir, "browser")
    (app_dir / "Contents" / "MacOS" / "browser").chmod(0o644)
    with patch("subprocess.check_output", return_value=str(app_dir)):
        assert osx.get_default() is None


@pytest.mark.skipif(sys.platform == "win32", reason="creating symlinks requires privileges on Windows")
def test_symlinked_app_and_executable(app_dir: Path) -> None:
    alias = app_dir.parent / "Alias.app"
    alias.symlink_to(app_dir, target_is_directory=True)
    link = alias / "Contents" / "MacOS" / "launcher"
    link.symlink_to("browser")
    _firefox_plist(app_dir, "launcher")
    with patch("subprocess.check_output", return_value=str(alias)):
        result = osx.get_default()
        assert result is not None and result["path"] == str(link)

        outside = app_dir.parent / "outside"
        outside.touch()
        outside.chmod(0o755)
        link.unlink()
        link.symlink_to(outside)
        assert osx.get_default() is None


def test_no_handler() -> None:
    with patch("subprocess.check_output", return_value="\n") as query:
        assert osx.get_default() is None
        assert [call.args[0][-1] for call in query.call_args_list] == ["https:", "http:"]


@pytest.mark.parametrize(
    "error",
    [FileNotFoundError(), subprocess.CalledProcessError(1, "osascript"), subprocess.TimeoutExpired("osascript", 5)],
)
def test_query_error(error: Exception) -> None:
    with patch("subprocess.check_output", side_effect=error) as query:
        assert osx.get_default() is None
        query.assert_called_once()


@pytest.mark.skipif(sys.platform != "darwin" or os.getenv("GITHUB_ACTIONS") != "true", reason="macOS CI only")
def test_native_macos_default() -> None:
    # Query AppKit directly with Swift to check the JXA bridge against a full URL.
    script = """
        import AppKit
        for address in ["https://example.org/", "http://example.org/"] {
            guard let url = URL(string: address),
                  let app = NSWorkspace.shared.urlForApplication(toOpen: url) else { continue }
            let bundle = Bundle(url: app)
            print(bundle?.bundleIdentifier ?? "")
            print(app.path)
            print(bundle?.executableURL?.path ?? "")
            break
        }
    """
    lines = subprocess.check_output(["/usr/bin/swift", "-e", script], text=True, timeout=120).splitlines()
    result = get_default()
    if not lines:
        assert result is None
        return

    bundle_id, app, executable = lines
    # Keep an independent expectation for the browsers installed on GitHub's runners.
    supported = {identifier.casefold(): browser for browser, identifier, _ in osx.OSX_BROWSER_BUNDLE_LIST}
    expected = {
        "com.apple.safari": "safari",
        "com.google.chrome": "chrome",
        "com.google.chrome.for.testing": "chrome-test",
        "com.microsoft.edgemac": "msedge",
        "org.mozilla.firefox": "firefox",
    }.get(bundle_id.casefold(), supported.get(bundle_id.casefold()))
    if expected is None:
        assert result is None
        return
    assert result is not None
    assert result["browser_type"] == expected
    assert Path(result["path"]).samefile(app if expected.startswith("safari") else executable)
