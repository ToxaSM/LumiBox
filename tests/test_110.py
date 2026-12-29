import hashlib
from datetime import date
from functools import partial
from http.server import ThreadingHTTPServer
import http.client
import importlib.util
import ipaddress
import io
import json
import shutil
import subprocess
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from contextlib import closing
from unittest.mock import Mock, call, patch
from urllib.request import Request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lumibox"))
import core
import app_updates
import cursor
import components
import cinema
import desktop
import lampa
import logos
import mihomo
import remote
import updater
import wireguard


class DesktopFeaturesTests(unittest.TestCase):
    def test_mihomo_delay_preserves_selection_and_sorts_failed_nodes_last(self):
        names = ["slow", "missing", "fast", "pending"]
        timings = {"slow": 102, "missing": None, "fast": 27}
        self.assertEqual(mihomo.order_by_delay(names, timings), ["fast", "slow", "pending", "missing"])
        with patch.object(mihomo, "request", return_value={"delay": 27}) as request:
            self.assertEqual(mihomo.delay("A / B"), 27)
            method, endpoint = request.call_args.args
            self.assertEqual(method, "GET")
            self.assertIn("/proxies/A%20%2F%20B/delay?", endpoint)
            self.assertIn("expected=204", endpoint)
        with patch.object(mihomo, "request", side_effect=RuntimeError):
            self.assertIsNone(mihomo.delay("offline"))

    def test_mihomo_browser_route_uses_match_and_follows_nested_group(self):
        replies = [{"mode": "rule"}, {"rules": [{"type": "Match", "proxy": "VPN"}]},
                   {"now": "Group"}, {"now": "DIRECT"}]
        with patch.object(mihomo, "request", side_effect=replies):
            self.assertEqual(mihomo.browser_route(), "DIRECT")
        with patch.object(mihomo, "request", return_value={"mode": "direct"}):
            self.assertEqual(mihomo.browser_route(), "DIRECT")
        replies = [{"mode": "global"}, {"now": "Provider node"}, mihomo.APIError(404)]
        with patch.object(mihomo, "request", side_effect=replies):
            self.assertEqual(mihomo.browser_route(), "Provider node")

    def test_mihomo_checks_subscription_nodes_via_their_provider(self):
        from threading import Event

        provider_list = {"providers": {
            "Source / A": {"vehicleType": "HTTP", "proxies": [{"name": "Node A"}]},
            "default": {"vehicleType": "Compatible", "proxies": [{"name": "DIRECT"}]},
        }}
        def request(method, path, **kwargs):
            if path == "/providers/proxies":
                return provider_list
            if path.startswith("/providers/proxies/Source%20%2F%20A/Node%20A/healthcheck?"):
                return {"delay": 34}
            if path.startswith("/proxies/DIRECT/delay?"):
                return {"delay": 72}
            raise AssertionError(path)

        with patch.object(mihomo, "request", side_effect=request):
            self.assertEqual(mihomo.measure(["DIRECT", "Node A"], Event(), Mock()),
                             {"DIRECT": 72, "Node A": 34})

    def test_cinema_filters_and_uses_cached_results_if_offline(self):
        providers = []
        from urllib.parse import parse_qs, urlsplit
        query = parse_qs(urlsplit(cinema.release_query("digital", "GB", date(2026, 12, 28))).query)
        self.assertEqual(query["with_release_type"], ["4"])
        self.assertEqual(query["region"], ["GB"])
        self.assertEqual(query["release_date.gte"], ["2026-11-30"])
        fixture = {"results": [
            {"id": 45, "title": "Премьера", "poster_path": "/Poster123.jpg"},
            {"id": 78, "title": "Второй фильм", "poster_path": "../not-a-poster.jpg"},
        ]}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            def read(url, limit, token=""):
                providers.append((url, bool(token)))
                return json.dumps(fixture).encode()
            with patch.object(cinema, "CACHE", root / "cache"), \
                    patch.object(cinema, "TOKEN_FILE", root / "token"), \
                    patch.object(cinema, "read_url", side_effect=read), \
                    patch.object(cinema, "read_poster", return_value=b"\xff\xd8example") as poster:
                cinema.set_token("fake-catalog-token-for-test")
                catalog, message = cinema.refresh("GB")
                self.assertEqual(message, "")
                self.assertEqual(catalog["cinema"][1].poster, "")
                self.assertTrue(cinema.poster_file(catalog["digital"][0]).exists())
                poster.assert_called_once_with("/Poster123.jpg")
                self.assertTrue(all(auth for _, auth in providers))
                cinema.poster_file(catalog["digital"][0]).unlink()
                cinema.refresh("GB")
                self.assertEqual(poster.call_count, 2)
                with patch.object(cinema, "read_url", side_effect=OSError("offline")):
                    same, message = cinema.refresh("GB", force=True)
                    self.assertEqual(same, catalog)
                    self.assertIn("сохранённый", message)

    def test_poster_uses_https_tunnel_to_mihomo(self):
        response = Mock(status=200)
        response.read.return_value = b"\xff\xd8example"
        with patch.object(cinema, "HTTPSConnection") as factory:
            connection = factory.return_value
            connection.getresponse.return_value = response
            self.assertEqual(cinema.read_poster("/Poster123.jpg"), b"\xff\xd8example")
            factory.assert_called_once_with("127.0.0.1", 17890, timeout=7)
            connection.set_tunnel.assert_called_once_with("image.tmdb.org", 443)
            connection.close.assert_called_once()

    def test_native_player_only_accepts_local_torrserver_streams(self):
        url = "http://127.0.0.1:8090/stream/video.mkv?link=abcd&index=1&play"
        self.assertTrue(lampa.torrserver_stream(url))
        for invalid in (
            url.replace("127.0.0.1", "127.0.0.1.example.org"),
            url.replace("8090", "9999"), url.replace("/stream/", "/settings/"),
            url.replace("&play", "&preload"), "file:///tmp/video.mkv",
        ):
            self.assertFalse(lampa.torrserver_stream(invalid))

    def test_native_player_uses_lighter_video_output_in_low_power_mode(self):
        stream = "http://127.0.0.1:8090/stream?link=abcd&index=1&play"
        fast = lampa.player_command(stream, True)
        regular = lampa.player_command(stream, False)
        self.assertIn("--gpu-api=opengl", fast)
        self.assertIn("--scale=bilinear", fast)
        self.assertIn("--hwdec-codecs=h264,mpeg2video,vc1", fast)
        self.assertIn("--vd-lavc-skiploopfilter=all", fast)
        self.assertNotIn("--profile=fast", regular)
        self.assertEqual(fast[-2:], ["--", stream])

    def test_movie_handoff_only_serves_the_in_app_request_once(self):
        from threading import Thread

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(lampa, "MOVIE_REQUEST", Path(directory) / "movie"):
                lampa.queue_movie(814)
                server = ThreadingHTTPServer(("127.0.0.1", 0), partial(lampa.Handler, directory=directory))
                worker = Thread(target=server.serve_forever, daemon=True)
                worker.start()
                try:
                    def get(headers):
                        with closing(http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)) as client:
                            client.request("GET", lampa.MOVIE_PATH, headers=headers)
                            result = client.getresponse()
                            return result.status, result.read()
                    self.assertEqual(get({})[0], 403)
                    headers = {"Sec-Fetch-Site": "same-origin", "X-LumiBox-Lampa": "1"}
                    self.assertEqual(get(headers), (200, b"814"))
                    self.assertEqual(get(headers), (204, b""))
                finally:
                    server.shutdown()
                    server.server_close()

    def test_windowed_web_apps_keep_decorations_and_lampa_stays_fullscreen(self):
        youtube = core.browser_command("https://www.youtube.com/", app=True, browser="chromium",
                                       window_size=(900, 600))
        browser = core.browser_command("https://example.test/", browser="chromium", window_size=(900, 600))
        fullscreen = core.browser_command("http://127.0.0.1:8765/", app=True, browser="chromium")
        for args in (browser, youtube):
            self.assertIn("--window-size=900,600", args)
            self.assertNotIn("--start-fullscreen", args)
            self.assertNotIn("--start-maximized", args)
        self.assertIn("--new-window", browser)
        self.assertIn("--start-fullscreen", fullscreen)
        lite = core.browser_command("https://example.test/", browser="chromium", low_power=True)
        self.assertIn("--disable-background-mode", lite)
        self.assertNotIn("--disable-gpu", lite)

    def test_component_version_comparison_and_apt_candidates(self):
        self.assertIn("есть обновление", app_updates.describe_version("MatriX.153", "MatriX.153.1"))
        self.assertIn("не требуется", app_updates.describe_version("v1.19.36", "v1.18.9"))
        policy = "kodi:\n  Installed: 21.3-2\n  Candidate: 21.3-3\nvlc:\n  Installed: (none)\n"
        with patch.object(app_updates, "command", return_value=policy), \
                patch.object(app_updates.subprocess, "run") as run:
            run.return_value.returncode = 0
            self.assertEqual(app_updates.apt_status(), [("Kodi", "21.3-2 · есть обновление до 21.3-3")])
            run.assert_called_once_with(["dpkg", "--compare-versions", "21.3-3", "gt", "21.3-2"], timeout=5)

    def test_idle_cursor_hides_once_and_reappears_on_movement(self):
        pointer = Mock()
        pointer.position.side_effect = [(10, 10, 0), (10, 10, 0), (10, 10, 0), (11, 10, 0)]
        with patch.object(cursor.time, "monotonic", side_effect=[0, 0, 5, 6, 7]):
            tracker = cursor.AutoHide(pointer)
            for _ in range(4):
                self.assertTrue(tracker.poll())
            tracker.close()
        self.assertEqual(pointer.visible.call_args_list, [call(False), call(True)])
        pointer.close.assert_called_once()

    def test_mihomo_adds_select_group_with_sources_and_preserves_other_rules(self):
        current = {"mode": "rule", "rules": ["MATCH,DIRECT"]}
        self.assertTrue(mihomo.ensure_selector(current))
        self.assertEqual(current["proxy-groups"], [{"name": "VPN", "type": "select", "proxies": ["DIRECT"]}])
        self.assertEqual(current["rules"], ["MATCH,VPN"])
        self.assertFalse(mihomo.ensure_selector(current))
        imported = {"proxies": [{"name": "Sample"}], "proxy-providers": {"Local": {}},
                    "rules": ["DOMAIN,example.test,DIRECT", "MATCH,Sample"]}
        self.assertTrue(mihomo.ensure_selector(imported))
        self.assertEqual(imported["proxy-groups"][0]["proxies"], ["DIRECT", "Sample"])
        self.assertEqual(imported["proxy-groups"][0]["use"], ["Local"])
        self.assertEqual(imported["rules"], ["DOMAIN,example.test,DIRECT", "MATCH,Sample"])

    def test_only_one_kodi_launch_while_starting_or_window_open(self):
        manager = desktop.Applications()
        args = ["kodi", "-fs"]

        def match(window):
            return desktop.app_window(window, ("kodi", "kodi.bin"))

        with patch.object(desktop, "running", return_value=False), \
                patch.object(desktop, "windows", return_value=[]), \
                patch.object(desktop.subprocess, "Popen") as start:
            start.return_value.poll.return_value = None
            manager.launch("kodi", args, match, ("kodi",))
            manager.launch("kodi", args, match, ("kodi",))
            start.assert_called_once_with(args, start_new_session=True)
        with patch.object(desktop, "windows", return_value=[desktop.Window("0x0123", 42, "kodi", "kodi")]), \
                patch.object(desktop.subprocess, "run") as run, patch.object(desktop.subprocess, "Popen") as start:
            run.return_value.returncode = 0
            manager.launch("kodi", args, match, ("kodi",))
            run.assert_called_once_with(["wmctrl", "-ia", "0x0123"], timeout=2, check=False)
            start.assert_not_called()
        with patch.object(desktop, "windows", return_value=[]), patch.object(desktop, "running", return_value=True), \
                patch.object(desktop.subprocess, "Popen") as start:
            desktop.Applications().launch("kodi", args, match, ("kodi",))
            start.assert_not_called()

    def test_selects_configured_mihomo_groups_and_escapes_names(self):
        response = {"proxies": {
            "VPN/TV": {"type": "Selector", "now": "Сервер", "all": ["Сервер", "DIRECT"]},
            "GLOBAL": {"type": "Selector", "all": ["DIRECT"]},
            "Auto": {"type": "URLTest", "all": ["Сервер"]},
        }}
        with patch.object(mihomo, "request", side_effect=[{"mode": "rule"}, response]):
            self.assertEqual(mihomo.selectors(), {"VPN/TV": ("Сервер", ["Сервер", "DIRECT"])})
        with patch.object(mihomo, "request") as request:
            mihomo.select("VPN/TV", "Сервер")
            self.assertEqual(request.call_args.args[1], "/proxies/VPN%2FTV")
            self.assertEqual(json.loads(request.call_args.args[2]), {"name": "Сервер"})

    def test_lampa_click_and_exit_are_scoped_to_its_desktop_window(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "app.min.js"
            script.write_bytes(b"function canClick(e) { return false; }\nfunction close() {\n"
                               b"if (Platform.is('webos') && typeof window.close == 'function') window.close();\n}"
                               b"\nfunction confirmed(a) { if (a.out) { out(); App.close(); } }")
            patched = lampa.adapted_script(script, script.stat().st_mtime_ns)
        self.assertIn(b"lumiboxLampaWindow() && e && e.isTrusted", patched)
        self.assertIn(b"if (a.out) {\n              if (lumiboxLampaExit()) return;", patched)
        self.assertIn(b"sessionStorage.getItem('lumibox-tv')", patched)
        self.assertIn(b"fetch('/__lumibox/close'", patched)
        self.assertEqual(lampa.desktop_url("http://127.0.0.1:8765/"),
                         "http://127.0.0.1:8765/lumibox-tv/")
        self.assertEqual(desktop.browser_instance("http://127.0.0.1:8765/lumibox-tv/"),
                         "127.0.0.1__lumibox-tv")
        self.assertEqual(desktop.browser_instance("https://www.youtube.com/"), "www.youtube.com")
        self.assertEqual(lampa.desktop_url("https://example.test/"), "https://example.test/")
        with patch.object(lampa, "windows", return_value=iter(["0x01000001"])), \
                patch.object(lampa.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout="42")) as run:
            self.assertTrue(lampa.close_active())
            self.assertEqual(run.call_args.args[0], ["wmctrl", "-ic", "0x01000001"])
        with patch.object(lampa, "windows", return_value=iter(["0x01000001", "0x01000002"])), \
                patch.object(lampa.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout="42")) as run:
            self.assertFalse(lampa.close_active())
            self.assertEqual(run.call_count, 1)


