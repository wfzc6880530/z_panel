"""Unit tests for read-only GOST preflight command construction."""
import unittest
from types import SimpleNamespace

from app.services.dual_jumphost_gost_checks import (
    _b_target_command,
    _host_capability_command,
    _port_plan,
)


class DualJumphostGostChecksTests(unittest.TestCase):
    def test_preflight_host_command_only_runs_read_only_checks(self):
        command = _host_capability_command([
            ("tcp", 24001, "0.0.0.0"),
            ("udp", 24003, "0.0.0.0"),
            ("udp", 24004, "127.0.0.1"),
        ])
        self.assertIn("uname -m", command)
        self.assertIn("python3", command)
        self.assertIn("ports=free", command)
        self.assertNotIn("ufw allow", command)
        self.assertNotIn("systemctl restart", command)
        self.assertNotIn("install -m", command)

    def test_b_target_command_routes_to_a_not_to_b_target(self):
        command = _b_target_command(
            "127.0.0.1", 443, 443, "198.51.100.20", 24001
        )
        self.assertIn("a = '198.51.100.20'", command)
        self.assertIn("target = '127.0.0.1'", command)
        self.assertIn("tcp_target=reachable", command)
        self.assertIn("udp_target_dns=ok", command)
        self.assertNotIn("sendto(", command)

    def test_port_plan_only_contains_enabled_services(self):
        tunnel = SimpleNamespace(
            tcp_enabled=False,
            tcp_listen_port=24001,
            tcp_forward_port=24002,
            udp_enabled=True,
            udp_forward_port=24003,
            udp_probe_port=24004,
        )
        self.assertEqual(_port_plan(tunnel), [
            ("tcp", 24001, "0.0.0.0"),
            ("udp", 24003, "0.0.0.0"),
            ("udp", 24004, "127.0.0.1"),
        ])

    def test_udp_preflight_does_not_send_arbitrary_payload(self):
        command = _b_target_command(
            "example.internal", None, 5353, "198.51.100.20", 24001
        )
        self.assertIn("getaddrinfo", command)
        self.assertNotIn("sendto(", command)


if __name__ == "__main__":
    unittest.main()
