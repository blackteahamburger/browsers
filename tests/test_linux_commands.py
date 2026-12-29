import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from browsers import Browser, browsers, get, get_default, launch, linux

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="linux-only")


@pytest.fixture
def desktop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    applications = tmp_path / "applications"
    applications.mkdir()
    entry = applications / "browser.desktop"
    monkeypatch.setattr(linux, "_application_dirs", lambda: [str(applications)])
    monkeypatch.setattr(linux, "_default_desktop_id", lambda: entry.name)
    monkeypatch.chdir(tmp_path)
    return entry


def write_command(entry: Path, command: str, name: str = "Firefox") -> None:
    entry.write_text(
        f"[Desktop Entry]\nName={name}\nCategories=WebBrowser;\nExec={command} %u\n",
        encoding="utf-8",
    )


def test_duplicate_commands_are_probed_once_per_scan(desktop: Path, tmp_path: Path) -> None:
    write_command(desktop, "env PROFILE=one /bin/echo")
    write_command(desktop.with_name("alias.desktop"), "env PROFILE=one /bin/echo", "Firefox Web Browser")
    write_command(desktop.with_name("other.desktop"), "env PROFILE=two /bin/echo")
    work = desktop.with_name("work.desktop")
    write_command(work, "env PROFILE=one /bin/echo")
    with work.open("a", encoding="utf-8") as f:
        f.write(f"Path={tmp_path}\n")
    with patch.object(linux, "_get_version", return_value="1.0") as version:
        records = list(browsers())
        assert sorted(b["display_name"] for b in records) == ["Firefox"] * 3 + ["Firefox Web Browser"]
        assert all(b["version"] == "1.0" for b in records)
        assert version.call_count == 3
        version.return_value = "2.0"
        assert get_default() == Browser(
            browser_type="firefox", engine="gecko", display_name="Firefox", path="/bin/echo", version="2.0"
        )


def test_failed_version_probe(desktop: Path, tmp_path: Path) -> None:
    binary = tmp_path / "browser"
    binary.write_text("#!/bin/sh\necho 'Missing libx.so.2'\nexit 1\n", encoding="utf-8")
    binary.chmod(0o755)
    write_command(desktop, "./browser")
    assert get_default() == Browser(
        browser_type="firefox", engine="gecko", display_name="Firefox", path=str(binary), version=""
    )


@pytest.mark.parametrize(
    "options,kept",
    [
        ("-i", ""),
        ("--ignore-environment", ""),
        ("-", ""),
        ("-i --", ""),
        ("-- -", ""),
        ("-iuPATH", ""),
        ("-u REMOVE_ME", "parent"),
        ("--unset=PATH --unset=REMOVE_ME --", "parent"),
    ],
)
def test_env_for_discovery_and_launch(
    desktop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, options: str, kept: str
) -> None:
    # Two installs share a name. Only the selected one checks the environment and records its arguments.
    monkeypatch.setenv("REMOVE_ME", "parent")
    monkeypatch.setenv("KEEP_ME", "parent")
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.defpath}")
    wrong = tmp_path / "review-browser"
    wrong.write_text("#!/bin/sh\necho 1.0\n", encoding="utf-8")
    wrong.chmod(0o755)
    target = tmp_path / "other installation"
    target.mkdir()
    binary = target / wrong.name
    binary.write_text(
        """#!/bin/sh
[ -z "$REMOVE_ME" ] && [ "$PROFILE" = "two words" ] || exit 1
if [ "$1" = "--version" ]; then
    echo "Firefox 2.0"
else
    echo "$KEEP_ME|$@" > "$RECORD"
fi
""",
        encoding="utf-8",
    )
    binary.chmod(0o755)
    record = tmp_path / "args"
    write_command(desktop, f'env {options} "PROFILE=two words" "PATH={target}" "RECORD={record}" review-browser')
    expected = Browser(browser_type="firefox", engine="gecko", display_name="Firefox", path=str(binary), version="2.0")
    assert get_default() == get("firefox", "2.*") == expected
    process = launch("firefox", version="2.*", args=["--private-window"], url="https://example.org")
    assert process is not None
    assert process.wait(timeout=5) == 0
    assert record.read_text().strip() == f"{kept}|--private-window https://example.org"
    assert os.environ["REMOVE_ME"] == "parent"


@pytest.mark.parametrize("options", [[], ["-a", "PATH"], ["--argv0=name=value"]])
def test_env_lookup_uses_parent_path_without_a_helper(
    desktop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, options: list[str]
) -> None:
    program = tmp_path / "firefox "
    program.symlink_to(sys.executable)
    monkeypatch.setenv("PATH", str(tmp_path))
    # Check forwarding even on systems where env does not yet support -a.
    write_command(desktop, f'/usr/bin/env {" ".join(options)} BAMF_DESKTOP_FILE_HINT=%k "firefox " --flag')
    with (
        patch("subprocess.Popen", side_effect=AssertionError),
        patch.object(linux, "_get_version", return_value="") as version,
    ):
        result = get_default()
        assert result is not None and result["path"] == str(program)
        version.assert_called_once_with(
            ("/usr/bin/env", *options, f"BAMF_DESKTOP_FILE_HINT={desktop}", str(program)), None
        )


