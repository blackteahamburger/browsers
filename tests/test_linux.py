import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from browsers import Browser, linux

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="linux-only")


@pytest.mark.parametrize(
    "data",
    [
        b"missing section header",
        b"\xff",
        b"[Desktop Entry]\nCategories=WebBrowser;\nExec=firefox",
        b"[Desktop Entry]\nName=Firefox\nCategories=WebBrowser;",
        b'[Desktop Entry]\nName=Firefox\nCategories=WebBrowser;\nExec="firefox',
    ],
    ids=["invalid-config", "invalid-utf8", "missing-name", "missing-command", "unmatched-quote"],
)
def test_bad_desktop_entry_does_not_break_discovery(tmp_path: Path, data: bytes) -> None:
    bad = tmp_path / "bad"
    good = tmp_path / "good"
    bad.mkdir()
    good.mkdir()
    (bad / "broken.desktop").write_bytes(data)
    (good / "firefox.desktop").write_text(
        "[Desktop Entry]\nName=Firefox\nCategories=Network;WebBrowser;\n"
        f'Exec=/usr/bin/env BAMF_DESKTOP_FILE_HINT=hint "{sys.executable}" %u',
        encoding="utf-8",
    )
    with (
        patch.object(linux, "_application_dirs", return_value=[str(bad), str(good)]),
        patch.object(linux, "_get_version", return_value="128.0"),
    ):
        assert list(linux.browsers()) == [
            Browser(
                browser_type="firefox", engine="gecko", path=sys.executable, display_name="Firefox", version="128.0"
            )
        ]


def test_application_dirs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", "/user/data")
    monkeypatch.setenv("XDG_DATA_DIRS", "/opt/share:relative::/user/data/:/usr/share")
    monkeypatch.setattr(linux, "EXTRA_DATA_DIRS", ("/usr/share", "/snap"))
    assert list(linux._application_dirs()) == [
        "/user/data/applications",
        "/opt/share/applications",
        "/usr/share/applications",
        "/snap/applications",
    ]


def test_default_application_dirs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", "/user")
    monkeypatch.setenv("XDG_DATA_HOME", "relative")
    monkeypatch.setenv("XDG_DATA_DIRS", "")
    assert list(linux._application_dirs()) == [
        "/user/.local/share/applications",
        "/usr/local/share/applications",
        "/usr/share/applications",
        "/var/lib/snapd/desktop/applications",
        "/user/.local/share/flatpak/exports/share/applications",
        "/var/lib/flatpak/exports/share/applications",
    ]


def test_absolute_env_wrapper(tmp_path: Path) -> None:
    entry = tmp_path / "wrapped.desktop"
    entry.write_text(
        "[Desktop Entry]\nName=Firefox\nCategories=WebBrowser;\n"
        f'Exec=/usr/bin/env BAMF_DESKTOP_FILE_HINT=hint "{sys.executable}" %u',
        encoding="utf-8",
    )
    with patch.object(linux, "_application_dirs", return_value=[str(tmp_path)]):
        [result] = linux.browsers()
    assert result["path"] == sys.executable


def test_missing_flatpak_export(tmp_path: Path) -> None:
    applications = tmp_path / "share" / "applications"
    applications.mkdir(parents=True)
    (applications / "removed.desktop").write_text(
        "[Desktop Entry]\nName=Firefox\nCategories=WebBrowser;\nX-Flatpak=org.mozilla.firefox", encoding="utf-8"
    )
    with patch.object(linux, "_application_dirs", return_value=[str(applications)]), patch("subprocess.run") as run:
        assert list(linux.browsers()) == []
        run.assert_not_called()


def test_skip_special_desktop_files(tmp_path: Path) -> None:
    vendor = tmp_path / "vendor"
    vendor.mkdir()
    pipe = vendor / "pipe.desktop"
    if sys.platform == "linux":
        os.mkfifo(pipe)
    (tmp_path / "link.desktop").symlink_to(pipe)
    # Check the iterator before trying to read any file, so a regression cannot block pytest.
    with patch.object(linux, "_application_dirs", return_value=[str(tmp_path)]):
        assert list(linux._desktop_files()) == []
