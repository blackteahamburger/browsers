import os

import pytest


def require_browser(path: str) -> None:
    """Require the expected installation on GitHub runners, but allow local machines to lack it."""
    if os.getenv("GITHUB_ACTIONS") != "true" and not os.path.exists(path):
        pytest.skip(f"Browser not installed at {path}")