def test_env_does_not_fall_back_to_another_executable(desktop: Path, tmp_path: Path) -> None:
    broken = tmp_path / "browser"
    broken.write_text(f"#!{tmp_path}/missing-interpreter\n", encoding="utf-8")
    broken.chmod(0o755)
    (desktop.parent / "browser").symlink_to(sys.executable)
    write_command(desktop, f'env "PATH={tmp_path}:{desktop.parent}" browser')
    result = get_default()
    assert result and result["path"] == str(broken) and result["version"] == ""
    process = launch("firefox", args=["--version"])
    assert process is not None and process.wait(timeout=5) != 0


def test_env_rejects_ambiguous_path_with_equals(desktop: Path, tmp_path: Path) -> None:
    directory = tmp_path / "bin=1"
    directory.mkdir()
    (directory / "browser").symlink_to(sys.executable)
    write_command(desktop, "env PATH=bin=1:bin browser")
    assert get_default() is None


@pytest.mark.parametrize(
    "command",
    [
        "/missing/browser --profile /bin/echo",
        "env -i missing-browser --profile /bin/echo",
        "env -i review-browser",
        "env --ignore-environment review-browser",
        "env -u PATH review-browser",
        "env --unset=PATH review-browser",
        "env -iuPATH review-browser",
        "env -u A=B /bin/echo",
        "env --unset= /bin/echo",
        "env -C missing /bin/echo",
        "env --chdir= /bin/echo",
        "env -a review-browser",
        "env --unsupported /bin/echo",
        "env --ignore-environment=yes /bin/echo",
        "env -S 'review-browser --flag' /bin/echo",
        "env",
        "env VAR=1",
        "env =broken /bin/echo",
        "env -i env /bin/echo",
        "env -i kfmclient /bin/echo",
        "/usr/bin/env /usr/bin/env -i /bin/echo",
        "env VALUE=bad\x00value /bin/echo",
        "kfmclient /bin/echo",
        "/missing/env /bin/echo",
        "./not-executable /bin/echo",
        "./directory /bin/echo",
        "",
    ],
)
def test_unresolvable_command_never_runs_an_argument(
    desktop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    (tmp_path / "not-executable").touch(mode=0o644)
    (tmp_path / "directory").mkdir()
    (tmp_path / "review-browser").touch(mode=0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.defpath}")
    write_command(desktop, command)
    with patch("subprocess.Popen", side_effect=AssertionError):
        assert get_default() is None
        assert list(browsers()) == []
        assert launch("firefox") is None


@pytest.mark.parametrize("prefix", ["", "env -i PATH=. "])
@pytest.mark.parametrize("field", ["%u", "%U", "%f", "%F"])
def test_url_and_file_fields_are_not_programs(
    desktop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prefix: str, field: str
) -> None:
    program = tmp_path / field
    program.symlink_to(sys.executable)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.defpath}")
    write_command(desktop, f"{prefix}{field} /bin/echo")
    with patch("subprocess.Popen", side_effect=AssertionError):
        assert get_default() is None
        assert launch("firefox") is None

    # An escaped percent sign still allows a literal filename such as "%u".
    write_command(desktop, f"{prefix}%{field}")
    result = get_default()
    assert result is not None and result["path"] == str(program)


@pytest.mark.parametrize("prefix", ["", "env -i PROFILE=testing "])
def test_tryexec_is_an_installation_check(desktop: Path, tmp_path: Path, prefix: str) -> None:
    check = tmp_path / "check with spaces"
    binary = tmp_path / "actual"
    binary.write_text('#!/bin/sh\necho "Firefox 4.0"\n', encoding="utf-8")
    binary.chmod(0o755)
    write_command(desktop, f'{prefix}"{binary}"')
    with desktop.open("a", encoding="utf-8") as f:
        f.write(f"TryExec={check}\n")
    with patch("subprocess.run") as run:
        assert get_default() is None
        run.assert_not_called()

    check.symlink_to("/bin/false")
    assert get_default() == Browser(
        browser_type="firefox", engine="gecko", path=str(binary), display_name="Firefox", version="4.0"
    )
    binary.unlink()
    assert get_default() is None


def test_tryexec_uses_parent_path(desktop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    check = tmp_path / "install-check"
    check.symlink_to("/bin/true")
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.defpath}")
    write_command(desktop, f'env -i "{sys.executable}"')
    with desktop.open("a", encoding="utf-8") as f:
        f.write(f"TryExec={check.name}\n")
    result = get_default()
    assert result is not None and result["path"] == sys.executable


