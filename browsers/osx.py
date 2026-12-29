import glob
import os
import plistlib
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from xml.parsers.expat import ExpatError

from .common import Browser, _get_engine

OSX_BROWSER_BUNDLE_LIST = (
    # browser name, bundle ID, version string
    ("basilisk", "org.mozilla.basilisk", "CFBundleShortVersionString"),
    ("brave", "com.brave.Browser", "CFBundleVersion"),
    ("brave-beta", "com.brave.Browser.beta", "CFBundleVersion"),
    ("brave-dev", "com.brave.Browser.dev", "CFBundleVersion"),
    ("brave-nightly", "com.brave.Browser.nightly", "CFBundleVersion"),
    ("chrome", "com.google.Chrome", "CFBundleShortVersionString"),
    ("chrome-beta", "com.google.Chrome.beta", "CFBundleShortVersionString"),
    ("chrome-canary", "com.google.Chrome.canary", "CFBundleShortVersionString"),
    ("chrome-dev", "com.google.Chrome.dev", "CFBundleShortVersionString"),
    ("chrome-test", "com.google.chrome.for.testing", "CFBundleShortVersionString"),
    ("chromium", "org.chromium.Chromium", "CFBundleShortVersionString"),
    ("duckduckgo", "com.duckduckgo.macos.browser", "CFBundleShortVersionString"),
    ("epic", "com.hiddenreflex.Epic", "CFBundleShortVersionString"),
    ("firefox", "org.mozilla.firefox", "CFBundleShortVersionString"),
    ("firefox-developer", "org.mozilla.firefoxdeveloperedition", "CFBundleShortVersionString"),
    ("firefox-nightly", "org.mozilla.nightly", "CFBundleShortVersionString"),
    ("floorp", "org.mozilla.floorp", "CFBundleShortVersionString"),
    ("librewolf", "net.librewolf.librewolf", "CFBundleShortVersionString"),
    ("librewolf", "org.mozilla.librewolf", "CFBundleShortVersionString"),
    ("midori", "org.mozilla.midori", "CFBundleShortVersionString"),
    ("msedge", "com.microsoft.edgemac", "CFBundleShortVersionString"),
    ("msedge-beta", "com.microsoft.edgemac.Beta", "CFBundleShortVersionString"),
    ("msedge-dev", "com.microsoft.edgemac.Dev", "CFBundleShortVersionString"),
    ("msedge-canary", "com.microsoft.edgemac.Canary", "CFBundleShortVersionString"),
    ("opera", "com.operasoftware.Opera", "CFBundleVersion"),
    ("opera-beta", "com.operasoftware.OperaNext", "CFBundleVersion"),
    ("opera-developer", "com.operasoftware.OperaDeveloper", "CFBundleVersion"),
    ("opera-gx", "com.operasoftware.OperaGX", "CFBundleVersion"),
    ("opera-neon", "com.opera.Neon", "CFBundleShortVersionString"),
    ("pale-moon", "org.mozilla.pale moon", "CFBundleShortVersionString"),
    ("safari", "com.apple.Safari", "CFBundleShortVersionString"),
    ("safari-technology-preview", "com.apple.SafariTechnologyPreview", "CFBundleShortVersionString"),
    ("servo", "org.servo.Servo", "CFBundleShortVersionString"),
    ("vivaldi", "com.vivaldi.Vivaldi", "CFBundleShortVersionString"),
    ("waterfox", "net.waterfox.waterfox", "CFBundleShortVersionString"),
    ("yandex", "ru.yandex.desktop.yandex-browser", "CFBundleShortVersionString"),
    ("zen", "app.zen-browser.zen", "CFBundleShortVersionString"),
)

OSX_BROWSER_BUNDLE_DICT = {item[1]: item for item in OSX_BROWSER_BUNDLE_LIST}
_BROWSERS_BY_ID = {bundle_id.casefold(): (browser, version) for browser, bundle_id, version in OSX_BROWSER_BUNDLE_LIST}


