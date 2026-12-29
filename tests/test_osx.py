import os
import plistlib
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from browsers import osx


def test_indexed_and_unindexed_apps(tmp_path: Path) -> None:
    def app(name: str, data: bytes) -> Path:
        contents = tmp_path / f"{name}.app" / "Contents"
        executable = contents / "MacOS" / name
        executable.parent.mkdir(parents=True)
        executable.touch()
        executable.chmod(0o755)
        plist = contents / "Info.plist"
        plist.write_bytes(data)
        return plist

    indexed = app("Chrome", plistlib.dumps({"CFBundleIdentifier": "com.google.chrome", "CFBundleExecutable": "Chrome"}))
    stale = app("Stale", plistlib.dumps({"CFBundleIdentifier": "com.example.other", "CFBundleExecutable": "Stale"}))
    broken = app("Broken", b'<?xml version="1.0"?><plist>')
    bad_date = app("Date", b"<plist><dict><key>date</key><date>broken</date></dict></plist>")
    bad_version = app(
        "Brave",
        plistlib.dumps(
            {"CFBundleIdentifier": "com.brave.Browser", "CFBundleExecutable": "Brave", "CFBundleVersion": 1}
        ),
    )
    missing = app("Firefox", plistlib.dumps({"CFBundleIdentifier": "org.mozilla.firefox"}))
    unindexed = app(
        "Safari", plistlib.dumps({"CFBundleIdentifier": "com.apple.Safari", "CFBundleExecutable": "Safari"})
    )

    paths = [broken, bad_date, bad_version, missing, unindexed, indexed]
    matches = os.fsencode(f"{indexed.parents[1]}\0{stale.parents[1]}\0")
    with (
        patch.object(osx, "sys", platform="darwin"),
        patch("subprocess.check_output", return_value=matches) as query,
        patch("glob.glob", return_value=[str(path) for path in paths]),
    ):
        results = list(osx.browsers())

    query.assert_called_once()
    command = query.call_args.args[0]
    assert command[:2] == ["/usr/bin/mdfind", "-0"]
    predicates = command[2].split(" || ")
    assert 'kMDItemCFBundleIdentifier == "com.google.Chrome"c' in predicates
    assert 'kMDItemCFBundleIdentifier == "org.mozilla.pale moon"c' in predicates
    assert osx.OSX_BROWSER_BUNDLE_DICT["com.google.Chrome"][0] == "chrome"
    assert [browser["browser_type"] for browser in results] == ["chrome", "safari"]
    assert [browser["engine"] for browser in results] == ["chromium", "webkit"]
    assert Path(results[0]["path"]) == indexed.parent / "MacOS" / "Chrome"
    assert Path(results[1]["path"]) == unindexed.parents[1]


@pytest.mark.skipif(sys.platform != "darwin" or os.getenv("GITHUB_ACTIONS") != "true", reason="macOS CI only")
def test_spotlight_finds_indexed_chrome() -> None:
    chrome = "/Applications/Google Chrome.app"
    query = 'kMDItemCFBundleIdentifier == "com.google.Chrome"'
    indexed = subprocess.check_output(["/usr/bin/mdfind", "-0", query], timeout=5)
    if os.fsencode(chrome) not in indexed.split(b"\0"):
        pytest.skip("Chrome is not indexed")

    # The /Applications fallback would hide an invalid Spotlight query.
    with patch("glob.glob", return_value=[]):
        assert chrome in osx._app_directories()


@pytest.mark.parametrize(
    "error",
    [FileNotFoundError(), subprocess.TimeoutExpired("mdfind", 5), subprocess.CalledProcessError(1, "mdfind")],
)
def test_spotlight_failure_falls_back_to_applications(error: Exception) -> None:
    with (
        patch("subprocess.check_output", side_effect=error),
        patch("glob.glob", return_value=["/Applications/Safari.app/Contents/Info.plist"]),
    ):
        assert list(osx._app_directories()) == ["/Applications/Safari.app"]


@pytest.mark.skipif(sys.platform == "win32", reason="creating symlinks requires privileges on Windows")
def test_safari_aliases_are_listed_once(tmp_path: Path) -> None:
    app = tmp_path / "Cryptex" / "Safari.app"
    executable = app / "Contents" / "MacOS" / "Safari"
    executable.parent.mkdir(parents=True)
    executable.touch()
    executable.chmod(0o755)
    plist = {"CFBundleIdentifier": "com.apple.Safari", "CFBundleExecutable": "Safari"}
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps(plist))
    alias = tmp_path / "Safari.app"
    alias.symlink_to(app, target_is_directory=True)
    paths = [str(tmp_path / "Deleted.app"), str(app), str(alias)]
    with patch.object(osx, "sys", platform="darwin"), patch.object(osx, "_app_directories", return_value=paths):
        results = list(osx.browsers())
    assert [browser["path"] for browser in results] == [str(app)]
