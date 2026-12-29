"""Controls for the current Xfce session's idle power policies."""
import re
import shutil
import subprocess


POWER = "xfce4-power-manager"
SAVER = "xfce4-screensaver"
IDLE_SAVER = "/saver/idle-activation/enabled"
SLEEP_KEYS = ("/xfce4-power-manager/inactivity-on-ac", "/xfce4-power-manager/inactivity-on-battery")
DPMS = "/xfce4-power-manager/dpms-enabled"


def xfconf(channel, *args):
    return subprocess.run(["xfconf-query", "-c", channel, *args], capture_output=True,
                          text=True, timeout=3)


def properties(channel):
    result = xfconf(channel, "-lv")
    if result.returncode:
        raise RuntimeError("Настройки Xfce недоступны в этом сеансе.")
    return dict(line.split(None, 1) for line in result.stdout.splitlines() if len(line.split(None, 1)) == 2)


def set_property(channel, key, kind, value):
    result = xfconf(channel, "-p", key, "-n", "-t", kind, "-s", value)
    if result.returncode:
        raise RuntimeError("Xfce не удалось изменить параметры питания.")


def never():
    result = subprocess.run([POWER, "--version"], check=True, capture_output=True, text=True, timeout=3)
    match = re.search(r"\b(\d+)\.(\d+)\.", result.stdout)
    if not match:
        raise RuntimeError("Не удалось определить версию Xfce Power Manager.")
    return "14" if tuple(map(int, match.groups())) < (4, 20) else "0"


def disabled(key):
    values = properties(POWER)
    if key == "sleep":
        timeout = never()
        return all(values.get(setting) == timeout for setting in SLEEP_KEYS)
    return values.get(DPMS) == "false"


def set_x11_saver(disable):
    if not shutil.which("xset"):
        raise RuntimeError("Для настройки дисплея нужен xset.")
    args = ("off",) if disable else ("default",)
    subprocess.run(["xset", "s", *args], check=True, capture_output=True, timeout=3)


def set_disabled(key, disable):
    if key == "sleep":
        timeout = never() if disable else "30"
        for setting in SLEEP_KEYS:
            set_property(POWER, setting, "uint", timeout)
        return
    value = "false" if disable else "true"
    set_property(POWER, DPMS, "bool", value)
    if shutil.which(SAVER):
        set_property(SAVER, IDLE_SAVER, "bool", value)
    set_x11_saver(disable)


def restore_display():
    # X11 resets its screen-saver timeout at login. DPMS itself persists in Xfce.
    if shutil.which("xfconf-query") and disabled("display"):
        set_x11_saver(True)
