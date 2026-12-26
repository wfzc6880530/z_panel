"""Tests for the explicit A-server/B-client reverse TCP tunnel mapping."""
import unittest
from types import SimpleNamespace
from uuid import uuid4

from app.services.dual_jumphost_gost_deployer import (
    _format_host_port,
    generate_a_server_config,
    generate_b_client_config,
)


class DualJumphostGostConfigTests(unittest.TestCase):
    def setUp(self):
        self.tunnel = SimpleNamespace(
            id=uuid4(),
            tcp_enabled=True,
            tcp_transport="tls",
            tcp_listen_port=24001,
            tcp_forward_port=24002,
            udp_enabled=True,
            udp_forward_port=24003,
            udp_probe_port=24004,
            udp_target_port=443,
            target_host="127.0.0.1",
            target_port=443,
        )

    def test_a_is_server_and_listens_on_tunnel_port(self):
        config = generate_a_server_config(
            self.tunnel, "0123456789abcdef", "/etc/zpanel-gost/a.crt",
            "/etc/zpanel-gost/a.key",
        )
        service = config["services"][0]
        self.assertEqual(service["addr"], ":24001")
        self.assertEqual(service["handler"]["type"], "tunnel")
        self.assertTrue(service["handler"]["metadata"]["tunnel.direct"])
        self.assertEqual(service["listener"]["type"], "tls")

    def test_b_is_client_and_opens_reverse_forward_port_on_a(self):
        config = generate_b_client_config(
            self.tunnel, "203.0.113.10", "/etc/zpanel-gost/a.ca.crt",
            "0123456789abcdef",
        )
        service = config["services"][0]
        self.assertEqual(service["addr"], ":24002")
        self.assertEqual(service["handler"]["type"], "rtcp")
        self.assertEqual(service["listener"]["type"], "rtcp")
        self.assertEqual(
            service["forwarder"]["nodes"][0]["addr"], "127.0.0.1:443"
        )
        node = config["chains"][0]["hops"][0]["nodes"][0]
        self.assertEqual(node["addr"], "203.0.113.10:24001")
        self.assertEqual(node["connector"]["type"], "tunnel")
        self.assertEqual(node["dialer"]["type"], "tls")
        self.assertTrue(node["dialer"]["tls"]["secure"])

    def test_udp_rudp_is_multiplexed_over_one_chain(self):
        config = generate_b_client_config(
            self.tunnel, "203.0.113.10", "/etc/zpanel-gost/a.ca.crt",
            "0123456789abcdef",
        )
        udp = next(s for s in config["services"] if s["handler"]["type"] == "rudp")
        self.assertEqual(udp["addr"], ":24003")
        self.assertEqual(udp["listener"]["metadata"]["ttl"], "60s")
        self.assertEqual(udp["forwarder"]["nodes"][0]["addr"], "127.0.0.1:443")
        self.assertEqual(len(config["chains"]), 1)
        self.assertEqual(config["chains"][0]["name"], udp["listener"]["chain"])

    def test_udp_only_still_uses_shared_tls_carrier(self):
        self.tunnel.tcp_enabled = False
        config = generate_b_client_config(
            self.tunnel, "203.0.113.10", "/etc/zpanel-gost/a.ca.crt",
            "0123456789abcdef",
        )
        self.assertEqual(len(config["services"]), 2)
        self.assertTrue(all(s["handler"]["type"] == "rudp" for s in config["services"]))

    def test_wss_transport_is_used_on_both_ends(self):
        self.tunnel.tcp_transport = "wss"
        a = generate_a_server_config(
            self.tunnel, "0123456789abcdef", "/a.crt", "/a.key"
        )
        b = generate_b_client_config(
            self.tunnel, "a.example.com", "/a.ca", "0123456789abcdef"
        )
        self.assertEqual(a["services"][0]["listener"]["type"], "wss")
        self.assertEqual(b["chains"][0]["hops"][0]["nodes"][0]["dialer"]["type"], "wss")

    def test_ipv6_target_is_bracketed(self):
        self.assertEqual(_format_host_port("2001:db8::1", 443), "[2001:db8::1]:443")


if __name__ == "__main__":
    unittest.main()
