#!/usr/bin/env python3
"""Install optional upstream components and manage their user services."""
import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit
from core import CONFIG, DATA, SERVICES, VERSION, service_command
import updater
import mihomo

BIN = DATA / "bin"
UNITS = Path(os.environ.get("XDG_CONFIG_HOME", Path.home()/".config")) / "systemd/user"
UPSTREAM = {"mihomo": "MetaCubeX/mihomo", "torrserver": "YouROK/TorrServer"}
LAMPA_REPO = "https://github.com/yumata/lampa.git"

def run(args, **kw):
    return subprocess.run(args, check=True, **kw)

def get(url, timeout=90):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "LumiBox/"+VERSION}), timeout=timeout)

def release(repo, timeout=90):
    with get("https://api.github.com/repos/"+repo+"/releases/latest", timeout) as response:
        return json.load(response)

def select_asset(assets, component):
    for pattern in ({
        "torrserver": [r"TorrServer-linux-amd64"],
        "mihomo": [r"mihomo-linux-amd64-v1-v[\d.]+\.gz", r"mihomo-linux-amd64-compatible-v[\d.]+\.gz"]
    })[component]:
        for asset in assets:
            if re.fullmatch(pattern, asset["name"]): return asset
    raise RuntimeError("Не найдена совместимая сборка "+component)

def download_binary(component, reuse_installed=False):
    target = BIN / component
    if reuse_installed and target.is_file() and os.access(target, os.X_OK):
        print("Используется установленный бинарник", component)
        return
    repo = UPSTREAM[component]
    rel = release(repo)
    asset = select_asset(rel["assets"], component)
    url = asset["browser_download_url"]
    if not url.startswith("https://github.com/"+repo+"/releases/download/"):
        raise RuntimeError("Неожиданный адрес загрузки")
    print("Загрузка", asset["name"], rel["tag_name"], flush=True)
    BIN.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BIN) as td:
        raw = Path(td)/"download"
        h = hashlib.sha256()
        with get(url) as src, raw.open("wb") as out:
            while chunk := src.read(1024*1024): h.update(chunk); out.write(chunk)
        digest = asset.get("digest")
        if digest and digest != "sha256:"+h.hexdigest(): raise RuntimeError("Контрольная сумма не совпала")
        if not digest: print("В upstream отсутствует SHA256; загрузка только по HTTPS.")
        staged = Path(td)/component
        if asset["name"].endswith(".gz"):
            with gzip.open(raw,"rb") as src, staged.open("wb") as out: shutil.copyfileobj(src,out)
        else: raw.rename(staged)
        staged.chmod(0o755)
        # Smoke test before replacing a working binary on old hardware.
        run([str(staged), "-v" if component == "mihomo" else "--version"],timeout=20)
        if target.exists(): shutil.copy2(target, target.with_suffix(".previous"))
        staged.replace(target)
    print("Установлен", component)

def unit_path(key):
    return UNITS/SERVICES[key]

def unit(key, argv, work):
    def quote_arg(value):
        escaped = str(value).replace("%", "%%").replace("\\", "\\\\").replace('"', '\\"').replace("$", "$$")
        return '"' + escaped + '"'

    if any(set(str(value)) & {"\n", "\r", "\x00"} for value in [*argv, work]):
        raise ValueError("Недопустимый путь")
    work = work.absolute()
    # WorkingDirectory accepts a literal path, while ExecStart splits quoted arguments.
    directory = work.as_posix().replace("%", "%%")
    work.mkdir(parents=True, exist_ok=True)
    UNITS.mkdir(parents=True, exist_ok=True)
    unit_path(key).write_text(
        f"[Unit]\nDescription=LumiBox {key}\n[Service]\nType=simple\n"
        f"WorkingDirectory={directory}\nExecStart={' '.join(map(quote_arg, argv))}\n"
        "Restart=on-failure\nRestartSec=5\nNoNewPrivileges=yes\nUMask=0077\n"
        "[Install]\nWantedBy=default.target\n",
        encoding="utf-8", newline="\n",
    )
    run(["systemctl", "--user", "daemon-reload"])

def activate(key):
    run(service_command(key,"enable"))
    run(service_command(key,"restart"))

def install_torrserver(reuse_installed=False):
    download_binary("torrserver", reuse_installed)
    state = DATA/"torrserver"
    unit("torrserver",[BIN/"torrserver","--ip","127.0.0.1","--port","8090","--path",state],state)
    activate("torrserver")

