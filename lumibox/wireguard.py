"""WireGuard profiles owned and activated by NetworkManager."""
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

UUID = r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}"


@dataclass(frozen=True)
class Profile:
    uuid: str
    name: str
    autoconnect: bool
    state: str


def nmcli(*args, sensitive=False):
    try:
        result = subprocess.run(
            ["nmcli", "--colors", "no", "--wait", "20", *args],
            env={**os.environ, "LC_ALL": "C.UTF-8"}, capture_output=True,
            encoding="utf-8", errors="replace", timeout=23,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("Установите NetworkManager (nmcli).") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("NetworkManager не ответил вовремя.") from exc
    if result.returncode:
        if sensitive:
            raise RuntimeError("Импорт WireGuard не удался. Проверьте конфигурацию и права NetworkManager.")
        raise RuntimeError(result.stderr.strip() or "Ошибка NetworkManager.")
    return result.stdout


def fields(line):
    return [re.sub(r"\\(.)", r"\1", field)
            for field in re.findall(r"((?:\\.|[^:\\])*):", line + ":")]


def profiles():
    active = dict(fields(line) for line in
                  nmcli("-t", "-f", "UUID,STATE", "connection", "show", "--active").splitlines())
    return [
        Profile(uuid, name, auto == "yes", active.get(uuid, ""))
        for uuid, kind, auto, name in map(fields, nmcli(
            "-t", "-f", "UUID,TYPE,AUTOCONNECT,NAME", "connection", "show"
        ).splitlines())
        if kind == "wireguard"
    ]


def import_profile(filename):
    path = Path(filename).absolute()
    if not re.fullmatch(r"[A-Za-z0-9_=+.-]{1,15}\.conf", path.name) or path.stem in (".", ".."):
        raise ValueError("Имя файла должно быть именем интерфейса (до 15 символов) с расширением .conf.")
    if not path.is_file() or not 0 < path.stat().st_size <= 1024 * 1024:
        raise ValueError("Выберите непустой файл .conf размером до 1 МБ.")
    result = nmcli("connection", "import", "type", "wireguard", "file", str(path), sensitive=True)
    match = re.search(r"\((" + UUID + r")\)", result)
    if not match:
        raise RuntimeError("NetworkManager не вернул UUID импортированного профиля.")
    selected = match[1]
    try:
        nmcli("connection", "modify", "uuid", selected, "connection.autoconnect", "no")
        # NetworkManager can activate the imported profile before its flag is changed.
        if any(p.uuid == selected and p.state for p in profiles()):
            nmcli("connection", "down", "uuid", selected)
    except RuntimeError as exc:
        try:
            nmcli("connection", "delete", "uuid", selected)
        except RuntimeError as cleanup:
            raise RuntimeError(f"Проверьте импортированный профиль {selected} в редакторе сети: {cleanup}") from exc
        raise
    return selected


def change(selected, previous, action):
    known = {p.uuid: p for p in profiles()}
    if selected not in known:
        raise ValueError("Выберите существующий профиль WireGuard.")
    old = known.get(previous) if previous != selected else None
    if action == "connect":
        if old and old.autoconnect:
            nmcli("connection", "modify", "uuid", old.uuid, "connection.autoconnect", "no")
        try:
            if old and old.state:
                nmcli("connection", "down", "uuid", old.uuid)
            nmcli("connection", "up", "uuid", selected)
        except RuntimeError:
            if old and old.autoconnect:
                nmcli("connection", "modify", "uuid", old.uuid, "connection.autoconnect", "yes")
            if old and old.state and not any(p.uuid == old.uuid and p.state for p in profiles()):
                nmcli("connection", "up", "uuid", old.uuid)
            raise
    elif action == "disconnect":
        nmcli("connection", "modify", "uuid", selected, "connection.autoconnect", "no")
        if known[selected].state:
            nmcli("connection", "down", "uuid", selected)
    elif action in ("auto-on", "auto-off"):
        enabled = action == "auto-on"
        if enabled and old and old.autoconnect:
            nmcli("connection", "modify", "uuid", old.uuid, "connection.autoconnect", "no")
        try:
            nmcli("connection", "modify", "uuid", selected, "connection.autoconnect", "yes" if enabled else "no")
        except RuntimeError:
            if enabled and old and old.autoconnect:
                nmcli("connection", "modify", "uuid", old.uuid, "connection.autoconnect", "yes")
            raise
    else:
        raise ValueError("Неизвестная операция WireGuard.")
