import sys
from pathlib import Path

import pytest


@pytest.fixture
def system_browser_dirs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Use system desktop entries for tests that assert the runner's installation paths."""
    if sys.platform == "linux":
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.delenv("XDG_DATA_HOME", raising=False)
        monkeypatch.delenv("XDG_DATA_DIRS", raising=False)
