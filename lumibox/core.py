"""LumiBox settings and safe command construction (no shell)."""
import json
import os
import shutil
import socket
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

VERSION = "1.1.12"
ADBLOCK_PLUS_URL = "https://chromewebstore.google.com/detail/adblock-plus-free-ad-bloc/cfhdojbkjhnklbpkdaibdccddilifddb"
HOME = Path.home()
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", HOME / ".config")) / "lumibox"
DATA = Path(os.environ.get("XDG_DATA_HOME", HOME / ".local/share")) / "lumibox"
DEFAULTS = {
    "lampa_url": "http://127.0.0.1:8765/",
    "proxy": False,
    "browser_home": "https://www.google.com/",
    "hdrezka_url": "",
    "release_repo": "ToxaSM/LumiBox",
    "wireguard_uuid": "",
    "remote_interface": "",
    "low_power": True,
    "cinema_region": "",
}
SERVICES = {"torrserver": "lumibox-torrserver.service",
            "lampa": "lumibox-lampa.service",
            "mihomo": "lumibox-mihomo.service"}

def valid_url(value):
    try:
        p = urlsplit(value)
        return p.scheme in ("http", "https") and bool(p.hostname) and not p.username and not p.password
    except (ValueError, TypeError):
        return False

def load_settings():
    settings = DEFAULTS.copy()
    try:
        raw = json.loads((CONFIG / "settings.json").read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for key, initial in DEFAULTS.items():
                if isinstance(raw.get(key), type(initial)):
                    settings[key] = raw[key]
    except (OSError, ValueError):
        pass
    for key in ("lampa_url", "browser_home"):
        if not valid_url(settings[key]):
            settings[key] = DEFAULTS[key]
    if not valid_url(settings["hdrezka_url"]):
        settings["hdrezka_url"] = ""
    return settings

def save_settings(settings):
    CONFIG.mkdir(mode=0o700, parents=True, exist_ok=True)
    file = CONFIG / "settings.json"
    with tempfile.NamedTemporaryFile(mode="w", dir=CONFIG, encoding="utf-8", delete=False) as stream:
        temp = Path(stream.name)
        try:
            json.dump(settings, stream, indent=2, ensure_ascii=False)
            stream.close()
            temp.replace(file)
        finally:
            temp.unlink(missing_ok=True)

def available(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=.15):
            return True
    except OSError:
        return False


def browser_profile(proxy=False):
    return DATA / ("browser-proxy" if proxy else "browser-direct")


def browser_command(url, proxy=False, app=False, browser=None, window_size=None, low_power=False):
    if not valid_url(url):
        raise ValueError("Разрешены только HTTP/HTTPS адреса.")
    browser = browser or next((p for x in ("chromium", "chromium-browser", "google-chrome-stable", "google-chrome") if (p := shutil.which(x))), None)
    if not browser:
        raise RuntimeError("Установите Chromium.")
    # Separate direct/proxied sessions prevent Chromium reusing a process with different flags.
    profile = browser_profile(proxy)
    args = [browser, "--user-data-dir=" + str(profile), "--no-first-run",
            "--no-default-browser-check"]
    if low_power:
        args.append("--disable-background-mode")
    if window_size:
        width, height = window_size
        args.append(f"--window-size={width},{height}")
    else:
        args.append("--start-maximized")
    if proxy:
        args += ["--proxy-server=http://127.0.0.1:17890",
                 "--proxy-bypass-list=localhost;127.0.0.1;[::1]"]
    else:
        args += ["--no-proxy-server"]
    if app:
        args.append("--app=" + url)
        if not window_size:
            args.append("--start-fullscreen")
        return args
    if window_size:
        args.append("--new-window")
    return args + [url]

def service_command(key, verb):
    if key not in SERVICES or verb not in ("start", "stop", "restart", "is-active", "enable", "disable"):
        raise ValueError("Недопустимая операция")
    return ["systemctl", "--user", verb, SERVICES[key]]
