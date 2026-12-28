"""Mihomo selector API on a private Unix socket."""
import http.client
import json
import os
import socket
from urllib.parse import quote

from core import DATA

CONTROL = DATA / "mihomo" / "control"
SOCKET = CONTROL / "api.sock"
MAX_RESPONSE = 4 * 1024 * 1024


def prepare_socket_directory():
    CONTROL.mkdir(mode=0o700, parents=True, exist_ok=True)
    if CONTROL.is_symlink() or CONTROL.stat().st_uid != os.getuid():
        raise RuntimeError("Небезопасный каталог управления Mihomo.")
    CONTROL.chmod(0o700)


class Connection(http.client.HTTPConnection):
    def connect(self):
        client = socket.socket(socket.AF_UNIX)
        try:
            client.settimeout(self.timeout)
            client.connect(str(SOCKET))
        except OSError:
            client.close()
            raise
        self.sock = client


def request(method, path, body=None):
    connection = Connection("localhost", timeout=3)
    try:
        headers = {"Content-Type": "application/json"} if body is not None else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        if response.status == 204:
            return None
        if response.status != 200:
            raise RuntimeError(f"Mihomo ответил HTTP {response.status}.")
        data = response.read(MAX_RESPONSE + 1)
        if len(data) > MAX_RESPONSE:
            raise RuntimeError("Слишком большой ответ Mihomo.")
        return json.loads(data)
    except (OSError, http.client.HTTPException, ValueError) as exc:
        raise RuntimeError("Управление Mihomo недоступно. Запустите службу в меню прокси.") from exc
    finally:
        connection.close()


def selectors():
    mode = request("GET", "/configs").get("mode", "").lower()
    if mode == "direct":
        return {}
    return {
        name: (group.get("now"), group["all"])
        for name, group in request("GET", "/proxies")["proxies"].items()
        if group.get("type") == "Selector" and group.get("all")
        and (name != "GLOBAL" or mode == "global")
    }


def select(group, server):
    request("PUT", "/proxies/" + quote(group, safe=""),
            json.dumps({"name": server}, ensure_ascii=False).encode("utf-8"))
