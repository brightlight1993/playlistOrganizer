# browseropener.py
"""Opens links (service logins) in the user's browser.

Under WSL, Python's webbrowser module finds no browser, so nothing would open there. This module hands the
link to the Windows default browser instead (via powershell.exe). Everywhere else the normal webbrowser
module is used. If no browser can be started, the caller still prints the link.
"""
import os
import platform
import re
import shutil
import subprocess
import webbrowser

URL_PATTERN = re.compile(r"https?://\S+")
_installed = False


def _is_wsl():
    return "microsoft" in platform.release().lower() or "WSL_DISTRO_NAME" in os.environ


def _open_in_windows(url):
    """WSL: hands the link to the Windows default browser. True if it was started."""
    powershell = shutil.which("powershell.exe")
    if not powershell:
        return False
    # The link travels in an environment variable (shared with Windows via WSLENV), not on the command line:
    # explorer.exe and cmd.exe mangle links containing "&" or "%", which Spotify's login link does.
    env = dict(os.environ, OPEN_URL=url)
    env["WSLENV"] = ":".join(part for part in (os.environ.get("WSLENV"), "OPEN_URL") if part)
    try:
        result = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-Command", "Start-Process $env:OPEN_URL"],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return True  # still running = the browser is starting
    except OSError:
        return False
    return result.returncode == 0


class _WindowsBrowser(webbrowser.BaseBrowser):
    def open(self, url, new=0, autoraise=True):
        return _open_in_windows(url)


def install():
    """Makes webbrowser.open() work under WSL (spotipy opens its login page that way). $BROWSER is respected."""
    global _installed
    if _installed:
        return
    _installed = True
    if _is_wsl() and not os.environ.get("BROWSER") and shutil.which("powershell.exe"):
        webbrowser.register("windows-default", None, _WindowsBrowser("windows-default"), preferred=True)


def open_url(url):
    """Opens url in the default browser. False if no browser could be started (e.g. no desktop)."""
    install()
    try:
        return bool(webbrowser.open(url))
    except webbrowser.Error:
        return False


def print_and_open(text):
    """For tidalapi's login_oauth_simple(fn_print=...): prints the message and opens the link in it."""
    print(text)
    match = URL_PATTERN.search(text)
    if match and open_url(match.group(0)):
        print("   Your browser should open now - if not, use the link above.")
