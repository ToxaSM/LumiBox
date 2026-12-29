"""Check the installed GTK entry point under an isolated X display."""
from unittest.mock import patch

from app import GLib, Gtk, Launcher, main
import app
import fcntl
import tempfile
from pathlib import Path
from wireguard import Profile
from cinema import Movie


def close_dialog():
    for window in Gtk.Window.list_toplevels():
        if isinstance(window, Gtk.Dialog) and window.get_visible():
            window.response(Gtk.ResponseType.CLOSE)
    return GLib.SOURCE_REMOVE


profiles = [Profile("00000000-0000-4000-8000-000000000001", "smoke", False, "activated")]
with patch("wireguard.profiles", return_value=profiles), patch("remote.interfaces", return_value={}), \
        patch("mihomo.selectors", return_value={"Test": ("DIRECT", ["DIRECT"])}), \
        patch("app_updates.check", return_value=[("Lampa", "актуальная версия")]), \
        patch("diagnostics.snapshot", return_value=[("Lampa", "работает")]):
    launcher = Launcher()
    launcher.show_wireguard(profiles, "")
    assert len(launcher.buttons) == 6
    assert [button.get_tooltip_text() for button in launcher.header_actions] == ["Сеть и пульт", "Настройки", "Питание"]
    assert launcher.vpn_button.get_label().startswith("VPN · ")
    with patch.dict(launcher.settings, {"proxy": True}):
        launcher.vpn_route = "DIRECT"
        launcher.refresh_vpn(True, poll=False)
        assert launcher.vpn_button.get_label() == "VPN · выкл."
        launcher.vpn_route = "sample"
        launcher.refresh_vpn(True, poll=False)
        assert launcher.vpn_button.get_label() == "VPN · вкл."
        assert launcher.vpn_icon.get_style_context().has_class("state-up")
        launcher.refresh_vpn(False, poll=False)
        assert "недоступен" in launcher.vpn_button.get_label()
    assert launcher.youtube.get_parent() == launcher.hdrezka.get_parent()
    assert launcher.buttons[0].get_child().get_children()[0].get_pixbuf().get_width() == 34
    assert launcher.hdrezka.get_child().get_children()[0].get_pixbuf().get_width() == 32
    assert ", " in launcher.date.get_text()
    with patch("updater.status", return_value=("1.2.0", False)):
        launcher.refresh()
        assert launcher.update_badge.get_visible()
        assert "1.2.0" in launcher.update_badge.get_tooltip_text()
    with patch("updater.status", return_value=None):
        launcher.refresh()
        assert not launcher.update_badge.get_visible()
    assert launcher.wg_status.get_text() == "WireGuard"
    assert "smoke" in launcher.wg_status.get_parent().get_tooltip_text()
    assert launcher.clock.get_parent() == launcher.clock.get_parent().get_parent().get_center_widget()
    assert launcher.hdrezka.get_child().get_children()[0].get_pixbuf().get_has_alpha()
    launcher.shelf.set_catalog({"cinema": [Movie(i+1, f"Фильм {i+1}", "") for i in range(8)]}, "")
    assert len(launcher.shelf.cards) == 6
    assert launcher.shelf.navigate(launcher.shelf.cards[-1], "Right", launcher.buttons)
    assert launcher.shelf.page == 1
    assert len(launcher.shelf.cards) == 2
    for open_dialog in (launcher.wireguard_dialog, launcher.remote_dialog, launcher.update_dialog,
                        launcher.vpn_dialog, launcher.options, launcher.app_updates_dialog,
                        launcher.cinema_dialog, launcher.diagnostics_dialog, launcher.power_settings, launcher.power):
        GLib.timeout_add(100, close_dialog)
        open_dialog()
    GLib.idle_add(launcher.destroy)
    Gtk.main()

with tempfile.TemporaryDirectory() as directory:
    config = Path(directory)
    with (config / "launcher.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with patch.object(app, "CONFIG", config), patch("app.Launcher") as duplicate, \
                patch("app.shutil.which", return_value="/usr/bin/wmctrl"), patch("app.subprocess.run") as run:
            main()
            duplicate.assert_not_called()
            run.assert_called_once_with(["wmctrl", "-F", "-a", "LumiBox"], timeout=2, check=False)
