#!/usr/bin/env python3
"""Native GTK3 launcher for a television/remote."""
import shutil
import subprocess
import threading
import time
from pathlib import Path
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk, GLib, Pango
from core import VERSION, load_settings, save_settings, browser_command, available, service_command, valid_url
import remote
import wireguard

CSS = b"""
window, dialog { background: #101622; color: #eef4fa; }
label { color: #eef4fa; }
.hero { font-size: 34px; font-weight: 800; color: #ffffff; }
.sub { font-size: 15px; color: #a6b6cc; }
.clock { font-size: 25px; font-weight: 700; }
button.tile { background-image: none; background-color: #202c41; color: white; border: 2px solid #2b3b53; border-radius: 18px; padding: 18px; box-shadow: none; }
button.tile:focus, button.tile:hover { border: 3px solid #78f3cf; background-color: #284354; color: white; }
button.tile.primary { background-color: #21564f; border-color: #367768; }
button.tile.primary:focus { border-color: #78f3cf; background-color: #2b786b; }
.tile-title { font-size: 24px; font-weight: 700; }
.tile-sub { color: #c0cddd; font-size: 14px; }
button.small { color: white; background-image: none; background-color: #25334b; border-radius: 10px; padding: 10px; }
button.small:focus { border: 2px solid #78f3cf; }
entry { color: #eaf3ff; background: #222f45; }
"""
class Launcher(Gtk.Window):
    def __init__(self):
        super().__init__(title="LumiBox")
        self.set_default_size(1100, 650)
        self.settings = load_settings()
        self.buttons = []
        self.remote = None
        self.wg_profiles = []
        self.wg_reading = False
        self.wg_error = ""
        self.wg_dialog_widgets = None
        self.connect("destroy", self.shutdown)
        self.connect("key-press-event", self.key)
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        root.set_border_width(28)
        self.add(root)
        header = Gtk.Box(spacing=8)
        brand = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        brand.pack_start(self.label("LumiBox", "hero"), False, False, 0)
        brand.pack_start(self.label("Ваш домашний кинотеатр", "sub"), False, False, 0)
        header.pack_start(brand, True, True, 0)
        self.clock = self.label("", "clock")
        header.pack_end(self.clock, False, False, 0)
        root.pack_start(header, False, False, 0)
        self.status = self.label("", "sub")
        root.pack_start(self.status, False, False, 0)
        self.wg_status = self.label("WireGuard · проверка…", "sub")
        self.wg_status.set_ellipsize(Pango.EllipsizeMode.END)
        root.pack_start(self.wg_status, False, False, 0)
        grid = Gtk.Grid(column_homogeneous=True, row_homogeneous=True, column_spacing=15, row_spacing=15)
        root.pack_start(grid, True, True, 0)
        tiles = [
            ("video-display", "Lampa", "Каталог фильмов", lambda: self.web(self.settings["lampa_url"], True), True),
            ("web-browser", "Браузер", "Интернет и поиск", lambda: self.web(self.settings["browser_home"]), False),
            ("applications-multimedia", "Kodi", "Медиатека и IPTV", lambda: self.run(["kodi", "-fs"]), False),
            ("media-playback-start", "VLC / MPV", "Открыть файл или поток", self.player, False),
            ("folder-videos", "Файлы", "Фильмы и накопители", lambda: self.run(["thunar", str(Path.home())]), False),
            ("network-server", "TorrServer", "Локальный сервер", lambda: self.web("http://127.0.0.1:8090/"), False),
            ("network-vpn", "Сеть и пульт", "WireGuard, Mihomo, смартфон", self.network_dialog, False),
            ("preferences-system", "Настройки", "Сеть, службы, приложения", self.options, False),
            ("system-shutdown", "Питание", "Сон и выключение", self.power, False),
        ]
        for i, (icon, title, sub, callback, primary) in enumerate(tiles):
            btn = Gtk.Button()
            btn.get_style_context().add_class("tile")
            if primary: btn.get_style_context().add_class("primary")
            b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            b.set_valign(Gtk.Align.CENTER)
            b.set_halign(Gtk.Align.CENTER)
            image = Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.DIALOG)
            image.set_pixel_size(46)
            b.pack_start(image, False, False, 0)
            b.pack_start(self.label(title, "tile-title"), False, False, 0)
            b.pack_start(self.label(sub, "tile-sub"), False, False, 0)
            btn.add(b)
            btn.connect("clicked", lambda _, func=callback: func())
            grid.attach(btn, i % 3, i // 3, 1, 1)
            self.buttons.append(btn)
        root.pack_end(self.label("↑ ↓ ← →  Навигация     OK / Enter  Выбор     Super+Home  Главное меню     F11  Полноэкранный режим", "sub"), False, False, 0)
        self.refresh()
        GLib.timeout_add_seconds(5, self.refresh)
        self.restore_remote()
        GLib.timeout_add_seconds(20, self.restore_remote)
        self.show_all()
        self.buttons[0].grab_focus()
        self.fullscreen()
    @staticmethod
    def label(text, style):
        l = Gtk.Label(label=text)
        l.get_style_context().add_class(style)
        return l
    def refresh(self):
        self.clock.set_text(time.strftime("%H:%M"))
        self.status.set_text("TorrServer: " + ("в сети" if available(8090) else "нет соединения") +
            "   •   Lampa: " + ("локальный сервер" if available(8765) else "внешний адрес / не запущена") +
            "   •   Прокси браузера: " + ("включён" if self.settings["proxy"] and available(17890) else "прямой / не запущен"))
        self.poll_wireguard()
        return True

    def shutdown(self, _):
        if self.remote:
            self.remote.stop()
        Gtk.main_quit()

    def restore_remote(self):
        if not self.settings["remote_interface"]:
            return GLib.SOURCE_CONTINUE
        try:
            candidates = remote.interfaces()
            preferred = [
                (address, subnet)
                for label, (address, subnet) in candidates.items()
                if label.split(" · ", 1)[0] == self.settings["remote_interface"]
            ]
            if self.remote and (self.remote.server_address[0], self.remote.network) not in preferred:
                self.remote.stop()
                self.remote = None
            if preferred and not self.remote:
                self.remote = remote.RemoteServer(*preferred[0])
                self.remote.start()
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        return GLib.SOURCE_CONTINUE

    def network_dialog(self):
        d, area = self.dialog("Сеть и пульт")
        self.small(area, "WireGuard", self.wireguard_dialog)
        self.small(area, "Прокси браузера (Mihomo)", self.proxy_dialog)
        self.small(area, "Веб-пульт со смартфона", self.remote_dialog)
        d.show_all()
        d.run()
        d.destroy()

    def remote_dialog(self):
        d, area = self.dialog("Веб-пульт LumiBox")
        address = self.label("", "sub")
        address.set_selectable(True)
        area.pack_start(address, False, False, 0)
        choose = Gtk.ComboBoxText()
        area.pack_start(choose, False, False, 0)
        try:
            addresses = remote.interfaces()
        except (OSError, subprocess.SubprocessError, ValueError):
            addresses = {}
        for label in addresses:
            choose.append(label, label)
        choose.set_active(0)
        instructions = self.label("Откройте адрес на смартфоне в той же доверенной сети Wi-Fi.\nВведите код с этого экрана.", "sub")
        area.pack_start(instructions, False, False, 0)

        def display():
            if self.remote:
                address.set_text(f"{self.remote.url}\nКод · {self.remote.code}")
            elif addresses:
                address.set_text("Пульт выключен. Выберите локальный интерфейс.")
            else:
                address.set_text("Подключите Ethernet или Wi-Fi с локальным IPv4-адресом.")

        def start():
            label = choose.get_active_id()
            if not label:
                return
            if not shutil.which("xdotool") or not shutil.which("wmctrl"):
                return self.message("Для веб-пульта установите xdotool и wmctrl.")
            host, subnet = addresses[label]
            try:
                if not self.remote or self.remote.server_address[0] != host:
                    replacement = remote.RemoteServer(host, subnet)
                    if self.remote:
                        self.remote.stop()
                    self.remote = replacement
                    self.remote.start()
                self.settings["remote_interface"] = label.split(" · ", 1)[0]
                save_settings(self.settings)
            except OSError as exc:
                return self.message(f"Не удалось включить веб-пульт. {exc}")
            display()

        def stop():
            self.settings["remote_interface"] = ""
            if self.remote:
                self.remote.stop()
                self.remote = None
            save_settings(self.settings)
            display()

        self.small(area, "Включить на выбранном интерфейсе", start)
        self.small(area, "Выключить и сбросить код", stop)
        display()
        d.show_all()
        d.run()
        d.destroy()

    def poll_wireguard(self):
        if self.wg_reading:
            return
        self.wg_reading = True

        def worker():
            try:
                GLib.idle_add(self.show_wireguard, wireguard.profiles(), "")
            except (OSError, RuntimeError) as exc:
                GLib.idle_add(self.show_wireguard, [], str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def show_wireguard(self, profiles, error):
        self.wg_reading = False
        self.wg_profiles = profiles
        self.wg_error = error
        active = [p.name for p in profiles if p.state == "activated"]
        if error:
            state = "NetworkManager недоступен"
        elif active:
            state = "активен · " + ", ".join(active)
        elif any(p.state for p in profiles):
            state = "подключение…"
        else:
            state = "отключён"
        self.wg_status.set_text("WireGuard · " + state)
        if self.wg_dialog_widgets:
            self.wg_dialog_widgets()

    def wireguard_dialog(self):
        d, area = self.dialog("WireGuard")
        status = self.label("", "sub")
        status.set_line_wrap(True)
        area.pack_start(status, False, False, 0)
        select = Gtk.ComboBoxText()
        area.pack_start(select, False, False, 0)
        pending = False
        previous_profiles = None
        preferred = self.settings["wireguard_uuid"]
        requested = None

        def display(*_):
            nonlocal previous_profiles, requested
            if previous_profiles != self.wg_profiles:
                selected = requested or select.get_active_id() or preferred
                previous_profiles = self.wg_profiles
                select.remove_all()
                for profile in self.wg_profiles:
                    select.append(profile.uuid, f"{profile.name} ({profile.uuid[:8]})")
                if select.set_active_id(selected):
                    requested = None
                else:
                    select.set_active(0)
            current = next((p for p in self.wg_profiles if p.uuid == select.get_active_id()), None)
            if pending:
                status.set_text("NetworkManager выполняет операцию…")
            elif self.wg_error:
                status.set_text(self.wg_error)
            elif current:
                states = {"activated": "активен", "activating": "подключается", "deactivating": "отключается"}
                state = states.get(current.state, current.state or "отключён")
                auto = "включено" if current.autoconnect else "выключено"
                status.set_text(f"Туннель {state} · автоподключение {auto}")
            else:
                status.set_text("Импортируйте файл WireGuard .conf или выберите профиль NetworkManager.")

        def perform(action, filename=None):
            nonlocal pending, preferred
            selected = select.get_active_id()
            if pending or (not filename and not selected):
                return
            pending = True
            d.set_response_sensitive(Gtk.ResponseType.CLOSE, False)
            display()

            def finish(result, error):
                nonlocal pending, requested
                pending = False
                if result and action in ("connect", "auto-on"):
                    self.settings["wireguard_uuid"] = result
                    save_settings(self.settings)
                if self.wg_dialog_widgets is display:
                    d.set_response_sensitive(Gtk.ResponseType.CLOSE, True)
                    requested = result
                    display()
                if error:
                    self.message(error)
                self.poll_wireguard()

            def worker():
                try:
                    if filename:
                        result = wireguard.import_profile(filename)
                    else:
                        wireguard.change(selected, self.settings["wireguard_uuid"], action)
                        result = selected
                    GLib.idle_add(finish, result, "")
                except (OSError, ValueError, RuntimeError) as exc:
                    GLib.idle_add(finish, None, str(exc))

            threading.Thread(target=worker, daemon=True).start()

        def import_file():
            if pending:
                return
            chooser = Gtk.FileChooserDialog(title="Конфигурация WireGuard", parent=d,
                                            action=Gtk.FileChooserAction.OPEN)
            chooser.add_buttons("Отмена", Gtk.ResponseType.CANCEL, "Импортировать", Gtk.ResponseType.OK)
            filter_conf = Gtk.FileFilter()
            filter_conf.set_name("WireGuard (*.conf)")
            filter_conf.add_pattern("*.conf")
            chooser.add_filter(filter_conf)
            filename = chooser.get_filename() if chooser.run() == Gtk.ResponseType.OK else None
            chooser.destroy()
            if filename:
                perform("import", filename)

        select.connect("changed", display)
        self.small(area, "Импортировать .conf", import_file)
        self.small(area, "Подключить выбранный туннель", lambda: perform("connect"))
        self.small(area, "Отключить выбранный туннель", lambda: perform("disconnect"))
        self.small(area, "Включить автоподключение", lambda: perform("auto-on"))
        self.small(area, "Выключить автоподключение", lambda: perform("auto-off"))
        d.connect("delete-event", lambda *_: pending)
        self.wg_dialog_widgets = display
        display()
        self.poll_wireguard()
        d.show_all()
        d.run()
        self.wg_dialog_widgets = None
        d.destroy()
    def key(self, _, event):
        name = Gdk.keyval_name(event.keyval)
        if name == "F11":
            state = self.get_window().get_state()
            self.unfullscreen() if state & Gdk.WindowState.FULLSCREEN else self.fullscreen()
            return True
        if name in ("Left", "Right", "Up", "Down", "Home", "Return", "KP_Enter"):
            focus = self.get_focus()
            i = self.buttons.index(focus) if focus in self.buttons else 0
            if name in ("Return", "KP_Enter"):
                self.buttons[i].clicked()
                return True
            if name == "Home": i = 0
            if name == "Left": i = i-1 if i%3 else i
            if name == "Right": i = i+1 if i%3 != 2 else i
            if name == "Up": i = max(0, i-3) if i>=3 else i
            if name == "Down": i = min(8, i+3) if i<6 else i
            self.buttons[i].grab_focus()
            return True
        return False
    def message(self, text):
        d = Gtk.MessageDialog(transient_for=self, modal=True, buttons=Gtk.ButtonsType.OK, text=text)
        d.run(); d.destroy()
    def run(self, args):
        try:
            subprocess.Popen(args, start_new_session=True)
        except OSError as e:
            self.message("Не удалось запустить: " + str(e))
    def web(self, url, app=False):
        # Local server pages must remain reachable without a VPN.
        proxy = self.settings["proxy"] and not url.startswith("http://127.0.0.1:8090")
        if proxy and not available(17890):
            self.message("Прокси выбран, но Mihomo не запущен. Включите службу или выберите прямое соединение.")
            return
        try: self.run(browser_command(url, proxy, app))
        except (ValueError, RuntimeError) as e: self.message(str(e))
    def player(self):
        if shutil.which("vlc"):
            self.run(["vlc"])
        elif shutil.which("mpv"):
            d = Gtk.FileChooserDialog(title="Открыть видео", parent=self, action=Gtk.FileChooserAction.OPEN)
            d.add_buttons("Отмена", Gtk.ResponseType.CANCEL, "Открыть", Gtk.ResponseType.OK)
            if d.run() == Gtk.ResponseType.OK: self.run(["mpv", "--fs", "--", d.get_filename()])
            d.destroy()
        else: self.message("Установите VLC или MPV.")
    def action(self, key, verb):
        def task():
            try:
                p = subprocess.run(service_command(key, verb), capture_output=True, text=True, timeout=25)
                if p.returncode:
                    GLib.idle_add(self.message, p.stderr.strip() or "Ошибка службы.")
            except (OSError, subprocess.TimeoutExpired) as e: GLib.idle_add(self.message, str(e))
            GLib.idle_add(self.refresh)
        threading.Thread(target=task, daemon=True).start()
    def dialog(self, title):
        d = Gtk.Dialog(title=title, transient_for=self, modal=True)
        d.set_default_size(600, 360)
        d.add_button("Закрыть", Gtk.ResponseType.CLOSE)
        area = d.get_content_area()
        area.set_border_width(18); area.set_spacing(12)
        return d, area
    def small(self, area, title, fn):
        b = Gtk.Button(label=title)
        b.get_style_context().add_class("small")
        b.connect("clicked", lambda _: fn())
        area.pack_start(b, False, False, 0)
    def proxy_dialog(self):
        d, area = self.dialog("Прокси браузера")
        area.pack_start(self.label("Mihomo • локальный HTTP-порт 17890", "sub"), False, False, 0)
        switch = Gtk.CheckButton(label="Использовать прокси для новых окон Chromium")
        switch.set_active(self.settings["proxy"])
        def changed(w):
            self.settings["proxy"] = w.get_active()
            save_settings(self.settings); self.refresh()
        switch.connect("toggled", changed)
        area.pack_start(switch, False, False, 0)
        self.small(area, "Запустить Mihomo", lambda: self.action("mihomo", "start"))
        self.small(area, "Остановить Mihomo", lambda: self.action("mihomo", "stop"))
        self.small(area, "Импорт конфигурации YAML", self.import_proxy)
        area.pack_start(self.label("Kodi, TorrServer и остальные программы не переключаются.\nДля нового режима откройте новое окно браузера.", "sub"), False, False, 0)
        d.show_all(); d.run(); d.destroy()
    def import_proxy(self):
        d = Gtk.FileChooserDialog(title="Конфигурация Mihomo", parent=self, action=Gtk.FileChooserAction.OPEN)
        d.add_buttons("Отмена", Gtk.ResponseType.CANCEL, "Импортировать", Gtk.ResponseType.OK)
        if d.run() == Gtk.ResponseType.OK:
            filename = d.get_filename(); d.destroy()
            self.run(["xfce4-terminal", "--hold", "--execute", str(Path.home()/".local/bin/lumibox-components"), "proxy-config", filename])
        else: d.destroy()
    def options(self):
        d, area = self.dialog("Настройки LumiBox " + VERSION)
        for key, title in (("lampa_url", "Адрес Lampa"), ("browser_home", "Стартовая страница браузера")):
            area.pack_start(self.label(title, "sub"), False, False, 0)
            e = Gtk.Entry(); e.set_text(self.settings[key])
            area.pack_start(e, False, False, 0)
            def commit(_, k=key, field=e):
                if not valid_url(field.get_text()):
                    self.message("Укажите правильный HTTP/HTTPS адрес."); return
                self.settings[k] = field.get_text(); save_settings(self.settings)
            self.small(area, "Сохранить " + title.lower(), lambda f=commit: f(None))
        self.small(area, "Сеть / Wi-Fi", lambda: self.run(["nm-connection-editor"]))
        self.small(area, "Перезапустить TorrServer", lambda: self.action("torrserver", "restart"))
        self.small(area, "Обновление компонентов / диагностика", lambda: self.run(["xfce4-terminal", "--hold", "--execute", str(Path.home()/".local/bin/lumibox-components"), "status"]))
        self.small(area, "Обновление LumiBox", self.update_dialog)
        self.small(area, "RustDesk (если установлен)", lambda: self.run(["rustdesk"]))
        self.small(area, "Рабочий стол Linux", lambda: (d.response(Gtk.ResponseType.CLOSE), self.iconify()))
        d.show_all(); d.run(); d.destroy()
    def update_dialog(self):
        d, area = self.dialog("Обновление LumiBox")
        command = str(Path.home() / ".local/bin/lumibox-components")
        for label, args in (
            ("Сохранить токен GitHub для релизов", ["update-token"]),
            ("Проверить обновления", ["check-update"]),
            ("Установить обновление сейчас", ["update"]),
            ("Включить ежедневное автообновление", ["auto-update", "on"]),
            ("Выключить автообновление", ["auto-update", "off"]),
        ):
            self.small(area, label, lambda a=args: self.run(["xfce4-terminal", "--hold", "--execute", command, *a]))
        d.show_all()
        d.run()
        d.destroy()
    def power(self):
        d, area = self.dialog("Питание")
        def confirm(verb, label):
            q = Gtk.MessageDialog(transient_for=d, modal=True, buttons=Gtk.ButtonsType.YES_NO, text=label + "?")
            result = q.run(); q.destroy()
            if result == Gtk.ResponseType.YES: self.run(["systemctl", verb])
        for verb, label in (("suspend", "Перейти в сон"), ("reboot", "Перезагрузить"), ("poweroff", "Выключить")):
            self.small(area, label, lambda v=verb,l=label: confirm(v,l))
        d.show_all(); d.run(); d.destroy()

if __name__ == "__main__":
    css = Gtk.CssProvider(); css.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    Launcher(); Gtk.main()
