"""Mihomo selector API on a private Unix socket."""
import http.client
import json
import os
import socket
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, urlencode

from core import DATA

CONTROL = DATA / "mihomo" / "control"
SOCKET = CONTROL / "api.sock"
MAX_RESPONSE = 4 * 1024 * 1024
POSTER_GROUP = "LumiBox Posters"
DELAY_URL = "https://www.gstatic.com/generate_204"
DELAY_MS = 3000
DELAY_WORKERS = 8


def ensure_selector(config):
    """Keep existing selectors; create one for the supplied nodes or providers."""
    if not isinstance(config, dict):
        raise ValueError("YAML должен содержать объект конфигурации Mihomo.")
    groups = config.get("proxy-groups") or []
    proxies = config.get("proxies") or []
    providers = config.get("proxy-providers") or {}
    if (not isinstance(groups, list) or not isinstance(proxies, list) or not isinstance(providers, dict)
            or any(not isinstance(item, dict) for item in [*groups, *proxies])):
        raise ValueError("Проверьте разделы proxy-groups, proxies и proxy-providers.")
    if any(group.get("type") == "select" for group in groups):
        return False
    names = {item.get("name") for item in [*groups, *proxies]}
    name = "VPN"
    suffix = 1
    while name in names:
        suffix += 1
        name = f"VPN {suffix}"
    choices = list(dict.fromkeys(["DIRECT", *(item["name"] for item in proxies if item.get("name"))]))
    group = {"name": name, "type": "select", "proxies": choices}
    if providers:
        group["use"] = list(providers)
    config["proxy-groups"] = [*groups, group]
    rules = config.get("rules")
    if not rules or rules == ["MATCH,DIRECT"]:
        config["rules"] = [f"MATCH,{name}"]
    return True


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


class APIError(RuntimeError):
    def __init__(self, status):
        super().__init__(f"Mihomo ответил HTTP {status}.")
        self.status = status


def request(method, path, body=None, timeout=3):
    connection = Connection("localhost", timeout=timeout)
    try:
        headers = {"Content-Type": "application/json"} if body is not None else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        if response.status == 204:
            return None
        if response.status != 200:
            raise APIError(response.status)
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
        if group.get("type") == "Selector" and group.get("all") and name != POSTER_GROUP
        and (name != "GLOBAL" or mode == "global")
    }


def select(group, server):
    request("PUT", "/proxies/" + quote(group, safe=""),
            json.dumps({"name": server}, ensure_ascii=False).encode("utf-8"))


def browser_route():
    mode = request("GET", "/configs").get("mode", "").lower()
    if mode == "direct":
        return "DIRECT"
    if mode == "global":
        group = "GLOBAL"
    else:
        # A final MATCH is the default route for rule mode. Earlier rules may override it.
        rules = request("GET", "/rules").get("rules", [])
        group = next((rule.get("proxy") for rule in reversed(rules)
                      if str(rule.get("type", "")).lower() == "match"), "")
    if not group or group in ("DIRECT", "REJECT", "REJECT-DROP", "PASS"):
        return group or ""
    seen = set()
    while group not in seen and len(seen) < 8:
        seen.add(group)
        try:
            route = request("GET", "/proxies/" + quote(group, safe="")).get("now")
        except APIError as exc:
            # Provider-only nodes are not always exposed as standalone proxies.
            if exc.status == 404:
                return group
            raise
        if not route or route in ("DIRECT", "REJECT", "REJECT-DROP", "PASS"):
            return route or group
        group = route
    return group


def delay(server, provider=None):
    query = urlencode({"url": DELAY_URL, "timeout": DELAY_MS, "expected": "204"})
    node = quote(server, safe="")
    path = (f"/providers/proxies/{quote(provider, safe='')}/{node}/healthcheck" if provider
            else f"/proxies/{node}/delay")
    try:
        value = request("GET", f"{path}?{query}",
                        timeout=DELAY_MS / 1000 + 1)["delay"]
        return value if type(value) is int and value > 0 else None
    except (RuntimeError, KeyError, TypeError):
        return None


def measure(servers, cancelled, progress):
    """Keep simultaneous checks bounded even with large provider subscriptions."""
    results = {}
    providers = {}
    try:
        for name, provider in request("GET", "/providers/proxies").get("providers", {}).items():
            if provider.get("vehicleType") == "Compatible":
                continue
            for entry in provider.get("proxies", []):
                if entry.get("name"):
                    providers.setdefault(entry["name"], name)
    except RuntimeError:
        pass

    def measure_one(name):
        return delay(name, providers.get(name))

    with ThreadPoolExecutor(max_workers=DELAY_WORKERS) as pool:
        for start in range(0, len(servers), DELAY_WORKERS):
            if cancelled.is_set():
                break
            batch = servers[start:start + DELAY_WORKERS]
            results.update(zip(batch, pool.map(measure_one, batch)))
            progress(len(results), len(servers))
    return results


def order_by_delay(servers, results):
    # Sort measured routes first, preserve the provider's order for pending and failed routes.
    def key(server):
        delay_ms = results.get(server)
        if delay_ms is not None:
            return 0, delay_ms
        return (2 if server in results else 1), 0

    return sorted(servers, key=key)
