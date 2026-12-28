#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
if [[ $(id -u) == 0 ]]; then echo "Запустите без sudo; установщик сам запросит права для apt."; exit 1; fi
if [[ $(uname -m) != x86_64 ]]; then echo "Эта сборка рассчитана на Linux x86_64."; exit 1; fi
deps=1; components=0; autostart=1
while (($#)); do
 case "$1" in
  --skip-apt) deps=0;;
  --components) components=1;;
  --no-autostart) autostart=0;;
  *) echo "Использование: ./install.sh [--skip-apt] [--components] [--no-autostart]"; exit 2;;
 esac
 shift
done
if ((deps)); then
 sudo apt-get update
 sudo apt-get install -y python3 python3-gi gir1.2-gtk-3.0 python3-yaml git chromium vlc mpv kodi thunar wmctrl xdotool iproute2 xfce4-terminal network-manager network-manager-gnome
fi
config="${XDG_CONFIG_HOME:-$HOME/.config}"
mkdir -p "$HOME/.local/bin" "$config/autostart" "$HOME/.local/share/applications" "$config/systemd/user"
/usr/bin/python3 lumibox/updater.py
install -m 644 systemd/lumibox-update.{service,timer} "$config/systemd/user/"
systemctl --user daemon-reload || echo "Таймер обновления будет доступен после входа в сеанс Xfce."
for name in lumibox lumibox-components lumibox-home; do
 case "$name" in
 lumibox) code='exec /usr/bin/python3 "$APP/app.py" "$@"';;
 lumibox-components) code='exec /usr/bin/python3 "$APP/components.py" "$@"';;
 lumibox-home) code='wmctrl -F -a LumiBox || exec /usr/bin/python3 "$APP/app.py"';;
 esac
 launcher="$(mktemp "$HOME/.local/bin/.$name.XXXXXXXX")"
 {
  printf '%s\n' '#!/bin/sh' 'APP=$(readlink -ef "${XDG_DATA_HOME:-$HOME/.local/share}/lumibox/app/current") || exit 1'
  printf '%s\n' "$code"
 } > "$launcher"
 chmod 755 "$launcher"
 mv -f "$launcher" "$HOME/.local/bin/$name"
done
if [[ ! -f "$config/lumibox/auto-update.disabled" ]]; then
 systemctl --user enable --now lumibox-update.timer || echo "Таймер обновления будет доступен после входа в сеанс Xfce."
fi
desktop="$HOME/.local/share/applications/lumibox.desktop"
cat > "$desktop" <<EOF
[Desktop Entry]
Type=Application
Name=LumiBox
Comment=Телевизионная оболочка
Exec="$HOME/.local/bin/lumibox-home"
Icon=video-display
Terminal=false
Categories=AudioVideo;
EOF
if ((autostart)); then cp "$desktop" "$config/autostart/lumibox.desktop"; else rm -f "$config/autostart/lumibox.desktop"; fi
# Use a dedicated shortcut, leave an existing mapping untouched.
if command -v xfconf-query >/dev/null && xfconf-query -c xfce4-keyboard-shortcuts -l >/dev/null 2>&1; then
 key='/commands/custom/<Super>Home'
 if ! xfconf-query -c xfce4-keyboard-shortcuts -p "$key" >/dev/null 2>&1; then
  xfconf-query -c xfce4-keyboard-shortcuts -p "$key" -n -t string -s "$HOME/.local/bin/lumibox-home" || true
 fi
fi
if ((components)); then "$HOME/.local/bin/lumibox-components" install all --reuse-installed; fi
echo "Готово. Запуск: $HOME/.local/bin/lumibox-home"
echo "Компоненты: $HOME/.local/bin/lumibox-components install all"
echo "Автозапуск оболочки включается при входе пользователя; автоматический вход настройте в Mint отдельно."