def install_lampa():
    parent = DATA/"web"
    parent.mkdir(parents=True,exist_ok=True)
    target=parent/"lampa"
    if target.exists():
        print("Lampa уже установлена. Для обновления вручную проверьте upstream и выполните git -C", target, "pull --ff-only")
    else:
        run(["git","clone","--depth","1",LAMPA_REPO,str(target)])
    if not (target/"index.html").is_file(): raise RuntimeError("В upstream не найден index.html")
    unit("lampa", [Path.home() / ".local/bin/lumibox-components", "serve-lampa"], target)
    activate("lampa")

def install_mihomo(reuse_installed=False):
    restart = subprocess.run(service_command("mihomo", "is-active"), stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, timeout=10).returncode == 0
    download_binary("mihomo", reuse_installed)
    state=DATA/"mihomo"; state.mkdir(parents=True,exist_ok=True)
    config=state/"config.yaml"
    if not config.exists():
        default = {"mixed-port": 17890, "allow-lan": False, "bind-address": "127.0.0.1",
                   "mode": "rule", "log-level": "warning"}
        mihomo.ensure_selector(default)
        write_proxy_config(default, config)
    mihomo.prepare_socket_directory()
    unit("mihomo", [BIN/"mihomo", "-d", state, "-f", config, "-ext-ctl-unix", mihomo.SOCKET], state)
    if restart:
        run(service_command("mihomo", "restart"))
    print("Mihomo установлен. Импортируйте собственный YAML перед запуском. По умолчанию DIRECT.")

def normalize_proxy(raw):
    if not isinstance(raw,dict): raise ValueError("YAML должен содержать объект конфигурации Mihomo.")
    # Dedicated per-browser HTTP proxy, never modify host routing or expose LAN listener.
    raw.update({"mixed-port":17890,"port":0,"socks-port":0,"redir-port":0,"tproxy-port":0,
                "allow-lan":False,"bind-address":"127.0.0.1","tun":{"enable":False},
                "external-controller":"","external-controller-tls":"","external-controller-unix":"",
                "external-controller-pipe":"","dns":{"enable":False}})
    for k in ("listeners","external-ui","external-ui-url","interface-name","routing-mark","hosts"):
        raw.pop(k,None)
    return raw

