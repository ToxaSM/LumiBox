"""Verify GitHub release assets and activate an app-only update atomically."""
import getpass
import hashlib
import io
import json
import os
import re
import shutil
import stat
import sys
import tarfile
import tempfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from core import CONFIG, DATA, DEFAULTS, VERSION, load_settings

MAX_ASSET = 4 * 1024 * 1024
MAX_PAYLOAD = 2 * 1024 * 1024
REQUIRED = {"app.py", "components.py", "core.py", "updater.py", "remote.py",
            "remote.html", "wireguard.py", "lampa.py", "mihomo.py", "cursor.py",
            "app_updates.py", "logos.py", "logo_assets.py", "cinema.py", "cinema_view.py", "diagnostics.py",
            "power_policy.py"}
TOKEN_NAME = "github-release-token"
STATUS_NAME = "update-status.json"
DISABLED_NAME = "auto-update.disabled"
ASSET_HOSTS = {"release-assets.githubusercontent.com", "objects.githubusercontent.com",
               "github-releases.githubusercontent.com"}


def version(value):
    match = re.fullmatch(r"v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", value)
    if not match:
        raise ValueError("Ожидается стабильная версия X.Y.Z.")
    return tuple(map(int, match.groups()))


def archive_name(value):
    return f"LumiBox-{value}-Linux-x64.tar.gz"


def status():
    """Return a version and whether restarting is enough to use it."""
    installed = installed_version()
    if version(installed) > version(VERSION):
        return installed, True
    try:
        raw = json.loads((CONFIG / STATUS_NAME).read_text(encoding="utf-8"))
        repo = load_settings()["release_repo"] or DEFAULTS["release_repo"]
        newest = raw["latest"]
        if raw["repo"].lower() == repo.lower() and version(newest) > version(VERSION):
            return newest, False
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


def save_status(repo, newest):
    CONFIG.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".update-", dir=CONFIG) as directory:
        stage = Path(directory) / "status.json"
        stage.write_text(json.dumps({"repo": repo, "latest": newest}), encoding="utf-8")
        stage.replace(CONFIG / STATUS_NAME)


def installed_version():
    try:
        installed = os.readlink(DATA / "app/current").split("_", 1)[0].removeprefix("v")
        version(installed)
    except (OSError, ValueError):
        return VERSION
    return installed


class ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if (req.get_header("Accept") != "application/octet-stream"
                or target.scheme != "https" or target.netloc not in ASSET_HOSTS):
            raise RuntimeError("GitHub вернул неподдерживаемый адрес перенаправления.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(path, token, accept, limit):
    host = "https://github.com" if "/releases/download/" in path else "https://api.github.com"
    request = Request(host + path, headers={
        "User-Agent": "LumiBox/" + VERSION,
        "Accept": accept,
        "X-GitHub-Api-Version": "2022-11-28",
    })
    if token:
        request.add_unredirected_header("Authorization", "Bearer " + token)
    try:
        with build_opener(ReleaseRedirect()).open(request, timeout=20) as response:
            data = response.read(limit + 1)
    except HTTPError as exc:
        if exc.code in (401, 403, 404):
            raise RuntimeError(f"GitHub вернул HTTP {exc.code}. Проверьте доступность релиза. Для приватного репозитория потребуется токен Contents: Read-only.") from None
        raise RuntimeError(f"Ошибка GitHub HTTP {exc.code}.") from None
    except (URLError, OSError):
        raise RuntimeError("Не удалось скачать релиз GitHub. Проверьте подключение.") from None
    if len(data) > limit:
        raise ValueError("Ответ GitHub превышает допустимый размер.")
    return data


def set_token():
    if not sys.stdin.isatty():
        raise RuntimeError("Запустите команду настройки токена в терминале.")
    value = getpass.getpass("GitHub fine-grained token (пусто — удалить): ").strip()
    path = CONFIG / TOKEN_NAME
    if not value:
        path.unlink(missing_ok=True)
        (CONFIG / STATUS_NAME).unlink(missing_ok=True)
        print("Токен удалён.")
        return False
    if not re.fullmatch(r"github_pat_[A-Za-z0-9_]{20,250}", value):
        raise ValueError("Ожидается fine-grained personal access token GitHub.")
    CONFIG.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=CONFIG, mode="w", encoding="ascii", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(value + "\n")
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    print("Токен сохранён.")
    return True


def read_token():
    path = CONFIG / TOKEN_NAME
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return ""
    if not stat.S_ISREG(mode) or stat.S_IMODE(mode) != 0o600:
        raise RuntimeError("Файл токена GitHub должен быть обычным файлом с правами 600.")
    with path.open(encoding="ascii") as stream:
        token = stream.read(300).strip()
    if not re.fullmatch(r"github_pat_[A-Za-z0-9_]{20,250}", token):
        raise ValueError("Проверьте формат токена релизов GitHub.")
    return token


def unpack(data, release_version):
    """Read only flat, regular app files. The archive installer is never executed."""
    root = f"LumiBox-{release_version}/lumibox/"
    payload = {}
    size = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode="r|gz") as archive:
        for index, member in enumerate(archive):
            if index >= 128:
                raise ValueError("Слишком много объектов в архиве.")
            if not member.isfile() and not member.isdir():
                raise ValueError("Архив содержит ссылку или специальный файл.")
            parts = member.name.split("/")
            if parts[0] != f"LumiBox-{release_version}" or any(
                    part in ("", ".", "..") or "\\" in part for part in parts):
                raise ValueError("Недопустимый путь в архиве.")
            size += member.size
            if size > MAX_PAYLOAD:
                raise ValueError("Распакованный релиз слишком большой.")
            if member.isdir() or not member.name.startswith(root):
                continue
            name = member.name[len(root):]
            if name in payload or not re.fullmatch(r"[a-z][a-z0-9_]*\.(?:py|html)", name):
                raise ValueError("Недопустимый файл приложения.")
            with archive.extractfile(member) as source:
                payload[name] = source.read()
    return payload


