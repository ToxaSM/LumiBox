import os
import sys
import unittest
from unittest.mock import patch
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"lumibox"))
import core
import components

class CoreTests(unittest.TestCase):
    def test_urls(self):
        for x in ["https://example.com","http://127.0.0.1:8765/"]:
            self.assertTrue(core.valid_url(x))
        for x in ["file:///etc/passwd","javascript:alert(1)","https://user:pass@host/","http://","x"]:
            self.assertFalse(core.valid_url(x))
    def test_browser(self):
        direct=core.browser_command("https://example.com",browser="/usr/bin/chromium")
        proxied=core.browser_command("https://example.com",True,True,browser="/usr/bin/chromium")
        self.assertIn("--no-proxy-server",direct)
        self.assertIn("--proxy-server=http://127.0.0.1:17890",proxied)
        self.assertIn("--app=https://example.com",proxied)
        self.assertNotEqual(direct[1],proxied[1])
    def test_services(self):
        self.assertEqual(core.service_command("mihomo","start"),["systemctl","--user","start","lumibox-mihomo.service"])
        with self.assertRaises(ValueError): core.service_command("evil","start")
    def test_select_asset(self):
        assets=[{"name":"mihomo-linux-amd64-v3-v1.19.34.gz"},{"name":"mihomo-linux-amd64-v1-v1.19.34.gz"}]
        self.assertEqual(components.select_asset(assets,"mihomo"),assets[1])
    def test_proxy_config(self):
        out=components.normalize_proxy({"allow-lan":True,"tun":{"enable":True},"listeners":[{}],"external-controller":"0.0.0.0:9090","proxies":[{"name":"example"}]})
        self.assertFalse(out["allow-lan"])
        self.assertFalse(out["tun"]["enable"])
        self.assertEqual(out["external-controller"],"")
        self.assertNotIn("listeners",out)
        self.assertEqual(out["mixed-port"],17890)
        self.assertEqual(out["proxies"],[{"name":"example"}])
if __name__=="__main__": unittest.main()