def write_proxy_config(raw, config):
    import yaml
    state = config.parent
    with tempfile.TemporaryDirectory(prefix=".config-", dir=state) as directory:
        test = Path(directory) / "config.yaml"
        test.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")
        test.chmod(0o600)
        result = subprocess.run([str(BIN/"mihomo"), "-t", "-d", str(state), "-f", str(test)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
        if result.returncode:
            raise ValueError("Mihomo отклонил конфигурацию. Проверьте YAML и доступ к провайдеру.")
        if config.exists():
            backup = Path(directory) / "previous"
            shutil.copyfile(config, backup)
            backup.chmod(0o600)
            backup.replace(config.with_suffix(".previous"))
        test.replace(config)


def proxy_config(filename):
    import yaml
    state = DATA / "mihomo"
    state.mkdir(parents=True, exist_ok=True)
    source = Path(filename)
    if source.stat().st_size > 4 * 1024 * 1024:
        raise ValueError("Слишком большой YAML")
    raw = normalize_proxy(yaml.safe_load(source.read_text(encoding="utf-8")))
    mihomo.ensure_selector(raw)
    write_proxy_config(raw, state / "config.yaml")
    activate("mihomo")


def proxy_subscription(url):
    """Provision a managed provider without printing its private URL."""
    try:
        address = urlsplit(url)
        valid = address.scheme == "https" and address.hostname and not address.username and not address.password
    except ValueError:
        valid = False
    if not valid or any(char.isspace() for char in url) or len(url) > 2048:
        raise ValueError("Введите HTTPS-ссылку на подписку Mihomo.")
    state = DATA / "mihomo"
    state.mkdir(parents=True, exist_ok=True)
    config = state / "config.yaml"
    raw = normalize_proxy({
        "mode": "rule", "log-level": "warning",
        "profile": {"store-selected": True},
        "proxy-providers": {"Subscription": {"type": "http", "url": url, "interval": 86400,
                                             "header": {"User-Agent": ["mihomo"]}}},
    })
    mihomo.ensure_selector(raw)
    write_proxy_config(raw, config)
    try:
        activate("mihomo")
        for _ in range(24):
            try:
                listing = mihomo.selectors()
                count = len(set(listing.get("VPN", ("", []))[1]) - {"DIRECT"})
                if count:
                    return count
            except RuntimeError:
                pass
            time.sleep(0.5)
        raise RuntimeError("Mihomo не получил серверы. Проверьте ссылку и доступность подписки.")
    except (OSError, RuntimeError, subprocess.SubprocessError):
        backup = config.with_suffix(".previous")
        if backup.exists():
            backup.replace(config)
            activate("mihomo")
        raise


def prepare_vpn():
    import yaml
    config = DATA / "mihomo" / "config.yaml"
    raw = yaml.safe_load(config.read_text(encoding="utf-8"))
    if not mihomo.ensure_selector(raw):
        print("Группа ручного выбора уже настроена.")
        return
    active = subprocess.run(service_command("mihomo", "is-active"), stdout=subprocess.DEVNULL,
                            timeout=10).returncode == 0
    write_proxy_config(raw, config)
    if active:
        try:
            run(service_command("mihomo", "restart"), timeout=15)
        except subprocess.SubprocessError:
            config.with_suffix(".previous").replace(config)
            run(service_command("mihomo", "restart"), timeout=15)
            raise
    print("Группа ручного выбора настроена.")

def status():
    print("LumiBox",VERSION)
    for k in SERVICES:
        p=subprocess.run(service_command(k,"is-active"),text=True,capture_output=True,timeout=10)
        print(k, p.stdout.strip() or "не установлен")
    for x in ("chromium","firefox","kodi","vlc","mpv","rustdesk","wmctrl"):
        print(x,shutil.which(x) or "не найден")
    print("Настройки:",CONFIG,"Данные:",DATA)
    print("Журнал: journalctl --user -u lumibox-torrserver -n 50")
    print("Установка: lumibox-components install [torrserver|lampa|mihomo|all]")

def main():
    parser=argparse.ArgumentParser()
    sub=parser.add_subparsers(dest="cmd",required=True)
    p=sub.add_parser("install"); p.add_argument("component",choices=["all","torrserver","lampa","mihomo"])
    p.add_argument("--reuse-installed", action="store_true", help="использовать ранее скачанные бинарники")
    p=sub.add_parser("proxy-config"); p.add_argument("path")
    sub.add_parser("prepare-vpn")
    sub.add_parser("serve-lampa")
    for command in ("status", "check-update", "update", "update-token", "auto-update", "auto-update-run"):
        p = sub.add_parser(command)
        if command == "auto-update":
            p.add_argument("state", choices=("on", "off"))
    a=parser.parse_args()
    if a.cmd=="install":
        installers = {"torrserver": lambda: install_torrserver(a.reuse_installed),
                      "lampa": install_lampa, "mihomo": lambda: install_mihomo(a.reuse_installed)}
        failures = []
        for key in installers if a.component == "all" else [a.component]:
            try:
                installers[key]()
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                failures.append(key)
                print(f"{key}: {exc}", file=sys.stderr)
        if failures:
            raise RuntimeError("Не удалось установить компоненты: " + ", ".join(failures))
    elif a.cmd=="proxy-config": proxy_config(a.path)
    elif a.cmd == "prepare-vpn": prepare_vpn()
    elif a.cmd=="status": status()
    elif a.cmd == "serve-lampa":
        from lampa import serve
        serve(DATA / "web/lampa")
    elif a.cmd == "update-token":
        if updater.set_token():
            if (CONFIG / updater.DISABLED_NAME).exists():
                updater.update()
            else:
                run(["systemctl", "--user", "enable", "--now", "lumibox-update.timer"])
                run(["systemctl", "--user", "start", "--no-block", "lumibox-update.service"])
    elif a.cmd == "auto-update":
        if a.state == "on":
            run(["systemctl", "--user", "enable", "--now", "lumibox-update.timer"])
            (CONFIG / updater.DISABLED_NAME).unlink(missing_ok=True)
            run(["systemctl", "--user", "start", "--no-block", "lumibox-update.service"])
        else:
            CONFIG.mkdir(mode=0o700, parents=True, exist_ok=True)
            (CONFIG / updater.DISABLED_NAME).touch(mode=0o600)
            run(["systemctl", "--user", "disable", "--now", "lumibox-update.timer"])
    else:
        automatic = a.cmd == "auto-update-run"
        updater.update(apply=automatic or a.cmd == "update", automatic=automatic)
if __name__=="__main__":
    try: main()
    except Exception as e:
        print("Ошибка:",e); raise SystemExit(1)
