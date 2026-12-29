import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from browsers import Browser, get, get_default, linux

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="linux-only")


def test_default_desktop_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "user"
    system = tmp_path / "system"
    monkeypatch.setenv("XDG_DATA_HOME", str(home))
    monkeypatch.setenv("XDG_DATA_DIRS", str(system))
    for root, desktop_id in [(system, "chosen.desktop"), (home, "other.desktop"), (home, "chosen.desktop")]:
        directory = root / "applications"
        directory.mkdir(parents=True, exist_ok=True)
        binary = root / f"browser {desktop_id}"
        binary.touch()
        binary.chmod(0o755)
        (directory / desktop_id).write_text(
            "[Desktop Entry]\nName=Google Chrome\nGenericName=Web Browser\n"
            f'TryExec="{binary}"\nExec="{binary}" --flag %U\n',
            encoding="utf-8",
        )

    with (
        patch("subprocess.check_output", return_value="chosen.desktop\n") as query,
        patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout="Google Chrome 120.1\n")) as run,
    ):
        path = str(home / "browser chosen.desktop")
        assert get_default() == Browser(
            browser_type="chrome", engine="chromium", display_name="Google Chrome", path=path, version="120.1"
        )
        assert query.call_args.args[0] == ["xdg-settings", "get", "default-web-browser"]
        run.assert_called_once_with([path, "--version"], cwd=None, capture_output=True, text=True, timeout=5)


def test_default_without_discovery_categories(tmp_path: Path) -> None:
    entry = tmp_path / "browser.desktop"
    entry.write_text(
        "[Desktop Entry]\nType=Application\nName=Microsoft Edge\nMimeType=x-scheme-handler/https;\n"
        f'Exec="{sys.executable}" %u\n',
        encoding="utf-8",
    )
    with (
        patch.object(linux, "_application_dirs", return_value=[str(tmp_path)]),
        patch("subprocess.check_output", return_value=entry.name),
    ):
        result = get_default()
        assert result and result["browser_type"] == "msedge" and result["path"] == sys.executable
        assert list(linux.browsers()) == []


def test_default_without_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HOME", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    entry = tmp_path / "applications" / "browser.desktop"
    entry.parent.mkdir()
    entry.write_text("[Desktop Entry]\nName=Firefox\nCategories=WebBrowser;\nExec=/bin/true\n", encoding="utf-8")
    with patch("pwd.getpwuid", side_effect=KeyError), patch("subprocess.check_output", return_value=entry.name):
        result = get_default()
        assert result and result["path"] == "/bin/true"


@pytest.mark.parametrize(
    "responses,scheme",
    [
        ([FileNotFoundError(), "vendor-firefox.desktop"], "https"),
        ([subprocess.TimeoutExpired("xdg-settings", 5), "", "vendor-firefox.desktop"], "http"),
    ],
)
def test_mime_fallback(tmp_path: Path, responses: list[object], scheme: str) -> None:
    vendor = tmp_path / "vendor"
    vendor.mkdir()
    (vendor / "firefox.desktop").write_text(
        f'[Desktop Entry]\nName=Firefox\nCategories=WebBrowser;\nExec="{sys.executable}" %u', encoding="utf-8"
    )
    with (
        patch.object(linux, "_application_dirs", return_value=[str(tmp_path)]),
        patch("subprocess.check_output", side_effect=responses) as query,
        patch("subprocess.run", side_effect=subprocess.TimeoutExpired("firefox", 5)),
    ):
        expected = Browser(
            browser_type="firefox", engine="gecko", path=sys.executable, display_name="Firefox", version=""
        )
        assert get_default() == expected
        assert get("firefox") == expected
        assert query.call_args.args[0] == ["xdg-mime", "query", "default", f"x-scheme-handler/{scheme}"]


@pytest.mark.parametrize(
    "output",
    [
        "",
        "../evil.desktop",
        "/tmp/evil.desktop",
        "one.desktop\ntwo.desktop",
        subprocess.CalledProcessError(1, "xdg-settings"),
    ],
)
def test_no_desktop_id(output: str | Exception) -> None:
    with (
        patch("subprocess.check_output", side_effect=[output] * 3),
        patch.object(linux, "_application_dirs") as directories,
    ):
        assert get_default() is None
        directories.assert_not_called()


@pytest.mark.parametrize(
    "entry",
    [None, "broken", "[Desktop Action open]", "[Desktop Entry]\nName=Other\nCategories=WebBrowser;\nExec=other"],
)
def test_unresolved_default(tmp_path: Path, entry: str | None) -> None:
    if entry is not None:
        (tmp_path / "chosen.desktop").write_text(entry, encoding="utf-8")
    with (
        patch.object(linux, "_application_dirs", return_value=[str(tmp_path)]),
        patch("subprocess.check_output", return_value="chosen.desktop") as query,
    ):
        assert get_default() is None
        query.assert_called_once()


@pytest.mark.parametrize("symlink", [False, True])
def test_flatpak(tmp_path: Path, symlink: bool) -> None:
    applications = tmp_path / "share" / "applications"
    applications.mkdir(parents=True)
    (applications / "org.mozilla.firefox.desktop").write_text(
        "[Desktop Entry]\nName=Firefox\nCategories=WebBrowser;\nX-Flatpak=org.mozilla.firefox", encoding="utf-8"
    )
    path = tmp_path / "bin" / "org.mozilla.firefox"
    path.parent.mkdir()
    path.touch()
    path.chmod(0o755)
    directories = [str(applications)]
    if symlink:
        user = tmp_path / "user" / "share" / "applications"
        user.mkdir(parents=True)
        desktop_id = "org.mozilla.firefox.desktop"
        (user / desktop_id).symlink_to(applications / desktop_id)
        directories.insert(0, str(user))
    with (
        patch.object(linux, "_application_dirs", return_value=directories),
        patch("subprocess.check_output", return_value="org.mozilla.firefox.desktop"),
        patch("subprocess.run", side_effect=OSError()),
    ):
        result = get_default()
        assert result is not None
        assert result["path"] == str(path)
        assert list(linux.browsers()) == [result]
        path.chmod(0o644)
        assert get_default() is None


@pytest.mark.parametrize("hidden", [False, True])
def test_first_desktop_id_masks_lower_priority_copies(tmp_path: Path, hidden: bool) -> None:
    user = tmp_path / "user"
    system = tmp_path / "system"
    (user / "vendor").mkdir(parents=True)
    system.mkdir()
    desktop_id = "vendor-browser.desktop"
    entry = f"[Desktop Entry]\nCategories=WebBrowser;\nExec={sys.executable} %u\n"
    (user / "vendor" / "browser.desktop").write_text(
        entry + f"Name=Firefox\nHidden={str(hidden).lower()}\n", encoding="utf-8"
    )
    (system / desktop_id).write_text(entry + "Name=Chromium\n", encoding="utf-8")
    with (
        patch.object(linux, "_application_dirs", return_value=[str(user), str(system)]),
        patch("subprocess.check_output", return_value=desktop_id),
        patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout="1.2")) as run,
    ):
        expected = Browser(
            browser_type="firefox", engine="gecko", path=sys.executable, display_name="Firefox", version="1.2"
        )
        assert list(linux.browsers()) == ([] if hidden else [expected])
        assert get_default() == (None if hidden else expected)
        assert run.call_count == (0 if hidden else 2)
