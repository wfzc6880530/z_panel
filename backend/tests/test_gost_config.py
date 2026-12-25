"""Unit tests for GOST v3 config generation."""
import unittest
from types import SimpleNamespace
from uuid import UUID

from app.services.gost_config import (
    generate_jumphost_gost_config,
    generate_server_gost_config,
    gost_config_to_json,
    gost_remote_paths,
)


class GostConfigTests(unittest.TestCase):
    def setUp(self):
        self.tunnel = SimpleNamespace(
            id=UUID("12345678-1234-5678-1234-567812345678"),
            enabled=True,
            connection_mode="reverse",
            tcp_transport="tls",
            udp_transport="quic",
            vless_reality_enabled=True,
            hysteria2_enabled=True,
            tcp_tunnel_port=24443,
            udp_tunnel_port=24443,
            udp_probe_port=25443,
            tcp_relay_port=15443,
            udp_relay_port=15443,
        )
        self.server = SimpleNamespace(reality_port=8443, hysteria2_port=443)
        self.jumphost = SimpleNamespace(ip="203.0.113.10")

    def test_generates_both_jumphost_listeners(self):
        config = generate_jumphost_gost_config(self.tunnel, "x" * 32, "/tmp/gost.crt", "/tmp/gost.key")
        self.assertEqual([s["listener"]["type"] for s in config["services"]], ["tls", "quic"])
        self.assertTrue(all(s["handler"]["metadata"]["tunnel.direct"] for s in config["services"]))

    def test_generates_tcp_and_udp_forwarders(self):
        config = generate_server_gost_config(
            self.tunnel, self.server, self.jumphost, "x" * 32, "/tmp/gost.ca"
        )
        self.assertEqual([s["handler"]["type"] for s in config["services"]], ["rtcp", "rudp", "rudp"])
        self.assertEqual(config["services"][0]["forwarder"]["nodes"][0]["addr"], "127.0.0.1:8443")
        self.assertEqual(config["services"][1]["forwarder"]["nodes"][0]["addr"], "127.0.0.1:443")
        self.assertEqual(config["services"][2]["name"], "zpanel-gost-udp-probe")
        self.assertEqual(config["services"][2]["addr"], "127.0.0.1:25443")
        self.assertEqual(config["services"][2]["forwarder"]["nodes"][0]["addr"], "127.0.0.1:25443")
        self.assertEqual(
            config["services"][2]["listener"]["chain"],
            config["services"][1]["listener"]["chain"],
        )
        self.assertEqual(config["chains"][0]["hops"][0]["nodes"][0]["addr"], "203.0.113.10:24443")

    def test_protocols_can_be_disabled_independently(self):
        self.tunnel.hysteria2_enabled = False
        config = generate_jumphost_gost_config(self.tunnel, "x" * 32, "/tmp/gost.crt", "/tmp/gost.key")
        self.assertEqual(len(config["services"]), 1)
        self.assertEqual(config["services"][0]["listener"]["type"], "tls")
        landing_config = generate_server_gost_config(
            self.tunnel, self.server, self.jumphost, "x" * 32, "/tmp/gost.ca"
        )
        self.assertEqual(len(landing_config["services"]), 1)
        self.assertFalse(any("udp-probe" in item["name"] for item in landing_config["services"]))

    def test_forward_mode_is_not_silently_accepted(self):
        self.tunnel.connection_mode = "forward"
        with self.assertRaisesRegex(ValueError, "Only reverse mode"):
            generate_jumphost_gost_config(self.tunnel, "x" * 32, "/tmp/gost.crt", "/tmp/gost.key")

    def test_secret_is_required(self):
        with self.assertRaisesRegex(ValueError, "auth_secret"):
            generate_jumphost_gost_config(self.tunnel, "short", "/tmp/gost.crt", "/tmp/gost.key")

    def test_config_json_is_valid(self):
        config = generate_jumphost_gost_config(self.tunnel, "x" * 32, "/tmp/gost.crt", "/tmp/gost.key")
        self.assertTrue(gost_config_to_json(config).endswith("\n"))

    def test_remote_paths_are_zpanel_scoped(self):
        paths = gost_remote_paths(self.tunnel.id)
        self.assertIn("/etc/zpanel-gost/", paths["config"])
        self.assertTrue(paths["unit_name"].startswith("zpanel-gost-"))
        self.assertTrue(paths["udp_echo_unit_name"].startswith("zpanel-gost-udp-echo-"))


if __name__ == "__main__":
    unittest.main()
