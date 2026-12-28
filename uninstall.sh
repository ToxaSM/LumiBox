#!/usr/bin/env bash
set -euo pipefail
if [[ $(id -u) == 0 ]]; then echo "Запустите от обычного пользователя"; exit 1; fi
conf="${XDG_CONFIG_HOME:-$HOME/.config}"
data="${XDG_DATA_HOME:-$HOME/.local/share}/lumibox"
systemctl --user disable --now lumibox-update.timer 2>/dev/null || true
systemctl --user stop lumibox-update.service 2>/dev/null || true
rm -f "$conf/systemd/user/lumibox-update.timer" "$conf/systemd/user/lumibox-update.service" "$conf/lumibox/github-release-token"
for s in torrserver mihomo lampa; do
 systemctl --user disable --now "lumibox-$s.service" 2>/dev/null || true
 rm -f "$conf/systemd/user/lumibox-$s.service"
done
systemctl --user daemon-reload || true
key='/commands/custom/<Super>Home'
if [[ "$(xfconf-query -c xfce4-keyboard-shortcuts -p "$key" 2>/dev/null || true)" == "$HOME/.local/bin/lumibox-home" ]]; then
 xfconf-query -c xfce4-keyboard-shortcuts -p "$key" -r || true
fi
rm -f "$conf/autostart/lumibox.desktop" "$HOME/.local/share/applications/lumibox.desktop" "$HOME/.local/bin/lumibox" "$HOME/.local/bin/lumibox-components" "$HOME/.local/bin/lumibox-home"
rm -rf -- "$data/app"
echo "Оболочка и службы удалены; пользовательские настройки, кеш, конфигурации и данные сохранены в $data."
