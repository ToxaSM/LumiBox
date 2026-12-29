#!/usr/bin/env python3
"""Native GTK3 launcher for a television/remote."""
import shutil
import subprocess
import threading
from datetime import datetime
import os
from pathlib import Path
from math import hypot
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk, GdkPixbuf, GLib, Pango
from core import ADBLOCK_PLUS_URL, CONFIG, VERSION, load_settings, save_settings, browser_command, browser_profile, available, service_command, valid_url
import cursor
import desktop
import cinema
from cinema_view import Shelf
import components
import diagnostics
import lampa
import logos
import mihomo
import power_policy
import remote
import updater
import wireguard

CSS = b"""
window, dialog { background: #101622; color: #eef4fa; }
label { color: #eef4fa; }
.hero { font-size: 34px; font-weight: 800; color: #ffffff; }
.sub { font-size: 15px; color: #a6b6cc; }
.clock { font-size: 25px; font-weight: 700; }
button.tile { background-image: none; background-color: #202c41; color: white; border: 2px solid #2b3b53; border-radius: 13px; padding: 6px; box-shadow: none; }
button.tile:focus, button.tile:hover { border: 3px solid #78f3cf; background-color: #284354; color: white; }
button.tile.primary { background-color: #21564f; border-color: #367768; }
button.tile.primary:focus { border-color: #78f3cf; background-color: #2b786b; }
.tile-title { font-size: 24px; font-weight: 700; }
button.small { color: white; background-image: none; background-color: #25334b; border-radius: 10px; padding: 10px; }
button.small:focus { border: 2px solid #78f3cf; }
button.header-tool { color: white; background-image: none; background-color: #25334b; border: 2px solid #2b3b53; border-radius: 8px; padding: 5px 8px; }
button.header-tool:focus, button.header-tool:hover { border-color: #78f3cf; background-color: #284354; }
dialog button, messagedialog button, filechooser button { color: #ffffff; background-image: none; background-color: #25334b; border: 2px solid #637790; text-shadow: none; box-shadow: none; }
dialog button:hover, dialog button:focus, messagedialog button:hover, messagedialog button:focus, filechooser button:hover, filechooser button:focus { color: #ffffff; background-color: #284354; border-color: #78f3cf; }
dialog button:disabled { color: #b7c7da; background-color: #202c41; }
dialog checkbutton check { background: #182337; border: 1px solid #a6b6cc; color: #101622; }
dialog checkbutton check:checked { background: #78f3cf; }
dialog checkbutton:focus check { border-color: #78f3cf; }
dialog entry { border: 1px solid #637790; }
dialog entry:focus { border-color: #78f3cf; }
dialog entry placeholder { color: #b7c7da; }
popover, popover contents, menu, menuitem, tooltip, tooltip label { background: #182337; color: #eef4fa; }
menuitem:hover, menuitem:focus { background: #284354; }
filechooser treeview, filechooser sidebar, filechooser list, filechooser row { background: #182337; color: #eef4fa; }
filechooser treeview:selected, filechooser row:selected { background: #284354; color: #ffffff; }
button.tile.compact { padding: 4px; border-radius: 12px; }
.shortcut-title { font-size: 19px; font-weight: 700; }
.shortcut-mark { border-radius: 6px; min-width: 29px; min-height: 20px; padding: 2px; color: white; font-weight: 800; font-size: 12px; }
.mark-youtube { background-color: #cc2028; }
.state-up { color: #63e3a1; }
.state-down { color: #ff777c; }
button.update-badge { background-image: none; background-color: #41361c; color: #ffd675; padding: 2px 6px; border-radius: 6px; }
button.cinema-tab, button.film-poster { color: white; background-image: none; background-color: #202c41; border: 2px solid #2b3b53; border-radius: 9px; padding: 4px; box-shadow: none; }
button.cinema-tab.selected { background-color: #22584f; }
button.cinema-tab:focus, button.film-poster:focus { border-color: #78f3cf; background-color: #284354; }
entry { color: #eaf3ff; background: #222f45; }
"""
class Launcher(Gtk.Window):
    def __init__(self):
        super().__init__(title="LumiBox")
        self.set_default_size(1100, 650)
        self.settings = load_settings()
        try:
            self.settings["cinema_region"] = cinema.region_code(self.settings["cinema_region"])
        except ValueError:
            self.settings["cinema_region"] = ""
        self.normal_animations = Gtk.Settings.get_default().get_property("gtk-enable-animations")
        self.cinema_busy = False
        self.refresh_count = 0
        self.vpn_polling = False
        self.vpn_route = None
        self.buttons = []
        self.apps = desktop.Applications()
        self.app_updates_active = False
        self.restart_requested = False
        self.cursor = cursor.for_desktop()
        self.cursor_timer = GLib.timeout_add(200, self.cursor.poll) if self.cursor else None
        self.remote = None
        self.wg_profiles = []
        self.wg_reading = False
        self.wg_error = ""
        self.wg_dialog_widgets = None
        self.connect("destroy", self.shutdown)
        self.connect("key-press-event", self.key)
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        root.set_border_width(20)
        self.add(root)
        header = Gtk.Box(spacing=8)
        brand = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        title = self.label("LumiBox", "hero")
        title.set_xalign(0)
        version = self.label("v" + VERSION, "sub")
        version.set_xalign(0)
        brand.pack_start(title, False, False, 0)
        version_row = Gtk.Box(spacing=6)
        version_row.pack_start(version, False, False, 0)
        self.update_badge = Gtk.Button(no_show_all=True, valign=Gtk.Align.CENTER)
        self.update_badge.get_style_context().add_class("update-badge")
        update_icon = Gtk.Image.new_from_icon_name("software-update-available-symbolic", Gtk.IconSize.MENU)
        self.update_badge.set_image(update_icon)
        self.update_badge.set_always_show_image(True)
        update_icon.show()
        self.update_badge.connect("clicked", lambda _: self.update_dialog())
        version_row.pack_start(self.update_badge, False, False, 0)
        brand.pack_start(version_row, False, False, 0)
        header.pack_start(brand, False, False, 0)
        self.clock = self.label("", "clock")
        self.date = self.label("", "sub")
        time_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, valign=Gtk.Align.CENTER)
        for label in (self.clock, self.date):
            label.set_xalign(0.5)
            time_box.pack_start(label, False, False, 0)
        controls = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        shortcuts = Gtk.Box(spacing=4)
        self.header_actions = []
        for icon, caption, action in (
            ("network-wireless-symbolic", "Сеть и пульт", self.network_dialog),
            ("preferences-system-symbolic", "Настройки", self.options),
            ("system-shutdown-symbolic", "Питание", self.power),
        ):
            button = Gtk.Button(image=Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.MENU))
            button.set_always_show_image(True)
            button.get_style_context().add_class("header-tool")
            button.set_tooltip_text(caption)
            button.get_accessible().set_name(caption)
            button.connect("clicked", lambda _, callback=action: callback())
            shortcuts.pack_start(button, False, False, 0)
            self.header_actions.append(button)
        controls.pack_start(shortcuts, False, False, 0)
        self.vpn_button = Gtk.Button(label="VPN · выкл.")
        self.vpn_icon = Gtk.Image.new_from_icon_name("network-vpn-symbolic", Gtk.IconSize.MENU)
        self.vpn_button.set_image(self.vpn_icon)
        self.vpn_button.set_always_show_image(True)
        self.vpn_button.get_style_context().add_class("small")
        self.vpn_button.set_tooltip_text("Выбор сервера Mihomo")
        self.vpn_button.connect("clicked", lambda _: self.vpn_dialog())
        self.vpn_button.set_halign(Gtk.Align.END)
        controls.pack_start(self.vpn_button, False, False, 0)
        header.pack_end(controls, False, False, 0)
        header.set_center_widget(time_box)
        root.pack_start(header, False, False, 0)
        self.indicators = {}
        status = Gtk.Box(spacing=18)
        for key, symbol, label in (
            ("torrserver", "network-server-symbolic", "TorrServer"),
            ("lampa", "video-display-symbolic", "Lampa"),
            ("proxy", "network-transmit-receive-symbolic", "Прокси"),
            ("wireguard", "network-vpn-symbolic", "WireGuard"),
        ):
            item = Gtk.Box(spacing=5)
            icon = Gtk.Image.new_from_icon_name(symbol, Gtk.IconSize.MENU)
            icon.set_pixel_size(18)
            text = self.label(label, "sub")
            text.set_ellipsize(Pango.EllipsizeMode.END)
            text.set_max_width_chars(32)
            item.pack_start(icon, False, False, 0)
            item.pack_start(text, True, True, 0)
            status.pack_start(item, False, False, 0)
            self.indicators[key] = (icon, text)
        self.wg_status = self.indicators["wireguard"][1]
        self.indicator("wireguard", False, "WireGuard", "Проверка…")
        root.pack_start(status, False, False, 0)
        grid = Gtk.Grid(column_homogeneous=True, row_homogeneous=True, column_spacing=10, row_spacing=8)
        root.pack_start(grid, True, True, 0)
        tiles = [
            ("video-display", "Lampa", "Каталог фильмов", self.open_lampa, True),
            ("web-browser", "Браузер", "Интернет и поиск", lambda: self.web(self.settings["browser_home"]), False),
            ("applications-multimedia", "Kodi", "Медиатека и IPTV",
             lambda: self.native("kodi", ["kodi", "-fs"], ("kodi", "kodi.bin"), check_process=True), False),
            ("media-playback-start", "VLC / MPV", "Открыть файл или поток", self.player, False),
            ("folder-videos", "Файлы", "Фильмы и накопители",
             lambda: self.native("thunar", ["thunar", str(Path.home())], ("thunar",)), False),
            ("network-server", "TorrServer", "Локальный сервер",
             lambda: self.web("http://127.0.0.1:8090/", True, "torrserver"), False),
        ]
        for i, (icon, title, sub, callback, primary) in enumerate(tiles):
            btn = Gtk.Button()
            btn.get_style_context().add_class("tile")
            if primary: btn.get_style_context().add_class("primary")
            b = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            b.set_valign(Gtk.Align.CENTER)
            b.set_halign(Gtk.Align.CENTER)
            if i == 0:
                image = self.logo("lampa", 34)
            else:
                image = Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.DIALOG)
                image.set_pixel_size(20 if i == 1 else 30)
            b.pack_start(image, False, False, 0)
            b.pack_start(self.label(title, "tile-title"), False, False, 0)
            btn.set_tooltip_text(sub)
            btn.add(b)
            btn.connect("clicked", lambda _, func=callback: func())
            if i == 1:
                btn.get_style_context().add_class("compact")
                browser = Gtk.Grid(column_homogeneous=True, row_homogeneous=True,
                                   column_spacing=7, row_spacing=7)
                browser.attach(btn, 0, 0, 2, 1)
                self.youtube = self.shortcut("YouTube", "▶", "youtube",
                                             lambda: self.web("https://www.youtube.com/", True, "youtube"))
                self.hdrezka = self.shortcut("HDRezka", "HD", "hdrezka", self.open_hdrezka)
                browser.attach(self.youtube, 0, 1, 1, 1)
                browser.attach(self.hdrezka, 1, 1, 1, 1)
                grid.attach(browser, 1, 0, 1, 1)
            else:
                grid.attach(btn, i % 3, i // 3, 1, 1)
            self.buttons.append(btn)
        monitor = self.get_display().get_primary_monitor()
        height = monitor.get_geometry().height if monitor else 720
        self.shelf = Shelf(self.open_movie, self.cinema_dialog, height, self.settings["low_power"])
        root.pack_start(self.shelf, False, False, 0)
        root.pack_end(self.label("↑ ↓ ← →  Навигация     OK / Enter  Выбор     Super+Home  Главное меню", "sub"), False, False, 0)
        self.apply_low_power()
        self.refresh()
        GLib.timeout_add_seconds(5, self.refresh)
        self.restore_remote()
        GLib.timeout_add_seconds(20, self.restore_remote)
        self.restore_display_policy()
        GLib.timeout_add_seconds(8, self.restore_display_policy)
        self.refresh_cinema()
        GLib.timeout_add_seconds(3600, self.start_cinema_refresh)
        try:
            lampa.register_desktop()
        except OSError as exc:
            print(f"LumiBox: {exc}", flush=True)
        self.show_all()
        self.buttons[0].grab_focus()
        self.fullscreen()
    @staticmethod
    def label(text, style):
        l = Gtk.Label(label=text)
        l.get_style_context().add_class(style)
        return l

    def shortcut(self, title, symbol, brand, action):
        button = Gtk.Button()
        for style in ("tile", "compact"):
            button.get_style_context().add_class(style)
        row = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        if brand == "hdrezka":
            icon = self.logo(brand, 32)
        else:
            icon = self.label(symbol, "shortcut-mark")
            icon.get_style_context().add_class("mark-" + brand)
        row.pack_start(icon, False, False, 0)
        row.pack_start(self.label(title, "shortcut-title"), False, False, 0)
        button.add(row)
        button.connect("clicked", lambda _: action())
        return button

    @staticmethod
    def logo(brand, pixels):
        loader = GdkPixbuf.PixbufLoader()
        loader.connect("size-prepared", lambda decoder, width, height: decoder.set_size(
            max(1, round(width * pixels / max(width, height))),
            max(1, round(height * pixels / max(width, height))),
        ))
        loader.write(logos.image_data(brand))
        loader.close()
        pixbuf = loader.get_pixbuf()
        if brand == "hdrezka":
            # Clip the source's white corners while preserving the white lettering.
            width, height = pixbuf.get_width(), pixbuf.get_height()
            source = pixbuf.get_pixels()
            rgba = bytearray()
            radius = min(width, height) / 2 - 0.55
            for y in range(height):
                for x in range(width):
                    offset = y * pixbuf.get_rowstride() + x * pixbuf.get_n_channels()
                    distance = hypot(x + 0.5 - width / 2, y + 0.5 - height / 2)
                    alpha = round(255 * max(0, min(1, radius + 0.5 - distance)))
                    rgba.extend((*source[offset:offset + 3], alpha))
            pixbuf = GdkPixbuf.Pixbuf.new_from_bytes(
                GLib.Bytes.new(bytes(rgba)), GdkPixbuf.Colorspace.RGB, True, 8, width, height, width * 4)
        return Gtk.Image.new_from_pixbuf(pixbuf)

    def open_hdrezka(self):
        if self.settings["hdrezka_url"]:
            self.web(self.settings["hdrezka_url"], True, "hdrezka")
        else:
            self.options(focus_url="hdrezka_url")

    def open_lampa(self):
        url = self.settings["lampa_url"]
        try:
            lampa.register_desktop()
            desktop = lampa.desktop_url(url)
            if desktop != url and not lampa.desktop_available(desktop):
                desktop = url
            self.web(desktop, True, "lampa")
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            self.message(str(exc))

    def open_movie(self, movie_id):
        url = self.settings["lampa_url"]
        try:
            lampa.register_desktop()
            screen = lampa.desktop_url(url)
            if screen != url and lampa.desktop_available(screen, movies=True):
                if self.settings["proxy"] and not available(17890):
                    self.web(screen, True, "lampa")
                    return
                lampa.queue_movie(movie_id)
                self.web(screen, True, "lampa")
            else:
                supported = screen != url and lampa.desktop_available(screen)
                target = screen if supported else url
                instance = desktop.browser_instance(target)
                if self.apps.existing("lampa", lambda window: window.instance == instance):
                    self.message("Для перехода к карточке закройте текущее окно Lampa и снова выберите фильм.")
                else:
                    self.web(lampa.movie_url(target, movie_id), True, "lampa")
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            self.message(str(exc))

    def apply_low_power(self):
        low_power = self.settings["low_power"]
        Gtk.Settings.get_default().set_property("gtk-enable-animations", self.normal_animations and not low_power)
        if self.shelf.low_power != low_power:
            self.shelf.low_power = low_power
            self.shelf.render()

    def start_cinema_refresh(self):
        self.refresh_cinema()
        return GLib.SOURCE_CONTINUE

    def refresh_cinema(self, force=False):
        if self.cinema_busy:
            return
        region = self.settings["cinema_region"]
        cached, _ = cinema.cached(region)
        if cached and cached != self.shelf.catalog:
            self.shelf.set_catalog(cached, "")
        self.cinema_busy = True

        def finish(catalog, status):
            self.cinema_busy = False
            if region == self.settings["cinema_region"]:
                self.shelf.set_catalog(catalog, status)
            else:
                self.refresh_cinema(force=True)

        def worker():
            GLib.idle_add(finish, *cinema.refresh(region, force))

        threading.Thread(target=worker, daemon=True).start()

    def refresh(self):
        now = datetime.now()
        weekdays = ("Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье")
        self.clock.set_text(f"{now:%H:%M}")
        self.date.set_text(f"{weekdays[now.weekday()]}, {now:%d.%m.%Y}")
        state = updater.status()
        if state:
            newest, ready = state
            tip = (f"LumiBox {newest} установлен · требуется перезапуск" if ready else
                   f"Доступно обновление LumiBox {newest}")
            self.update_badge.get_accessible().set_name(tip)
            self.update_badge.set_tooltip_text(tip)
            self.update_badge.show()
        else:
            self.update_badge.hide()
        for key, title, port in (("torrserver", "TorrServer", 8090), ("lampa", "Lampa", 8765)):
            active = available(port)
            self.indicator(key, active, title, "в сети" if active else "локальная служба недоступна")
        proxy = self.settings["proxy"] and available(17890)
        self.indicator("proxy", proxy, "Прокси", "включён в браузере" if proxy else "прямое соединение")
        self.refresh_vpn(proxy)
        if not self.settings["low_power"] or self.refresh_count % 3 == 0:
            self.poll_wireguard()
        self.refresh_count += 1
        return True

    def refresh_vpn(self, reachable, force=False, poll=True):
        enabled = self.settings["proxy"]
        if not enabled or not reachable:
            self.vpn_route = None
        if poll and enabled and reachable and not self.vpn_polling and (force or self.refresh_count % 3 == 0):
            self.vpn_polling = True

            def finish(route):
                self.vpn_polling = False
                if self.settings["proxy"]:
                    self.vpn_route = route
                    self.refresh_vpn(available(17890), poll=False)

            def worker():
                try:
                    route = mihomo.browser_route()
                except RuntimeError:
                    route = ""
                GLib.idle_add(finish, route)

            threading.Thread(target=worker, daemon=True).start()

        route = self.vpn_route
        if not enabled:
            label, detail, active = "выкл.", "Прокси Chromium выключен", False
        elif not reachable:
            label, detail, active = "недоступен", "Служба Mihomo не отвечает", False
        elif route in ("DIRECT", "PASS"):
            label, detail, active = "выкл.", f"Маршрут по умолчанию: {route}", False
        elif route in ("REJECT", "REJECT-DROP"):
            label, detail, active = "выкл.", f"Маршрут по умолчанию: {route}", False
        elif route:
            label, detail, active = "вкл.", f"Маршрут по умолчанию: {route}", True
        else:
            label, detail, active = "прокси", "Прокси Chromium включён. Маршрут не определён.", False
        style = self.vpn_icon.get_style_context()
        style.remove_class("state-down" if active else "state-up")
        style.add_class("state-up" if active else "state-down")
        self.vpn_button.set_label("VPN · " + label)
        self.vpn_button.set_tooltip_text(detail + " · для новых окон Chromium")

    def indicator(self, key, active, label, detail=""):
        icon, text = self.indicators[key]
        style = icon.get_style_context()
        style.remove_class("state-down" if active else "state-up")
        style.add_class("state-up" if active else "state-down")
        text.set_text(label)
        icon.get_parent().set_tooltip_text(label + (" · " + detail if detail else ""))

    def shutdown(self, _):
        if self.cursor:
            GLib.source_remove(self.cursor_timer)
            self.cursor.close()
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
        self.indicator("wireguard", bool(active), "WireGuard", state)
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
            if name == "Home":
                self.buttons[0].grab_focus()
                return True
            if self.shelf.navigate(focus, name, self.buttons):
                return True
            if focus in self.header_actions:
                index = self.header_actions.index(focus)
                if name in ("Return", "KP_Enter"):
                    focus.clicked()
                elif name == "Down":
                    self.vpn_button.grab_focus()
                elif name in ("Left", "Right"):
                    step = 1 if name == "Right" else -1
                    self.header_actions[max(0, min(len(self.header_actions) - 1, index + step))].grab_focus()
                return True
            if focus in (self.update_badge, self.vpn_button, self.youtube, self.hdrezka):
                if name in ("Return", "KP_Enter"):
                    focus.clicked()
                else:
                    neighbors = {
                        self.update_badge: {"Right": self.vpn_button, "Down": self.buttons[0]},
                        self.vpn_button: {"Down": self.buttons[2], "Up": self.header_actions[1], "Left": self.update_badge
                                          if self.update_badge.get_visible() else self.vpn_button},
                        self.youtube: {"Left": self.buttons[0], "Right": self.hdrezka,
                                       "Up": self.buttons[1], "Down": self.buttons[4]},
                        self.hdrezka: {"Left": self.youtube, "Right": self.buttons[2],
                                       "Up": self.buttons[1], "Down": self.buttons[4]},
                    }
                    neighbors[focus].get(name, focus).grab_focus()
                return True
            i = self.buttons.index(focus) if focus in self.buttons else 0
            if name in ("Return", "KP_Enter"):
                self.buttons[i].clicked()
                return True
            if name == "Up" and i < 3:
                target = self.update_badge if i == 0 and self.update_badge.get_visible() else self.vpn_button
                target.grab_focus()
                return True
            if (name, i) in (("Down", 1), ("Up", 4)):
                self.youtube.grab_focus()
                return True
            last_row = len(self.buttons) - 3
            if name == "Down" and i >= last_row:
                self.shelf.focus_card((i - last_row) * 2)
                return True
            if name == "Left": i = i-1 if i%3 else i
            if name == "Right": i = i+1 if i%3 != 2 else i
            if name == "Up": i = max(0, i-3) if i>=3 else i
            if name == "Down": i += 3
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

    def native(self, key, args, classes, check_process=False):
        self.application(key, args, lambda window: desktop.app_window(window, classes),
                         classes if check_process else ())

    def application(self, key, args, match, processes=(), windowed=False):
        try:
            self.apps.launch(key, args, match, processes, windowed)
        except OSError as exc:
            self.message("Не удалось запустить: " + str(exc))

    def terminal(self, key, title, *args):
        command = str(Path.home() / ".local/bin/lumibox-components")
        self.application(key, ["xfce4-terminal", "--disable-server", "--hold", "--title=" + title,
                               "--execute", command, *args],
                         lambda window: window.product == "xfce4-terminal" and window.title == title)

    def web(self, url, app=False, key="browser"):
        # Local server pages must remain reachable without a VPN.
        proxy = self.settings["proxy"] and not url.startswith("http://127.0.0.1:8090")
        if proxy and not available(17890):
            self.message("Прокси выбран, но Mihomo не запущен. Включите службу или выберите прямое соединение.")
            return
        try:
            windowed = key in ("browser", "youtube", "hdrezka")
            command = browser_command(url, proxy, app, window_size=self.browser_size() if windowed else None,
                                      low_power=self.settings["low_power"])
            if app:
                instance = desktop.browser_instance(url)
                self.application(key, command, lambda window: window.instance == instance, windowed=windowed)
            else:
                profiles = (browser_profile(False), browser_profile(True))
                self.application("browser", command,
                                 lambda window: any(desktop.browser_profile(window, profile) for profile in profiles),
                                 windowed=True)
        except (ValueError, RuntimeError) as e:
            self.message(str(e))

    def browser_size(self):
        monitor = self.get_display().get_monitor_at_window(self.get_window())
        if monitor is None:
            return 950, 590
        screen = monitor.get_workarea()
        return min(1200, round(screen.width * 0.84)), min(740, round(screen.height * 0.82))

    def adblock_plus(self):
        proxy = self.settings["proxy"]
        if proxy and not available(17890):
            self.message("Для установки Adblock Plus в профиль прокси сначала запустите Mihomo.")
            return
        try:
            self.run(browser_command(ADBLOCK_PLUS_URL, proxy, low_power=self.settings["low_power"]))
        except (ValueError, RuntimeError) as exc:
            self.message(str(exc))
    def player(self):
        if shutil.which("vlc"):
            self.native("vlc", ["vlc"], ("vlc",), check_process=True)
        elif shutil.which("mpv"):
            if self.apps.existing("mpv", lambda window: desktop.app_window(window, ("mpv",)), ("mpv",)):
                return
            d = Gtk.FileChooserDialog(title="Открыть видео", parent=self, action=Gtk.FileChooserAction.OPEN)
            d.add_buttons("Отмена", Gtk.ResponseType.CANCEL, "Открыть", Gtk.ResponseType.OK)
            if d.run() == Gtk.ResponseType.OK:
                self.native("mpv", ["mpv", "--fs", "--", d.get_filename()], ("mpv",), check_process=True)
            d.destroy()
        else: self.message("Установите VLC или MPV.")
    def action(self, key, verb, finished=None):
        def task():
            try:
                p = subprocess.run(service_command(key, verb), capture_output=True, text=True, timeout=25)
                if p.returncode:
                    GLib.idle_add(self.message, p.stderr.strip() or "Ошибка службы.")
            except (OSError, subprocess.TimeoutExpired) as e: GLib.idle_add(self.message, str(e))
            GLib.idle_add(self.refresh)
            if finished:
                GLib.idle_add(finished)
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
        return b

    def proxy_switch(self, area):
        switch = Gtk.CheckButton(label="Использовать прокси для новых окон Chromium")
        switch.set_active(self.settings["proxy"])
        def changed(w):
            self.settings["proxy"] = w.get_active()
            save_settings(self.settings); self.refresh()
            self.refresh_vpn(self.settings["proxy"] and available(17890), force=True)
        switch.connect("toggled", changed)
        area.pack_start(switch, False, False, 0)

    def vpn_dialog(self):
        d, area = self.dialog("VPN · Mihomo")
        d.set_default_size(710, 460)
        status = self.label("", "sub")
        status.set_line_wrap(True)
        area.pack_start(status, False, False, 0)
        groups, servers = Gtk.ComboBoxText(), Gtk.ComboBoxText()
        for label, combo in (("Группа", groups), ("Сервер", servers)):
            area.pack_start(self.label(label, "sub"), False, False, 0)
            area.pack_start(combo, False, False, 0)
        self.proxy_switch(area)
        sort = Gtk.CheckButton(label="Сортировать по задержке", active=True)
        area.pack_start(sort, False, False, 0)
        ping_status = self.label("", "sub")
        area.pack_start(ping_status, False, False, 0)
        choices = {}
        results = {}
        cancelled = threading.Event()
        checking = False
        loading = False
        closed = False

        def display_servers(*_):
            selected = servers.get_active_id()
            servers.remove_all()
            name = groups.get_active_id()
            if name in choices:
                active, options = choices[name]
                timings = results.get(name, {})
                ordered = mihomo.order_by_delay(options, timings) if sort.get_active() else options
                for option in ordered:
                    suffix = ""
                    if option in timings:
                        value = timings[option]
                        suffix = f" · {value} мс" if value is not None else " · нет ответа"
                    servers.append(option, option + suffix)
                if not ((selected and servers.set_active_id(selected)) or (active and servers.set_active_id(active))):
                    servers.set_active(0)
            apply.set_sensitive(not loading and servers.get_active_id() is not None)
            ping.set_sensitive(not cancelled.is_set() if checking else not loading and name in choices)

        def task(group=None, server=None):
            nonlocal loading
            loading = True
            apply.set_sensitive(False)
            refresh.set_sensitive(False)
            ping.set_sensitive(checking)
            groups.set_sensitive(False)
            servers.set_sensitive(False)
            status.set_text("Чтение настроек Mihomo…" if not group else "Переключение сервера…")

            def finish(result, error):
                nonlocal loading
                if closed:
                    return
                loading = False
                refresh.set_sensitive(True)
                groups.set_sensitive(True)
                servers.set_sensitive(True)
                if error:
                    status.set_text(error)
                    display_servers()
                    return
                previous = groups.get_active_id()
                choices.clear()
                choices.update(result)
                groups.remove_all()
                for name in choices:
                    groups.append(name, name)
                if not previous or not groups.set_active_id(previous):
                    groups.set_active(0)
                display_servers()
                if not result:
                    status.set_text("Нет групп ручного выбора. Импортируйте YAML Mihomo с группой типа select.")
                elif group:
                    status.set_text(f"{group} · {result.get(group, (server, []))[0]}")
                    self.refresh_vpn(self.settings["proxy"] and available(17890), force=True)
                else:
                    status.set_text("Выберите группу и сервер.")

            def worker():
                try:
                    if group and server:
                        mihomo.select(group, server)
                    GLib.idle_add(finish, mihomo.selectors(), "")
                except RuntimeError as exc:
                    GLib.idle_add(finish, {}, str(exc))

            threading.Thread(target=worker, daemon=True).start()

        def ping_group():
            nonlocal checking
            if checking:
                cancelled.set()
                ping.set_sensitive(False)
                return
            name = groups.get_active_id()
            if name not in choices:
                return
            options = list(dict.fromkeys(choices[name][1]))
            checking = True
            cancelled.clear()
            ping.set_label("Отменить проверку")
            ping_status.set_text(f"{name} · 0 из {len(options)}")

            def progress(count, total):
                if not closed:
                    ping_status.set_text(f"{name} · проверено {count} из {total}")

            def finish(measured):
                nonlocal checking
                if closed:
                    return
                checking = False
                ping.set_label("Проверить пинг группы")
                results.setdefault(name, {}).update(measured)
                available_count = sum(delay is not None for delay in measured.values())
                ping_status.set_text(f"{name} · ответили {available_count} из {len(measured)}"
                                     + (" · проверка остановлена" if cancelled.is_set() else ""))
                display_servers()

            def worker():
                measured = mihomo.measure(options, cancelled,
                                          lambda count, total: GLib.idle_add(progress, count, total))
                GLib.idle_add(finish, measured)

            threading.Thread(target=worker, daemon=True).start()

        apply = self.small(area, "Переключить сервер", lambda: task(groups.get_active_id(), servers.get_active_id()))
        refresh = self.small(area, "Обновить список", task)
        ping = self.small(area, "Проверить пинг группы", ping_group)
        ping.set_tooltip_text("Задержка HTTPS через каждый сервер Mihomo")
        self.small(area, "Прокси браузера · запуск и импорт YAML", self.proxy_dialog)
        groups.connect("changed", display_servers)
        sort.connect("toggled", display_servers)
        d.show_all()
        task()
        d.run()
        closed = True
        cancelled.set()
        d.destroy()

    def proxy_dialog(self):
        d, area = self.dialog("Прокси браузера")
        area.pack_start(self.label("Mihomo • локальный HTTP-порт 17890", "sub"), False, False, 0)
        self.proxy_switch(area)
        self.small(area, "Запустить Mihomo", lambda: self.action("mihomo", "start"))
        self.small(area, "Остановить Mihomo", lambda: self.action("mihomo", "stop"))
        self.small(area, "Импорт конфигурации YAML", self.import_proxy)
        self.small(area, "Подключить подписку Mihomo", self.subscription_dialog)
        area.pack_start(self.label("Kodi, TorrServer и остальные программы не переключаются.\nДля нового режима откройте новое окно браузера.", "sub"), False, False, 0)
        d.show_all(); d.run(); d.destroy()
    def import_proxy(self):
        d = Gtk.FileChooserDialog(title="Конфигурация Mihomo", parent=self, action=Gtk.FileChooserAction.OPEN)
        d.add_buttons("Отмена", Gtk.ResponseType.CANCEL, "Импортировать", Gtk.ResponseType.OK)
        if d.run() == Gtk.ResponseType.OK:
            filename = d.get_filename(); d.destroy()
            self.terminal("mihomo-import", "LumiBox · Импорт Mihomo", "proxy-config", filename)
        else: d.destroy()

    def subscription_dialog(self):
        d, area = self.dialog("Подписка Mihomo")
        entry = Gtk.Entry(visibility=False, input_purpose=Gtk.InputPurpose.PASSWORD)
        entry.set_placeholder_text("HTTPS-ссылка на подписку")
        area.pack_start(entry, False, False, 0)
        status = self.label("Импорт заменит текущую конфигурацию Mihomo.", "sub")
        status.set_line_wrap(True)
        area.pack_start(status, False, False, 0)

        def finish(count, error):
            if d.get_visible():
                entry.set_sensitive(True)
                submit.set_sensitive(True)
                status.set_text(error or f"Серверов в группе VPN: {count}")
            self.refresh()

        def start():
            url = entry.get_text().strip()
            entry.set_text("")
            entry.set_sensitive(False)
            submit.set_sensitive(False)
            status.set_text("Загружаю список серверов…")

            def work():
                try:
                    GLib.idle_add(finish, components.proxy_subscription(url), "")
                except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
                    GLib.idle_add(finish, 0, str(exc))

            threading.Thread(target=work, daemon=True).start()

        submit = self.small(area, "Импортировать подписку", start)
        d.show_all()
        d.run()
        d.destroy()
    def options(self, focus_url=None):
        d, content = self.dialog("Настройки LumiBox " + VERSION)
        d.set_default_size(690, 540)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vscrollbar_policy=Gtk.PolicyType.AUTOMATIC)
        area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        scroll.add(area)
        content.pack_start(scroll, True, True, 0)
        links = Gtk.Grid(row_spacing=6, column_spacing=10)
        area.pack_start(links, False, False, 0)
        fields = {}
        for row, (key, title) in enumerate((
            ("lampa_url", "Адрес Lampa"), ("browser_home", "Стартовая страница браузера"),
            ("hdrezka_url", "Адрес HDRezka"),
        )):
            field = Gtk.Entry(hexpand=True)
            field.set_text(self.settings[key])
            if key == "hdrezka_url":
                field.set_placeholder_text("https://…")
            label = self.label(title, "sub")
            label.set_xalign(0)
            links.attach(label, 0, row, 1, 1)
            links.attach(field, 1, row, 1, 1)
            fields[key] = field

        def commit():
            values = {key: field.get_text().strip() for key, field in fields.items()}
            if any(not valid_url(value) for key, value in values.items() if key != "hdrezka_url" or value):
                self.message("Укажите правильный HTTP/HTTPS адрес.")
                return
            self.settings.update(values)
            save_settings(self.settings)
            d.response(Gtk.ResponseType.CLOSE)

        self.small(area, "Сохранить адреса", commit)
        self.small(area, "Adblock Plus · открыть Chrome Web Store",
                   lambda: (d.response(Gtk.ResponseType.CLOSE), self.adblock_plus()))
        self.small(area, "Сеть / Wi-Fi", lambda: self.native("network-editor", ["nm-connection-editor"],
                                                           ("nm-connection-editor",)))
        self.small(area, "Проверить обновления приложений", self.app_updates_dialog)
        features = Gtk.Box(homogeneous=True, spacing=6)
        self.small(features, "Диагностика", self.diagnostics_dialog)
        self.small(features, "Киноновинки", self.cinema_dialog)
        area.pack_start(features, False, False, 0)
        lite = Gtk.CheckButton(label="Режим старого железа")
        lite.set_active(self.settings["low_power"])
        lite.set_tooltip_text("Реже проверяет WireGuard, отключает анимации и фоновый режим Chromium. "
                              "Упрощает вывод и отключает сглаживание блоков при программном декодировании видео в MPV.")
        def mode_changed(button):
            self.settings["low_power"] = button.get_active()
            save_settings(self.settings)
            self.apply_low_power()
        lite.connect("toggled", mode_changed)
        area.pack_start(lite, False, False, 0)
        self.small(area, "Сон и дисплей", self.power_settings)
        self.small(area, "Обновление LumiBox", lambda: (d.response(Gtk.ResponseType.CLOSE),
                                                       GLib.idle_add(self.update_dialog)))
        self.small(area, "RustDesk (если установлен)", lambda: self.native("rustdesk", ["rustdesk"], ("rustdesk",)))
        self.small(area, "Рабочий стол Linux", lambda: (d.response(Gtk.ResponseType.CLOSE), self.iconify()))
        d.show_all()
        if focus_url:
            fields[focus_url].grab_focus()
        d.run()
        d.destroy()

    def cinema_dialog(self):
        d, area = self.dialog("Киноновинки")
        present = cinema.has_token()
        info = self.label("Токен TMDB сохранён." if present else "Для загрузки списка понадобится токен TMDB.", "sub")
        area.pack_start(info, False, False, 0)
        token = Gtk.Entry(visibility=False, input_purpose=Gtk.InputPurpose.PASSWORD)
        token.set_placeholder_text("API Read Access Token")
        area.pack_start(token, False, False, 0)
        region = Gtk.Entry(max_length=2, text=self.settings["cinema_region"])
        region.set_placeholder_text("Код страны · пусто для всех стран")
        area.pack_start(region, False, False, 0)
        credit = self.label("О данных · This product uses the TMDB API but is not endorsed or certified by TMDB.", "sub")
        credit.set_line_wrap(True)
        attribution = Gtk.Box(spacing=8)
        attribution.pack_start(self.logo("tmdb", 62), False, False, 0)
        attribution.pack_start(credit, True, True, 0)
        area.pack_end(attribution, False, False, 0)

        def save():
            try:
                country = cinema.region_code(region.get_text())
                value = token.get_text().strip()
                if value:
                    cinema.set_token(value)
                self.settings["cinema_region"] = country
                save_settings(self.settings)
            except (OSError, ValueError) as exc:
                self.message(str(exc))
                return
            self.refresh_cinema(force=True)
            d.response(Gtk.ResponseType.CLOSE)

        self.small(area, "Сохранить и обновить список", save)
        d.show_all()
        d.run()
        d.destroy()

    def diagnostics_dialog(self):
        d, area = self.dialog("Диагностика")
        d.set_default_size(710, 470)
        indicator = self.label("Проверяю состояние…", "sub")
        indicator.set_xalign(0)
        area.pack_start(indicator, False, False, 0)
        table = Gtk.Grid(row_spacing=7, column_spacing=18)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vscrollbar_policy=Gtk.PolicyType.AUTOMATIC)
        scroll.add(table)
        area.pack_start(scroll, True, True, 0)
        actions = Gtk.Box(homogeneous=True, spacing=5)
        area.pack_start(actions, False, False, 0)
        closed = False

        def display(rows):
            if closed:
                return
            for old in table.get_children():
                table.remove(old)
            for index, (caption, result) in enumerate(rows):
                name = self.label(caption, "sub")
                name.set_xalign(0)
                value = self.label(result, "sub")
                value.set_xalign(0)
                value.set_hexpand(True)
                value.set_line_wrap(True)
                table.attach(name, 0, index, 1, 1)
                table.attach(value, 1, index, 1, 1)
            indicator.set_text("Состояние на " + datetime.now().strftime("%H:%M"))
            table.show_all()
            actions.set_sensitive(True)

        def check():
            if closed:
                return
            actions.set_sensitive(False)
            indicator.set_text("Проверяю состояние…")
            args = (self.wg_profiles, self.wg_error, self.settings["proxy"])
            def worker():
                GLib.idle_add(display, diagnostics.snapshot(*args))
            threading.Thread(target=worker, daemon=True).start()

        def restart(key):
            actions.set_sensitive(False)
            indicator.set_text("Перезапускаю службу…")
            self.action(key, "restart", check)

        self.small(actions, "Обновить", check)
        for key, name, _ in diagnostics.COMPONENTS:
            button = self.small(actions, "↻ " + name, lambda service=key: restart(service))
            button.set_tooltip_text("Перезапустить " + name)
        d.show_all()
        check()
        d.run()
        closed = True
        d.destroy()

    def app_updates_dialog(self):
        from app_updates import check

        if self.app_updates_active:
            self.message("Проверка обновлений приложений уже выполняется.")
            return
        self.app_updates_active = True
        d, area = self.dialog("Обновления приложений")
        d.set_default_size(710, 415)
        info = self.label("Проверяю GitHub и индекс APT…", "sub")
        info.set_xalign(0)
        info.set_line_wrap(True)
        area.pack_start(info, False, False, 0)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vscrollbar_policy=Gtk.PolicyType.AUTOMATIC)
        table = Gtk.Grid(row_spacing=10, column_spacing=18)
        scroll.add(table)
        area.pack_start(scroll, True, True, 0)
        closed = False

        def display(rows):
            self.app_updates_active = False
            if closed:
                return
            for index, (name, value) in enumerate(rows):
                title = self.label(name, "sub")
                title.set_xalign(0)
                detail = self.label(value, "sub")
                detail.set_xalign(0)
                detail.set_line_wrap(True)
                detail.set_hexpand(True)
                table.attach(title, 0, index, 1, 1)
                table.attach(detail, 1, index, 1, 1)
            info.set_text("Версии системных пакетов взяты из локального индекса APT.")
            table.show_all()

        def worker():
            GLib.idle_add(display, check())

        d.show_all()
        threading.Thread(target=worker, daemon=True).start()
        d.run()
        closed = True
        d.destroy()

    def update_dialog(self):
        d, area = self.dialog("Обновление LumiBox")
        state = updater.status()
        if state:
            newest, ready = state
            area.pack_start(self.label(
                f"Версия {newest} установлена. Перезапустите LumiBox." if ready else f"Доступна версия {newest}.",
                "sub",
            ), False, False, 0)
            if ready:
                self.small(area, "Перезапустить LumiBox", lambda: d.response(Gtk.ResponseType.APPLY))
        for label, args in (
            ("Сохранить токен GitHub для релизов", ["update-token"]),
            ("Проверить обновления", ["check-update"]),
            ("Установить обновление сейчас", ["update"]),
            ("Включить ежедневное автообновление", ["auto-update", "on"]),
            ("Выключить автообновление", ["auto-update", "off"]),
        ):
            self.small(area, label, lambda a=args, title=label: self.terminal("-".join(a), "LumiBox · " + title, *a))
        d.show_all()
        result = d.run()
        d.destroy()
        if result == Gtk.ResponseType.APPLY:
            self.restart_requested = True
            self.destroy()
    def power(self):
        d, area = self.dialog("Питание")
        def minimize():
            d.response(Gtk.ResponseType.APPLY)

        self.small(area, "Свернуть LumiBox", minimize)
        def confirm(verb, label):
            q = Gtk.MessageDialog(transient_for=d, modal=True, buttons=Gtk.ButtonsType.YES_NO, text=label + "?")
            result = q.run(); q.destroy()
            if result == Gtk.ResponseType.YES: self.run(["systemctl", verb])
        for verb, label in (("suspend", "Перейти в сон"), ("reboot", "Перезагрузить"), ("poweroff", "Выключить")):
            self.small(area, label, lambda v=verb,l=label: confirm(v,l))
        d.show_all()
        result = d.run()
        d.destroy()
        if result == Gtk.ResponseType.APPLY:
            self.iconify()

    def power_settings(self):
        d, area = self.dialog("Сон и дисплей")
        status = self.label("", "sub")
        status.set_line_wrap(True)
        switches = {}
        for key, label in (("sleep", "Запретить автоматический сон"),
                           ("display", "Оставлять дисплей включённым")):
            switch = Gtk.CheckButton(label=label)
            if key == "sleep":
                switch.set_tooltip_text("Если выключить запрет, Xfce будет усыплять приставку через 30 минут простоя.")
            switches[key] = switch
            area.pack_start(switch, False, False, 0)
        try:
            for key, switch in switches.items():
                switch.set_active(power_policy.disabled(key))
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            status.set_text(str(exc))
            for switch in switches.values():
                switch.set_sensitive(False)

        def apply(button, key):
            try:
                power_policy.set_disabled(key, button.get_active())
                status.set_text("Настройки Xfce применены.")
            except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                status.set_text(str(exc))
                button.set_sensitive(False)

        for key, switch in switches.items():
            switch.connect("toggled", apply, key)
        area.pack_start(status, False, False, 0)
        d.show_all()
        d.run()
        d.destroy()

    @staticmethod
    def restore_display_policy():
        try:
            power_policy.restore_display()
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            print(f"LumiBox: {exc}", flush=True)
        return GLib.SOURCE_REMOVE

def main():
    import fcntl

    CONFIG.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (CONFIG / "launcher.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if shutil.which("wmctrl"):
                subprocess.run(["wmctrl", "-F", "-a", "LumiBox"], timeout=2, check=False)
            return
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        launcher = Launcher()
        Gtk.main()
    if launcher.restart_requested:
        command = str(Path.home() / ".local/bin/lumibox")
        os.execv(command, [command])


if __name__ == "__main__":
    main()
