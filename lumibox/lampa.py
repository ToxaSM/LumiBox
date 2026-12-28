"""Loopback Lampa web server with mouse and desktop exit integration."""
from functools import lru_cache, partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from http.client import HTTPConnection, HTTPException
from io import BytesIO
from pathlib import Path
import os
import re
import subprocess
import threading
from urllib.parse import parse_qsl, urlencode, urlsplit
import desktop
from core import DATA, VERSION
from cinema import atomic_write


PORT = 8765
TV_PATH = "/lumibox-tv/"
HOSTS = {"127.0.0.1", "localhost"}
CLOSE_PATH = "/__lumibox/close"
MOVIE_PATH = "/__lumibox/movie"
MOVIE_REQUEST = DATA / "lampa-movie"


def desktop_url(url):
    endpoint = urlsplit(url)
    if (endpoint.scheme == "http" and endpoint.hostname in HOSTS
            and endpoint.port == PORT and endpoint.path in ("", "/")):
        return endpoint._replace(path=TV_PATH).geturl()
    return url


def desktop_available(url, movies=False):
    endpoint = urlsplit(url)
    connection = HTTPConnection(endpoint.hostname, endpoint.port, timeout=0.5)
    try:
        connection.request("HEAD", TV_PATH)
        response = connection.getresponse()
        return (response.status == 200 and response.getheader("X-LumiBox-TV") == "1"
                and (not movies or response.getheader("X-LumiBox-Movies") == "1"))
    except (OSError, HTTPException):
        return False
    finally:
        connection.close()


def movie_url(url, movie_id):
    endpoint = urlsplit(url)
    query = dict(parse_qsl(endpoint.query))
    query.update(card=str(movie_id), media="movie", source="tmdb")
    return endpoint._replace(query=urlencode(query)).geturl()


def queue_movie(movie_id):
    if type(movie_id) is not int or not 1 <= movie_id < 10**12:
        raise ValueError("Некорректный номер фильма.")
    atomic_write(MOVIE_REQUEST, str(movie_id).encode("ascii"))


def take_movie():
    import time

    claimed = MOVIE_REQUEST.with_name(f".lampa-movie-{threading.get_ident()}")
    try:
        MOVIE_REQUEST.replace(claimed)
        with claimed.open(encoding="ascii") as stream:
            if time.time() - os.fstat(stream.fileno()).st_mtime < 180:
                value = stream.read(13)
                if re.fullmatch(r"[1-9][0-9]{0,11}", value):
                    return value.encode("ascii")
    except (OSError, UnicodeError):
        pass
    finally:
        claimed.unlink(missing_ok=True)
    return b""


def windows():
    instances = {desktop.browser_instance(f"http://{host}{TV_PATH}") for host in HOSTS}
    return (window.id for window in desktop.windows() if window.instance in instances)


def close_active():
    result = subprocess.run(["xdotool", "getactivewindow"], capture_output=True, text=True,
                            check=True, timeout=2)
    active = int(result.stdout.strip())
    candidates = list(windows())
    target = next((window for window in candidates if int(window, 16) == active), None)
    if target is None and len(candidates) == 1:
        target = candidates[0]
    if target is None:
        return False
    subprocess.run(["wmctrl", "-ic", target], check=True, timeout=2)
    return True


@lru_cache(maxsize=1)
def adapted_script(path, mtime):
    code = path.read_bytes()
    code = re.sub(
        rb"(function canClick\s*\(e\)\s*\{)",
        lambda match: match[0] + b"\n    if (lumiboxLampaWindow() && e && e.isTrusted && e.button === 0) return true;",
        code, count=1,
    )
    signature = rb"(if\s*\(Platform\.is\(['\"]webos['\"]\)\s*&&\s*typeof window\.close[^\n]+?\)\s*window\.close\(\);?)"
    code = re.sub(signature, lambda match: b"if (lumiboxLampaExit()) return;\n    " + match[0],
                  code, count=1)
    code = re.sub(rb"(if\s*\(a\.out\)\s*\{)(\s*out\(\);)",
                  lambda match: match[1] + b"\n              if (lumiboxLampaExit()) return;" + match[2],
                  code, count=1)
    code = re.sub(rb"(var noout\s*=\s*)(Platform\.is\('browser'\)\s*\|\|\s*Platform\.desktop\(\))",
                  lambda match: match[1] + b"!lumiboxLampaWindow() && (" + match[2] + b")",
                  code, count=1)
    return code + b"""

function lumiboxLampaWindow() {
  if (window.__lumiBoxLampa === true) return true;
  try { return sessionStorage.getItem('lumibox-tv') === '1'; }
  catch (_) { return false; }
}

function lumiboxLampaExit() {
  if (!lumiboxLampaWindow()) return false;
  fetch('/__lumibox/close', {
    method: 'POST', mode: 'cors', keepalive: true, headers: {'X-LumiBox-Lampa': '1'}
  }).then(function (response) {
    if (!response.ok) window.close();
  }).catch(function () { window.close(); });
  return true;
}

if (lumiboxLampaWindow()) {
  let readingMovie = false;
  const openRequestedMovie = async () => {
    if (readingMovie || document.hidden || !window.appready || !window.Lampa) return;
    readingMovie = true;
    try {
      const response = await fetch('/__lumibox/movie', {headers: {'X-LumiBox-Lampa': '1'}, cache: 'no-store'});
      const id = response.ok ? Number(await response.text()) : 0;
      if (Number.isSafeInteger(id) && id > 0) {
        Lampa.Activity.push({
          component: 'full', id, method: 'movie', source: 'tmdb',
          card: {id, source: 'tmdb', media_type: 'movie'}
        });
      }
    } catch (_) {
    } finally { readingMovie = false; }
  };
  window.setInterval(openRequestedMovie, 2500);
  document.addEventListener('visibilitychange', openRequestedMovie);
}
"""


class Handler(SimpleHTTPRequestHandler):
    def document(self, television):
        source = (Path(self.directory) / "index.html").read_bytes()
        query = b"'app.min.js?lumibox=" + VERSION.encode("ascii") + b"&v='"
        source = source.replace(b"'app.min.js?v='", query, 1)
        if not television:
            return source
        return re.sub(rb"<head(?:\s[^>]*)?>", lambda match: match[0] +
                      b'<base href="/"><script>window.__lumiBoxLampa=true;'
                      b'try {sessionStorage.setItem("lumibox-tv","1");}catch(_){}</script>',
                      source, flags=re.IGNORECASE, count=1)

    def send_head(self):
        path = urlsplit(self.path).path
        if path == MOVIE_PATH:
            host = self.headers.get("Host", "")
            if (self.command != "GET" or host not in {f"{name}:{self.server.server_port}" for name in HOSTS}
                    or self.headers.get("Sec-Fetch-Site") != "same-origin"
                    or self.headers.get("X-LumiBox-Lampa") != "1"):
                self.send_error(403)
                return None
            body = take_movie()
            self.send_response(200 if body else 204)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return BytesIO(body) if body else None
        if path not in (TV_PATH, "/", "/index.html", "/app.min.js"):
            return super().send_head()
        try:
            if path != "/app.min.js":
                body = self.document(path == TV_PATH)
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
            self.send_header("X-LumiBox-Movies", "1")
        self.end_headers()
        return BytesIO(body)

    def log_request(self, code="-", size="-"):
        if self.path != MOVIE_PATH:
            super().log_request(code, size)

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
