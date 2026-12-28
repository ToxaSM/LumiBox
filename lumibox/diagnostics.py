"""Read service, network and usage information for the TV diagnostics dialog."""
import os
from pathlib import Path
import shutil
import subprocess

from core import DATA, SERVICES, available, service_command
import mihomo

COMPONENTS = (("torrserver", "TorrServer", 8090), ("lampa", "Lampa", 8765), ("mihomo", "Mihomo", 17890))


def command(args):
    return subprocess.run(args, capture_output=True, text=True, timeout=4,
                          env={**os.environ, "LC_ALL": "C"}).stdout.strip()


def network():
    state, _, connectivity = command(["nmcli", "-t", "-f", "STATE,CONNECTIVITY", "general", "status"]).partition(":")
    if not state:
        return "Не удалось получить состояние NetworkManager"
    return {
        "full": "Есть доступ в интернет", "limited": "Сеть доступна, выход в интернет ограничен",
        "portal": "Сеть требует входа", "none": "Подключение отсутствует",
    }.get(connectivity, "Подключение активно" if state.startswith("connected") else f"Состояние: {state}")


def system_resources():
    values = {}
    for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
        key, value = line.split(":", 1)
        if key in ("MemTotal", "MemAvailable"):
            values[key] = int(value.split()[0])
    disk = shutil.disk_usage(DATA if DATA.is_dir() else Path.home())
    return (("Память", f"Доступно {values['MemAvailable'] // 1024} из {values['MemTotal'] // 1024} МБ"),
            ("Диск", f"Свободно {disk.free / (1024 ** 3):.1f} ГБ"),
            ("Нагрузка за 1 мин", f"{os.getloadavg()[0]:.2f}"))


def checked(action, fallback):
    try:
        return action()
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError):
        return fallback


def snapshot(wg_profiles, wg_error, proxy_enabled):
    rows = [("Сеть", checked(network, "Не удалось проверить подключение"))]
    tunnels = ", ".join(p.name for p in wg_profiles if p.state == "activated")
    rows.append(("WireGuard", ("NetworkManager недоступен" if wg_error else
                             tunnels or "Активных туннелей нет")))
    for key, name, port in COMPONENTS:
        state = checked(lambda: command(service_command(key, "is-active")), "")
        port_text = "отвечает" if available(port) else "недоступен"
        label = {"active": "работает", "inactive": "выключена", "failed": "ошибка службы",
                 "activating": "запускается"}.get(state, "статус службы неизвестен")
        rows.append((name, f"{label} · порт {port} {port_text}"))
    if available(17890):
        selected = checked(mihomo.selectors, {})
        choices = ", ".join(f"{group} → {current}" for group, (current, _) in list(selected.items())[:4] if current)
        rows.append(("Сервер Mihomo", choices or "Ручной выбор недоступен"))
    rows.append(("Прокси Chromium", "Включён для новых окон" if proxy_enabled else "Выключен"))
    rows.extend(checked(system_resources, (("Ресурсы", "Данные недоступны"),)))
    return rows