class ComponentUnitTests(unittest.TestCase):
    def test_working_directory_is_literal_and_systemd_accepts_it(self):
        verifier = shutil.which("systemd-analyze")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            work = root / "Media data 50%" / "torrserver"
            units = root / "units"
            executable = shutil.which("true") or "/usr/bin/true"
            with patch.object(components, "UNITS", units), patch.object(components, "run") as run:
                components.unit("torrserver", [executable, "--path", work], work)
            unit = units / "lumibox-torrserver.service"
            contents = unit.read_text(encoding="utf-8").splitlines()
            escaped = work.as_posix().replace("%", "%%")
            self.assertIn(f"WorkingDirectory={escaped}", contents)
            run.assert_called_once_with(["systemctl", "--user", "daemon-reload"])
            if verifier:
                result = subprocess.run([verifier, "verify", str(unit)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)


class WireGuardTests(unittest.TestCase):
    def test_listing_uses_uuid_and_preserves_escaped_name(self):
        with patch.object(wireguard, "nmcli", side_effect=[
            "abc:activated\n",
            r"abc:wireguard:yes:office\:wg\\one" + "\neth:802-3-ethernet:yes:Wired\n",
        ]):
            self.assertEqual(wireguard.profiles(), [wireguard.Profile("abc", r"office:wg\one", True, "activated")])

    def test_import_disables_native_autoconnect(self):
        uuid = "00000000-0000-4000-8000-000000000001"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "wg0.conf"
            path.write_text("[Interface]\n")
            with patch.object(wireguard, "nmcli", return_value=f"Imported ({uuid})") as nmcli, \
                    patch.object(wireguard, "profiles", return_value=[
                        wireguard.Profile(uuid, "wg0", True, "activating")
                    ]):
                self.assertEqual(wireguard.import_profile(path), uuid)
                self.assertTrue(nmcli.call_args_list[0].kwargs["sensitive"])
                self.assertEqual(nmcli.call_args_list[1].args,
                                 ("connection", "modify", "uuid", uuid, "connection.autoconnect", "no"))
                self.assertEqual(nmcli.call_args_list[2].args, ("connection", "down", "uuid", uuid))

    def test_switch_restores_previous_profile_on_failure(self):
        with patch.object(wireguard, "profiles", side_effect=[
            [wireguard.Profile("old", "old", True, "activated"), wireguard.Profile("new", "new", False, "")],
            [wireguard.Profile("old", "old", True, "")],
        ]), patch.object(wireguard, "nmcli", side_effect=["", "", RuntimeError("offline"), "", ""]) as nmcli:
            with self.assertRaisesRegex(RuntimeError, "offline"):
                wireguard.change("new", "old", "connect")
            self.assertEqual(nmcli.call_args_list[-1].args, ("connection", "up", "uuid", "old"))


class RemoteTests(unittest.TestCase):
    def test_phone_flow_and_command_boundary(self):
        pressed = []
        server = remote.RemoteServer("127.0.0.1", ipaddress.IPv4Network("127.0.0.0/8"), 0, pressed.append)
        server.start()
        self.addCleanup(server.stop)

        def request(method, path, headers=None):
            with closing(http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)) as client:
                client.request(method, path, headers=headers or {})
                response = client.getresponse()
                return response.status, response.read()

        self.assertIn(b"data-key=\"home\"", request("GET", "/")[1])
        self.assertEqual(request("GET", "/", {"Host": "unexpected.example"})[0], 403)
        auth = {"Origin": server.url, "X-LumiBox-Code": server.code}
        self.assertEqual(request("POST", "/pair", {"Origin": server.url})[0], 401)
        self.assertEqual(request("POST", "/pair", {**auth, "Origin": "http://unexpected.example"})[0], 403)
        self.assertEqual(request("POST", "/pair", auth)[0], 204)
        self.assertEqual(request("POST", "/key/volume-up", auth)[0], 204)
        self.assertEqual(request("POST", "/key/reboot", auth)[0], 404)
        self.assertEqual(pressed, ["volume-up"])


