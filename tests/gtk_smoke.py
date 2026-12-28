"""Check the installed GTK entry point under an isolated X display."""
from unittest.mock import patch

from app import GLib, Gtk, Launcher, main
import app
import fcntl
import tempfile
from pathlib import Path
from wireguard import Profile


def close_dialog():
    for window in Gtk.Window.list_toplevels():
        if isinstance(window, Gtk.Dialog) and window.get_visible():
            window.response(Gtk.ResponseType.CLOSE)
    return GLib.SOURCE_REMOVE


profiles = [Profile("00000000-0000-4000-8000-000000000001", "smoke", False, "activated")]
with patch("wireguard.profiles", return_value=profiles), patch("remote.interfaces", return_value={}), \
        patch("mihomo.selectors", return_value={"Test": ("DIRECT", ["DIRECT"])}), \
        patch("app_updates.check", return_value=[("Lampa", "актуальная версия")]):
    launcher = Launcher()
    launcher.show_wireguard(profiles, "")
    assert len(launcher.buttons) == 9
    assert launcher.vpn_button.get_label() == "VPN"
    assert launcher.youtube.get_parent() == launcher.hdrezka.get_parent()
    assert launcher.buttons[0].get_child().get_children()[0].get_pixbuf().get_width() == 54
    assert launcher.hdrezka.get_child().get_children()[0].get_pixbuf().get_width() == 32
    assert ", " in launcher.date.get_text()
    with patch("updater.status", return_value=("1.2.0", False)):
        launcher.refresh()
        assert launcher.update_badge.get_visible()
        assert "1.2.0" in launcher.update_badge.get_tooltip_text()
    with patch("updater.status", return_value=None):
        launcher.refresh()
        assert not launcher.update_badge.get_visible()
    assert "smoke" in launcher.wg_status.get_text()
    for open_dialog in (launcher.wireguard_dialog, launcher.remote_dialog, launcher.update_dialog,
                        launcher.vpn_dialog, launcher.options, launcher.app_updates_dialog):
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