def _app_directories() -> Iterator[str]:
    # mdfind uses a trailing c for case-insensitive string comparisons.
    query = " || ".join(f'kMDItemCFBundleIdentifier == "{bundle_id}"c' for bundle_id in OSX_BROWSER_BUNDLE_DICT)
    try:
        paths = subprocess.check_output(["/usr/bin/mdfind", "-0", query], stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass
    else:
        for path in paths.split(b"\0"):
            if path:
                yield os.fsdecode(path)

    # Also check unindexed apps in /Applications.
    for plist_path in glob.glob("/Applications/*.app/Contents/Info.plist"):
        yield os.path.dirname(os.path.dirname(plist_path))


def browsers() -> Iterator[Browser]:
    if sys.platform != "darwin":
        return
    found_apps = set()
    for app_dir in _app_directories():
        # Spotlight may find Safari in its cryptex as well as through /Applications.
        try:
            stat = os.stat(app_dir)
        except OSError:
            continue
        identity = stat.st_dev, stat.st_ino
        if identity not in found_apps and (browser := _browser_from_app(app_dir)):
            found_apps.add(identity)
            yield browser


def get_default() -> Browser | None:
    """Ask NSWorkspace for the app bundle that handles web links."""
    script = """
        ObjC.import("AppKit")
        function run(argv) {
            const url = $.NSURL.URLWithString(argv[0])
            const app = $.NSWorkspace.sharedWorkspace.URLForApplicationToOpenURL(url)
            return app.isNil() ? "" : app.path.js
        }
    """
    try:
        for scheme in ("https:", "http:"):
            app_dir = subprocess.check_output(
                ["/usr/bin/osascript", "-l", "JavaScript", "-e", script, scheme],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=5,
            ).rstrip("\n")
            if app_dir:
                return _browser_from_app(app_dir)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    return None


def _browser_from_app(app_dir: str) -> Browser | None:
    if not os.path.isabs(app_dir):
        return None

    plist_path = os.path.join(app_dir, "Contents/Info.plist")
    if not os.path.isfile(plist_path):
        return None

    try:
        with open(plist_path, "rb") as f:
            plist = plistlib.load(f)
    except (OSError, ValueError, ExpatError, LookupError, AttributeError, TypeError, OverflowError, RecursionError):
        # plistlib can also raise IndexError for misplaced keys and AttributeError for malformed dates.
        return None

    if not isinstance(plist, dict):
        return None
    bundle_id = plist.get("CFBundleIdentifier")
    if not isinstance(bundle_id, str) or not (info := _BROWSERS_BY_ID.get(bundle_id.casefold())):
        return None
    browser, version_string = info
    return _get_browser_info(app_dir, browser, plist, version_string)


def _get_browser_info(app_dir: str, browser: str, plist: dict, version_string: str) -> Browser | None:
    executable_name = plist.get("CFBundleExecutable")
    if not isinstance(executable_name, str) or not executable_name or Path(executable_name).name != executable_name:
        return None

    display_name = plist.get("CFBundleDisplayName") or plist.get("CFBundleName", browser)
    version = plist.get(version_string, "")
    if not isinstance(display_name, str) or not isinstance(version, str):
        return None

    app = Path(app_dir)
    executable = app / "Contents" / "MacOS" / executable_name
    try:
        if not executable.is_file() or not os.access(executable, os.X_OK):
            return None
        if not executable.resolve(strict=True).is_relative_to(app.resolve(strict=True)):
            return None
        if browser.startswith("brave") and version:
            version = _reverse_brave_version(version)
    except (OSError, ValueError, RuntimeError):
        return None

    return Browser(
        browser_type=browser,
        path=app_dir if browser.startswith("safari") else str(executable),
        display_name=display_name,
        version=version,
        engine=_get_engine(browser),
    )


def _reverse_brave_version(version: str) -> str:
    """
    Reverse the version string manipulation done by Brave
    https://github.com/brave/brave-core/blob/master/build/mac/tweak_info_plist.py#L46-L58

    >>> _reverse_brave_version("175.181")
    '1.75.181'
    >>> _reverse_brave_version("100.1.2")
    '1.0.1.2'
    """
    major_minor, patch = version.split(".", 1)
    major, minor = divmod(int(major_minor), 100)

    return f"{major}.{minor}.{patch}"