class UpdaterTests(unittest.TestCase):
    def test_package_is_reproducible_and_matches_updater(self):
        spec = importlib.util.spec_from_file_location("lumibox_package", ROOT / "scripts/package.py")
        package = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(package)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            first = package.build(output).read_bytes()
            second = package.build(output).read_bytes()
        self.assertEqual(first, second)
        payload = updater.unpack(first, core.VERSION)
        self.assertTrue(updater.REQUIRED <= payload.keys())
        namespace = {}
        exec(payload["logo_assets.py"], namespace)
        self.assertEqual(namespace["IMAGES"], {name: logos.image_data(name) for name in logos.FILES})

    def test_archive_rejects_symlink_and_parent_path(self):
        for name, kind in (("app.py", tarfile.SYMTYPE), ("../core.py", tarfile.REGTYPE)):
            raw = io.BytesIO()
            with tarfile.open(fileobj=raw, mode="w:gz") as archive:
                member = tarfile.TarInfo(f"LumiBox-1.2.0/lumibox/{name}")
                member.type = kind
                archive.addfile(member)
            with self.assertRaises(ValueError):
                updater.unpack(raw.getvalue(), "1.2.0")

    def test_redirect_never_forwards_private_token(self):
        handler = updater.ReleaseRedirect()
        request = Request("https://api.github.com/repos/ToxaSM/LumiBox/releases/assets/5",
                          headers={"Accept": "application/octet-stream"})
        request.add_unredirected_header("Authorization", "Bearer placeholder")
        redirected = handler.redirect_request(
            request, None, 302, "", {}, "https://release-assets.githubusercontent.com/asset")
        self.assertNotIn("Authorization", redirected.headers)
        self.assertNotIn("Authorization", redirected.unredirected_hdrs)
        with self.assertRaises(RuntimeError):
            handler.redirect_request(request, None, 302, "", {}, "https://example.net/asset")

    def test_update_checks_digest_before_install(self):
        data = b"example payload"
        manifest = {"tag_name": "v1.2.0", "assets": [{
            "id": 5, "name": updater.archive_name("1.2.0"), "size": len(data),
            "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
        }]}
        with patch.object(updater, "read_token", return_value="test-token"), \
                patch.object(updater, "load_settings", return_value=core.DEFAULTS), \
                patch.object(updater, "fetch", side_effect=[json.dumps(manifest), b"X" * len(data)]), \
                patch.object(updater, "save_status"), \
                patch.object(updater, "install_payload") as install:
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                updater.update(apply=True)
            install.assert_not_called()

    def test_badge_tracks_release_and_installed_update(self):
        manifest = {"tag_name": "v1.2.0", "assets": [{
            "id": 5, "name": updater.archive_name("1.2.0"), "size": 20,
            "digest": "sha256:" + "a" * 64,
        }]}
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(updater, "CONFIG", Path(directory)), \
                patch.object(updater, "load_settings", return_value=core.DEFAULTS), \
                patch.object(updater, "installed_version", return_value=core.VERSION) as installed, \
                patch.object(updater, "read_token", return_value="test-token") as token, \
                patch.object(updater, "fetch", return_value=json.dumps(manifest)) as fetch:
            updater.update()
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(updater.status(), ("1.2.0", False))
            installed.return_value = "1.2.0"
            self.assertEqual(updater.status(), ("1.2.0", True))
            with patch.object(updater, "VERSION", "1.2.0"):
                self.assertIsNone(updater.status())
            token.return_value = ""
            updater.update(apply=True, automatic=True)
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(fetch.call_args.args[1], "")

    def test_public_update_downloads_without_token(self):
        data = b"example payload"
        manifest = {"tag_name": "v1.2.0", "assets": [{
            "id": 5, "name": updater.archive_name("1.2.0"), "size": len(data),
            "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
        }]}
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(updater, "CONFIG", Path(directory)),
            patch.object(updater, "load_settings", return_value=core.DEFAULTS),
            patch.object(updater, "installed_version", return_value=core.VERSION),
            patch.object(updater, "read_token", return_value=""),
            patch.object(updater, "fetch", side_effect=[json.dumps(manifest), data]) as fetch,
            patch.object(updater, "unpack", return_value={}),
            patch.object(updater, "install_payload") as install,
        ):
            updater.update(apply=True, automatic=True)
            self.assertEqual(fetch.call_args.args[:2], (
                f"/ToxaSM/LumiBox/releases/download/v1.2.0/{updater.archive_name('1.2.0')}", ""))
            install.assert_called_once_with({}, "1.2.0", only_newer=True)

    @unittest.skipUnless(sys.platform.startswith("linux"), "uses Linux symlinks and flock")
    def test_activation_is_atomic_and_ignores_downgrade(self):
        payload = {name: b"" for name in updater.REQUIRED}
        payload["core.py"] = b'VERSION = "1.2.0"\n'
        with tempfile.TemporaryDirectory() as directory, patch.object(updater, "DATA", Path(directory)):
            data = Path(directory)
            self.assertTrue(updater.install_payload(payload, "1.2.0"))
            before = (data / "app/current").resolve()
            payload["core.py"] = b'VERSION = "1.1.0"\n'
            self.assertFalse(updater.install_payload(payload, "1.1.0", only_newer=True))
            self.assertEqual((data / "app/current").resolve(), before)
