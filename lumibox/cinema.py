"""TMDB movie releases with a daily, bounded offline cache."""
from dataclasses import dataclass
from datetime import date, timedelta
from http.client import HTTPException, HTTPSConnection
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from concurrent.futures import ThreadPoolExecutor

from core import CONFIG, HOME

CACHE = Path(os.environ.get("XDG_CACHE_HOME", HOME / ".cache")) / "lumibox/cinema"
KINDS = {"cinema": "2|3", "digital": "4"}
TOKEN_FILE = CONFIG / "tmdb-token"
TTL = 86400
POSTER_HOST = "image.tmdb.org"
MIHOMO_PORT = 17890
POSTER_LIMIT = 320 * 1024


@dataclass(frozen=True)
class Movie:
    id: int
    title: str
    poster: str


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def atomic_write(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".tmp-", dir=path.parent) as directory:
        staged = Path(directory) / "data"
        staged.write_bytes(data)
        staged.chmod(0o600)
        staged.replace(path)


def has_token():
    return TOKEN_FILE.is_file()


def set_token(token):
    if not re.fullmatch(r"[A-Za-z0-9._-]{20,600}", token):
        raise ValueError("Введите API Read Access Token из настроек TMDB.")
    atomic_write(TOKEN_FILE, token.encode("ascii"))


def region_code(value):
    region = value.strip().upper()
    if region and not re.fullmatch(r"[A-Z]{2}", region, flags=re.ASCII):
        raise ValueError("Введите двухбуквенный код страны или оставьте поле пустым.")
    return region


def read_url(url, limit, token=""):
    request = Request(url, headers={"User-Agent": "LumiBox"})
    if token:
        request.add_unredirected_header("Authorization", "Bearer " + token)
    with build_opener(NoRedirect()).open(request, timeout=7) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Ответ TMDB слишком большой.")
    return data


def release_query(kind, region, today=None):
    today = today or date.today()
    query = {
        "language": "ru-RU", "sort_by": "popularity.desc", "include_adult": "false",
        "release_date.gte": (today - timedelta(days=28)).isoformat(),
        "release_date.lte": today.isoformat(), "with_release_type": KINDS[kind],
    }
    if region:
        query["region"] = region
    return "https://api.themoviedb.org/3/discover/movie?" + urlencode(query)


def movies(items):
    results = {}
    for row in items:
        if not isinstance(row, dict):
            continue
        movie_id, title, poster = row.get("id"), row.get("title"), row.get("poster_path", row.get("poster"))
        if type(movie_id) is not int or movie_id < 1 or not isinstance(title, str) or not title.strip():
            continue
        poster = poster if isinstance(poster, str) and re.fullmatch(r"/[A-Za-z0-9_]{1,90}\.jpg", poster) else ""
        results.setdefault(movie_id, Movie(movie_id, title.strip()[:120], poster))
        if len(results) == 12:
            break
    return list(results.values())


def cached(region):
    try:
        raw = json.loads((CACHE / "catalog.json").read_text(encoding="utf-8"))
        if raw["region"] == region:
            return {kind: movies(raw[kind]) for kind in KINDS}, float(raw["checked_at"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {}, 0


def poster_file(movie):
    return CACHE / movie.poster.lstrip("/") if movie.poster else None


def read_poster(path):
    # CONNECT keeps TLS validation for TMDB and uses Mihomo regardless of desktop proxy settings.
    connection = HTTPSConnection("127.0.0.1", MIHOMO_PORT, timeout=7)
    connection.set_tunnel(POSTER_HOST, 443)
    try:
        connection.request("GET", "/t/p/w185" + path, headers={"Host": POSTER_HOST, "User-Agent": "LumiBox"})
        response = connection.getresponse()
        if response.status != 200:
            return b""
        data = response.read(POSTER_LIMIT + 1)
        return data if len(data) <= POSTER_LIMIT else b""
    finally:
        connection.close()


def fetch_poster(movie):
    path = poster_file(movie)
    if path and not path.is_file():
        try:
            data = read_poster(movie.poster)
            if data.startswith(b"\xff\xd8"):
                atomic_write(path, data)
        except (OSError, ValueError, HTTPException):
            pass


def refresh_posters(catalog):
    posters = {movie.poster: movie for entries in catalog.values() for movie in entries if movie.poster}
    pending = [movie for movie in posters.values() if not poster_file(movie).is_file()]
    if pending:
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(fetch_poster, pending))
    for path in CACHE.glob("*.jpg"):
        if f"/{path.name}" not in posters:
            path.unlink(missing_ok=True)
    return any(not poster_file(movie).is_file() for movie in posters.values())


def refresh(region, force=False):
    existing, stamp = cached(region)
    if not force and existing and time.time() - stamp < TTL:
        pending = refresh_posters(existing)
        return existing, "Часть постеров недоступна через Mihomo." if pending else ""
    try:
        with TOKEN_FILE.open(encoding="ascii") as stream:
            token = stream.read(604).strip()
        if not re.fullmatch(r"[A-Za-z0-9._-]{20,600}", token):
            return existing, "Проверьте токен TMDB в настройках."
        result = {kind: movies(json.loads(read_url(release_query(kind, region), 512 * 1024, token))["results"])
                  for kind in KINDS}
        data = {"region": region, "checked_at": time.time()}
        for kind, entries in result.items():
            data[kind] = [vars(movie) for movie in entries]
        atomic_write(CACHE / "catalog.json", json.dumps(data, ensure_ascii=False).encode("utf-8"))
        pending = refresh_posters(result)
        return result, "Часть постеров недоступна через Mihomo." if pending else ""
    except FileNotFoundError:
        return existing, "Добавьте токен TMDB, чтобы загрузить киноновинки."
    except HTTPError as exc:
        if exc.code in (401, 403):
            return existing, "TMDB отклонил токен. Проверьте его в настройках."
    except (OSError, URLError, ValueError, KeyError, TypeError):
        pass
    return existing, "TMDB недоступен. " + ("Показан сохранённый список." if existing else "Повторите позже.")
