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
import urllib.request
from pathlib import Path
from core import CONFIG, DATA, SERVICES, VERSION, service_command
import updater
import mihomo

BIN = DATA / "bin"
UNITS = Path(os.environ.get("XDG_CONFIG_HOME", Path.home()/".config")) / "systemd/user"

def run(args, **kw):
    return subprocess.run(args, check=True, **kw)

def get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "LumiBox/"+VERSION}), timeout=90)

def release(repo):
    with get("https://api.github.com/repos/"+repo+"/releases/latest") as response:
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
    repo = {"mihomo":"MetaCubeX/mihomo","torrserver":"YouROK/TorrServer"}[component]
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
        run(["git","clone","--depth","1","https://github.com/yumata/lampa.git",str(target)])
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
        config.write_text("mixed-port: 17890\nallow-lan: false\nbind-address: 127.0.0.1\nmode: rule\nlog-level: warning\nrules:\n  - MATCH,DIRECT\n")
        config.chmod(0o600)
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

def proxy_config(filename):
    import yaml
    state=DATA/"mihomo"
    state.mkdir(parents=True,exist_ok=True)
    source=Path(filename)
    if source.stat().st_size>4*1024*1024: raise ValueError("Слишком большой YAML")
    raw=normalize_proxy(yaml.safe_load(source.read_text()))
    config=state/"config.yaml"
    with tempfile.NamedTemporaryFile(mode="w",dir=state,suffix=".yaml",delete=False) as t:
        test=Path(t.name); yaml.safe_dump(raw,t,allow_unicode=True,sort_keys=False)
    try:
        run([str(BIN/"mihomo"),"-t","-d",str(state),"-f",str(test)],timeout=60)
        if config.exists(): shutil.copy2(config,config.with_suffix(".previous"))
        test.replace(config); config.chmod(0o600)
    finally:
        test.unlink(missing_ok=True)
    activate("mihomo")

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
    sub.add_parser("serve-lampa")
    for command in ("status", "check-update", "update", "update-token", "auto-update"):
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
    elif a.cmd=="status": status()
    elif a.cmd == "serve-lampa":
        from lampa import serve
        serve(DATA / "web/lampa")
    elif a.cmd == "update-token": updater.set_token()
    elif a.cmd == "auto-update":
        if a.state == "on":
            if not updater.read_token():
                raise RuntimeError("Для приватного LumiBox сначала выполните update-token.")
            run(["systemctl", "--user", "enable", "--now", "lumibox-update.timer"])
        else:
            run(["systemctl", "--user", "disable", "--now", "lumibox-update.timer"])
    else: updater.update(apply=a.cmd == "update")
if __name__=="__main__":
    try: main()
    except Exception as e:
        print("Ошибка:",e); raise SystemExit(1)