@pytest.mark.parametrize("wrapper", ["env", "/usr/bin/env"])
def test_tryexec_env_is_not_the_browser(desktop: Path, wrapper: str) -> None:
    desktop.write_text(f"[Desktop Entry]\nName=Firefox\nCategories=WebBrowser;\nTryExec={wrapper}\n", encoding="utf-8")
    with patch("subprocess.run") as run:
        run.return_value.stdout = "env 1.0"
        assert get_default() is None
        run.assert_not_called()

    with desktop.open("a", encoding="utf-8") as f:
        f.write(f'Exec=env -i "{sys.executable}" %u\n')
    result = get_default()
    assert result is not None and result["path"] == sys.executable


def test_missing_tryexec_env(desktop: Path) -> None:
    write_command(desktop, "env -i /bin/echo")
    with desktop.open("a", encoding="utf-8") as f:
        f.write("TryExec=/missing/env\n")
    assert get_default() is None


@pytest.mark.parametrize("prefix", ["", "env "])
def test_symlink_parent_is_not_collapsed(desktop: Path, tmp_path: Path, prefix: str) -> None:
    nested = tmp_path / "elsewhere" / "nested"
    nested.mkdir(parents=True)
    (tmp_path / "link").symlink_to(nested)
    actual = nested.parent / "browser"
    actual.symlink_to(sys.executable)
    (tmp_path / "browser").symlink_to("/bin/false")
    write_command(desktop, f"{prefix}./link/../browser")
    result = get_default()
    assert result is not None and actual.samefile(result["path"])


@pytest.mark.parametrize(
    "command,subdir,cwd",
    [
        ("./ff", ".", "."),
        ("ff", "bin", "."),
        ("env ff", "bin", "."),
        ("env PATH=. ff", ".", "."),
        ("env -i PATH= ff", ".", "."),
        ("env PATH=. PATH=bin ff", "bin", "."),
        ('env -i PATH="bin=1" ff', "bin=1", "."),
        ('env -C "other dir" ./ff', "other dir", "other dir"),
        ('env --chdir="other dir" PATH=. ff', "other dir", "other dir"),
    ],
)
def test_desktop_path_for_version_and_launch(
    desktop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str, subdir: str, cwd: str
) -> None:
    monkeypatch.setenv("PATH", f"bin{os.pathsep}{os.defpath}")
    base = tmp_path / "working directory:1"
    target = base / subdir / "ff"
    target.parent.mkdir(parents=True, exist_ok=True)
    # A different program would be found if lookup used the parent cwd or split the directory at a colon.
    for directory in (tmp_path, tmp_path / "bin", base / "bin"):
        directory.mkdir(exist_ok=True)
        if directory != target.parent:
            (directory / "ff").symlink_to("/bin/false")
    target.write_text(
        """#!/bin/sh
if [ "$1" = "--version" ]; then
    echo 'Firefox 8.0'
else
    echo "$@" > launched
fi
""",
        encoding="utf-8",
    )
    target.chmod(0o755)
    write_command(desktop, command)
    with desktop.open("a", encoding="utf-8") as f:
        f.write(f"Path={base}\n")
    expected = Browser(browser_type="firefox", engine="gecko", path=str(target), display_name="Firefox", version="8.0")
    assert get_default() == get("firefox", "8.*") == expected
    process = launch("firefox", args=["--private"])
    assert process is not None and process.wait(timeout=5) == 0
    assert (base / cwd / "launched").read_text().strip() == "--private"
    assert Path.cwd() == tmp_path


@pytest.mark.parametrize("directory", ["/missing/dir", "/bin/echo", "bad\x00dir"])
def test_unusable_desktop_path(desktop: Path, directory: str) -> None:
    write_command(desktop, "/bin/echo")
    with desktop.open("a", encoding="utf-8") as f:
        f.write(f"Path={directory}\n")
    with patch("subprocess.run", side_effect=AssertionError), patch("subprocess.Popen", side_effect=AssertionError):
        assert get_default() is None
        assert launch("firefox") is None


def test_env_desktop_fields(desktop: Path, tmp_path: Path) -> None:
    entry = desktop.with_name("browser name %c.desktop")
    binary = tmp_path / "browser"
    binary.write_text(
        """#!/bin/sh
[ "$HINT" = "$EXPECTED_FILE" ] && [ "$PERCENT" = "100%" ] && [ "$NAME" = Firefox ] || exit 1
if [ "$1" = --version ]; then
    echo "Firefox 6.0"
else
    echo "$HINT" > hint
fi
""",
        encoding="utf-8",
    )
    binary.chmod(0o755)
    write_command(entry, "env HINT=%k PERCENT=100%% NAME=%c ./browser --extra-flag")
    with (
        patch.object(linux, "_default_desktop_id", return_value=entry.name),
        patch.dict(os.environ, EXPECTED_FILE=str(entry)),
    ):
        result = get_default()
        assert result is not None and result["version"] == "6.0"
        process = launch("firefox", version="6.*")
        assert process is not None and process.wait(timeout=5) == 0
        assert (tmp_path / "hint").read_text().strip() == str(entry)