def install_payload(payload, release_version, only_newer=False):
    import fcntl

    version(release_version)
    if not REQUIRED <= payload.keys():
        raise ValueError("В релизе отсутствуют файлы приложения.")
    expected = f'VERSION = "{release_version}"'.encode("ascii")
    if expected not in payload["core.py"].splitlines():
        raise ValueError("Версия приложения не соответствует версии релиза.")
    for name, content in payload.items():
        if name.endswith(".py"):
            compile(content, name, "exec")
    app = DATA / "app"
    app.mkdir(parents=True, exist_ok=True)
    with (app / ".install.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = app / "current"
        if only_newer and current.is_symlink():
            if version(release_version) <= version(installed_version()):
                return False
        with tempfile.TemporaryDirectory(prefix=".install-", dir=app) as directory:
            stage = Path(directory)
            suffix = stage.name.removeprefix(".install-")
            target = app / f"v{release_version}_{suffix}"
            files = stage / "app"
            files.mkdir()
            for name, content in payload.items():
                (files / name).write_bytes(content)
            previous = os.readlink(current) if current.is_symlink() else None
            files.rename(target)
            try:
                link = stage / "current"
                link.symlink_to(target.name, target_is_directory=True)
                link.replace(current)
            except OSError:
                shutil.rmtree(target)
                raise
        for old in app.iterdir():
            if (old.name not in (target.name, previous)
                    and re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+_[a-z0-9_]+", old.name)
                    and old.is_dir() and not old.is_symlink()):
                shutil.rmtree(old, ignore_errors=True)
    return True


def update(apply=False, automatic=False):
    repo = load_settings()["release_repo"] or DEFAULTS["release_repo"]
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", repo) or repo.split("/")[1] in (".", ".."):
        raise ValueError("Некорректный адрес репозитория обновлений.")
    if automatic and (CONFIG / DISABLED_NAME).exists():
        return
    token = read_token()
    if token and repo.lower() != DEFAULTS["release_repo"].lower():
        raise ValueError("Токен выпусков LumiBox разрешён только для " + DEFAULTS["release_repo"] + ".")
    path = f"/repos/{repo}/releases"
    latest = json.loads(fetch(path + "/latest", token, "application/vnd.github+json", 512 * 1024))
    tag = latest["tag_name"]
    if latest.get("draft") or latest.get("prerelease") or not tag.startswith("v"):
        raise ValueError("GitHub не вернул стабильный релиз LumiBox.")
    release_version = tag[1:]
    current = installed_version()
    print(f"Установлено {current}, последний релиз {release_version}.", flush=True)
    if version(release_version) <= version(current):
        save_status(repo, release_version)
        return
    assets = [asset for asset in latest["assets"] if asset.get("name") == archive_name(release_version)]
    if len(assets) != 1:
        raise RuntimeError("В релизе не найден архив LumiBox Linux x64.")
    asset = assets[0]
    digest = asset.get("digest") or ""
    if (not re.fullmatch(r"sha256:[0-9a-f]{64}", digest) or type(asset.get("id")) is not int
            or type(asset.get("size")) is not int or not 0 < asset["size"] <= MAX_ASSET):
        raise ValueError("У файла релиза отсутствует проверяемая контрольная сумма или размер.")
    save_status(repo, release_version)
    if not apply:
        return
    asset_path = f"{path}/assets/{asset['id']}" if token else f"/{repo}/releases/download/{tag}/{asset['name']}"
    data = fetch(asset_path, token, "application/octet-stream", MAX_ASSET)
    if len(data) != asset["size"] or "sha256:" + hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Размер или SHA-256 архива не совпадает с данными GitHub.")
    if install_payload(unpack(data, release_version), release_version, only_newer=True):
        print("Обновление установлено. Новая версия откроется при следующем запуске LumiBox.")


if __name__ == "__main__":
    from logos import packed_module

    source = Path(__file__).parent
    payload = {path.name: path.read_bytes()
               for pattern in ("*.py", "*.html") for path in source.glob(pattern)}
    if "logo_assets.py" not in payload:
        payload["logo_assets.py"] = packed_module()
    install_payload(payload, VERSION)
