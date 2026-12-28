"""Read installed and available versions without changing applications."""
from concurrent.futures import ThreadPoolExecutor
import os
import re
import subprocess

from components import BIN, LAMPA_REPO, UPSTREAM, release, select_asset
from core import DATA

APT_APPS = {
    "chromium": "Chromium", "chromium-browser": "Chromium Browser",
    "google-chrome-stable": "Google Chrome", "kodi": "Kodi", "vlc": "VLC",
    "mpv": "MPV", "thunar": "Thunar", "rustdesk": "RustDesk",
}


def command(*args, timeout=8):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=timeout,
                          env={**os.environ, "LC_ALL": "C", "GIT_TERMINAL_PROMPT": "0"}).stdout


def binary_version(key):
    if key == "torrserver":
        flag, pattern = "--version", r"\b((?:MatriX|Silo)\.\d+(?:\.\d+)*)"
    else:
        flag, pattern = "-v", r"\b(v\d+\.\d+\.\d+)"
    output = command(str(BIN / key), flag)
    match = re.search(pattern, output)
    if not match:
        raise ValueError("Не удалось определить установленную версию.")
    return match[1]


def describe_version(installed, latest):
    if installed == latest:
        return f"{installed} · актуальная версия"
    previous = re.fullmatch(r"(v|MatriX\.|Silo\.)(\d+(?:\.\d+)*)", installed)
    incoming = re.fullmatch(r"(v|MatriX\.|Silo\.)(\d+(?:\.\d+)*)", latest)
    if previous and incoming and previous[1] == incoming[1]:
        current = tuple(map(int, previous[2].split(".")))
        newest = tuple(map(int, incoming[2].split(".")))
        if current >= newest:
            return f"{installed} · обновление не требуется"
        return f"{installed} → {latest} · есть обновление"
    return f"{installed} · последний выпуск {latest}"


def release_status(key):
    if not (BIN / key).is_file():
        return "Не установлен"
    installed = binary_version(key)
    try:
        newest = release(UPSTREAM[key], timeout=10)
        select_asset(newest["assets"], key)
        latest = newest["tag_name"]
        if not isinstance(latest, str):
            raise ValueError("Некорректная версия релиза.")
        return describe_version(installed, latest)
    except RuntimeError:
        return f"{installed} · в последнем выпуске нет подходящей сборки"
    except (OSError, ValueError, KeyError):
        return f"{installed} · не удалось получить данные GitHub"


def lampa_status():
    checkout = DATA / "web/lampa"
    if not (checkout / "index.html").is_file():
        return "Не установлена локально"
    installed = command("git", "-C", str(checkout), "rev-parse", "HEAD").strip()
    try:
        upstream = command("git", "ls-remote", "--exit-code", LAMPA_REPO, "HEAD", timeout=12).split()[0]
    except (OSError, subprocess.SubprocessError, IndexError):
        return f"{installed[:8]} · не удалось получить данные GitHub"
    if installed == upstream:
        return f"{installed[:8]} · совпадает с GitHub"
    return f"{installed[:8]} → {upstream[:8]} · версия на GitHub отличается"


def apt_status():
    packages = {}
    for line in command("apt-cache", "policy", *APT_APPS).splitlines():
        if line and not line[0].isspace():
            package = line.split(":", 1)[0]
            packages[package] = {}
        elif line.lstrip().startswith(("Installed:", "Candidate:")) and packages:
            field, version = line.strip().split(":", 1)
            packages[package][field] = version.strip()
    rows = []
    for package, label in APT_APPS.items():
        info = packages.get(package, {})
        current = info.get("Installed")
        if current in (None, "(none)"):
            continue
        candidate = info.get("Candidate")
        if candidate in (None, "(none)"):
            detail = "нет версии в индексе"
        else:
            newer = subprocess.run(["dpkg", "--compare-versions", candidate, "gt", current], timeout=5).returncode
            detail = (f"есть обновление до {candidate}" if newer == 0 else
                      "обновление не требуется" if newer == 1 else "не удалось сравнить версии")
        rows.append((label, f"{current} · {detail}"))
    return rows or [("Пакеты APT", "Установленные приложения не найдены в индексе")]


def check():
    def checked(label, check_status):
        try:
            result = check_status()
            return result if isinstance(result, list) else [(label, result)]
        except (OSError, subprocess.SubprocessError, ValueError):
            return [(label, "Не удалось проверить версию")]

    checks = [
        ("TorrServer", lambda: release_status("torrserver")),
        ("Lampa", lampa_status),
        ("Mihomo", lambda: release_status("mihomo")),
        ("Пакеты APT", apt_status),
    ]
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = [pool.submit(checked, label, check_status) for label, check_status in checks]
        return [row for result in results for row in result.result()]
