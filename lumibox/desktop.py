"""Focus existing Xfce applications and suppress concurrent launches."""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Window:
    id: str
    pid: int
    instance: str
    product: str
    title: str = ""


def windows():
    result = subprocess.run(["wmctrl", "-lpx"], capture_output=True, text=True, check=True, timeout=2)
    for row in result.stdout.splitlines():
        parts = row.split(maxsplit=5)
        if len(parts) < 4 or not re.fullmatch(r"0x[0-9a-fA-F]+", parts[0]) or not parts[2].isdigit():
            continue
        instance, _, product = parts[3].lower().rpartition(".")
        yield Window(parts[0], int(parts[2]), instance, product, parts[5] if len(parts) == 6 else "")


def browser_instance(url):
    endpoint = urlsplit(url)
    app_name = endpoint.hostname + "_" + (endpoint.path or "/")
    return re.sub(r'[<>:"/\\|?*]', "_", app_name).strip("_").lower()


def browser_profile(window, profile):
    if window.instance not in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        return False
    try:
        args = Path(f"/proc/{window.pid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        return False
    return os.fsencode("--user-data-dir=" + str(profile)) in args


def app_window(window, classes):
    return window.product in classes or window.instance in classes


def running(process_names):
    if not process_names:
        return False
    result = subprocess.run(["ps", "-u", str(os.getuid()), "-o", "stat=,comm="],
                            capture_output=True, text=True, check=True, timeout=2)
    return any(parts[0][0] != "Z" and parts[1] in process_names
               for line in result.stdout.splitlines() if len(parts := line.split(maxsplit=1)) == 2)


class Applications:
    def __init__(self):
        self.pending = {}

    def existing(self, key, match, processes=(), windowed=False):
        try:
            for window in windows():
                if not match(window):
                    continue
                if windowed:
                    subprocess.run(["wmctrl", "-ir", window.id, "-b", "remove,fullscreen"],
                                   timeout=2, check=False)
                if subprocess.run(["wmctrl", "-ia", window.id], timeout=2, check=False).returncode == 0:
                    self.pending.pop(key, None)
                    return True
        except (OSError, subprocess.SubprocessError):
            pass
        process, started = self.pending.get(key, (None, float("-inf")))
        if process and time.monotonic() - started < 12 and process.poll() in (None, 0):
            return True
        self.pending.pop(key, None)
        try:
            return running(processes)
        except (OSError, subprocess.SubprocessError):
            return False

    def launch(self, key, args, match, processes=(), windowed=False):
        if not self.existing(key, match, processes, windowed):
            self.pending[key] = (subprocess.Popen(args, start_new_session=True), time.monotonic())
