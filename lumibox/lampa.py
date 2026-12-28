"""Loopback Lampa web server with mouse and desktop exit integration."""
from functools import lru_cache, partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from http.client import HTTPConnection, HTTPException
from io import BytesIO
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit
import desktop


PORT = 8765
TV_PATH = "/lumibox-tv/"
HOSTS = {"127.0.0.1", "localhost"}
CLOSE_PATH = "/__lumibox/close"


def desktop_url(url):
    endpoint = urlsplit(url)
    if (endpoint.scheme == "http" and endpoint.hostname in HOSTS
            and endpoint.port == PORT and endpoint.path in ("", "/")):
        return endpoint._replace(path=TV_PATH).geturl()
    return url


def desktop_available(url):
    endpoint = urlsplit(url)
    connection = HTTPConnection(endpoint.hostname, endpoint.port, timeout=0.5)
    try:
        connection.request("HEAD", TV_PATH)
        response = connection.getresponse()
        return response.status == 200 and response.getheader("X-LumiBox-TV") == "1"
    except (OSError, HTTPException):
        return False
    finally:
        connection.close()


def windows():
    instances = {desktop.browser_instance(f"http://{host}{TV_PATH}") for host in HOSTS}
    return (window.id for window in desktop.windows() if window.instance in instances)


def close_active():
    result = subprocess.run(["xdotool", "getactivewindow"], capture_output=True, text=True,
                            check=True, timeout=2)
    active = int(result.stdout.strip())
    target = next((window for window in windows() if int(window, 16) == active), None)
    if target is None:
        return False
    subprocess.run(["wmctrl", "-ic", target], check=True, timeout=2)
    return True


@lru_cache(maxsize=1)
def adapted_script(path, mtime):
    code = path.read_bytes()
    code = re.sub(
        rb"(function canClick\s*\(e\)\s*\{)",
        lambda match: match[0] + b"\n    if (window.__lumiBoxLampa && e && e.isTrusted && e.button === 0) return true;",
        code, count=1,
    )
    signature = rb"(if\s*\(Platform\.is\(['\"]webos['\"]\)\s*&&\s*typeof window\.close[^\n]+?\)\s*window\.close\(\);?)"
    close = (
        b"if (window.__lumiBoxLampa) {\n"
        b"      fetch('/__lumibox/close', {method:'POST', headers:{'X-LumiBox-Lampa':'1'}})"
        b".then(function(r){if(!r.ok) window.close();}).catch(function(){window.close();});\n"
        b"      return;\n"
        b"    }\n    "
    )
    return re.sub(signature, lambda match: close + match[0], code, count=1)


class Handler(SimpleHTTPRequestHandler):
    def tv_document(self):
        source = (Path(self.directory) / "index.html").read_bytes()
        source = source.replace(b"'app.min.js?v='", b"'app.min.js?lumibox=1&v='", 1)
        return re.sub(rb"<head(?:\s[^>]*)?>", lambda match: match[0] +
                      b'<base href="/"><script>window.__lumiBoxLampa=true;</script>',
                      source, flags=re.IGNORECASE, count=1)

    def send_head(self):
        path = urlsplit(self.path).path
        if path not in (TV_PATH, "/app.min.js"):
            return super().send_head()
        try:
            if path == TV_PATH:
                body = self.tv_document()
                content_type = "text/html; charset=utf-8"
            else:
                source = Path(self.directory) / "app.min.js"
                body = adapted_script(source, source.stat().st_mtime_ns)
                content_type = "text/javascript; charset=utf-8"
        except OSError:
            self.send_error(404)
            return None
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        if path == TV_PATH:
            self.send_header("X-LumiBox-TV", "1")
        self.end_headers()
        return BytesIO(body)

    def do_POST(self):
        if self.path != CLOSE_PATH:
            self.send_error(404)
            return
        host = self.headers.get("Host", "")
        if (host not in {f"{name}:{self.server.server_port}" for name in HOSTS}
                or self.headers.get("Origin") != f"http://{host}"
                or self.headers.get("X-LumiBox-Lampa") != "1"):
            self.send_error(403)
            return
        try:
            closed = close_active()
        except (OSError, ValueError, subprocess.SubprocessError):
            closed = False
        self.send_response(204 if closed else 409)
        self.send_header("Content-Length", "0")
        self.end_headers()


def serve(directory):
    with ThreadingHTTPServer(("127.0.0.1", PORT), partial(Handler, directory=directory)) as server:
        server.serve_forever()
