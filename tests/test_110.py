import hashlib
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
from unittest.mock import patch
from urllib.request import Request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lumibox"))
import core
import components
import remote
import updater
import wireguard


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
        self.assertTrue(updater.REQUIRED <= updater.unpack(first, core.VERSION).keys())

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
        with patch.object(updater, "read_token", return_value=""), \
                patch.object(updater, "load_settings", return_value=core.DEFAULTS), \
                patch.object(updater, "fetch", side_effect=[json.dumps(manifest), b"X" * len(data)]), \
                patch.object(updater, "install_payload") as install:
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                updater.update(apply=True)
            install.assert_not_called()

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
