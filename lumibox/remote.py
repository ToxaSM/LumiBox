"""An opt-in IPv4 remote for the currently logged-in Xfce session."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from threading import BoundedSemaphore, Thread
import hmac
import json
import secrets
import subprocess

PORT = 8787
PAGE = Path(__file__).with_name("remote.html").read_bytes()
LAN = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16")))
KEYS = {
    "up": "Up", "down": "Down", "left": "Left", "right": "Right",
    "ok": "Return", "back": "Escape", "play": "XF86AudioPlay",
    "volume-up": "XF86AudioRaiseVolume", "volume-down": "XF86AudioLowerVolume",
    "mute": "XF86AudioMute", "fullscreen": "F11",
}


def interfaces():
    result = subprocess.run(["ip", "-j", "-4", "addr", "show", "up"],
                            check=True, capture_output=True, timeout=3)
    return {
        f"{link['ifname']} · {addr['local']}": (
            addr["local"], IPv4Network(f"{addr['local']}/{addr['prefixlen']}", strict=False)
        )
        for link in json.loads(result.stdout) if link.get("link_type") == "ether"
        for addr in link.get("addr_info", [])
        if any(IPv4Address(addr["local"]) in net for net in LAN)
    }


def send_key(action):
    args = (["wmctrl", "-F", "-a", "LumiBox"] if action == "home"
            else ["xdotool", "key", "--clearmodifiers", KEYS[action]])
    subprocess.run(args, check=True, capture_output=True, timeout=2)


class RemoteHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, body=b"", content_type="text/plain; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                         "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def allowed(self):
        return (self.headers.get_all("Host") == [self.server.host]
                and IPv4Address(self.client_address[0]) in self.server.network)

    def do_GET(self):
        if not self.allowed():
            return self.reply(403)
        if self.path != "/":
            return self.reply(404)
        self.reply(200, self.server.page, "text/html; charset=utf-8")

    def do_POST(self):
        if (not self.allowed() or self.headers.get_all("Origin") != [self.server.url]
                or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"):
            return self.reply(403)
        token = self.headers.get("X-LumiBox-Code", "").encode("latin-1")
        if not hmac.compare_digest(token, self.server.code.encode("ascii")):
            return self.reply(401)
        if self.headers.get_all("Content-Length") not in (None, ["0"]) or self.headers.get("Transfer-Encoding"):
            return self.reply(400)
        if self.path == "/pair":
            return self.reply(204)
        action = self.path.removeprefix("/key/")
        if not self.path.startswith("/key/") or action not in (*KEYS, "home"):
            return self.reply(404)
        if not self.server.command_slot.acquire(blocking=False):
            return self.reply(429)
        try:
            self.server.dispatch(action)
        except (OSError, subprocess.SubprocessError):
            return self.reply(503)
        finally:
            self.server.command_slot.release()
        self.reply(204)


class RemoteServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 8

    def __init__(self, address, network, port=PORT, dispatch=send_key):
        self.network = network
        self.code = secrets.token_hex(6).upper()
        self.slots = BoundedSemaphore(8)
        self.command_slot = BoundedSemaphore(1)
        self.dispatch = dispatch
        self.page = PAGE
        super().__init__((address, port), RemoteHandler)
        self.host = f"{address}:{self.server_port}"
        self.url = "http://" + self.host

    def get_request(self):
        client, address = super().get_request()
        client.settimeout(3)
        return client, address

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def start(self):
        Thread(target=self.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()

    def stop(self):
        self.shutdown()
        self.server_close()
