"""Safety tests for GOST remote lifecycle commands."""
import unittest
from types import SimpleNamespace

from app.services.gost_config import gost_remote_paths
from app.services.gost_deployer import (
    _health_shell_script, _lifecycle_command, _parse_health_output,
    _udp_echo_script, _udp_echo_unit_content, _udp_probe_command,
)


class GostHealthInspectionTests(unittest.TestCase):
    def setUp(self):
        self.tunnel = SimpleNamespace(
            vless_reality_enabled=True,
            hysteria2_enabled=True,
            tcp_tunnel_port=24001,
            tcp_relay_port=24002,
            udp_tunnel_port=24003,
            udp_relay_port=24004,
            udp_probe_port=24005,
        )

    def test_jumphost_script_checks_tcp_and_udp_listeners(self):
        command = _health_shell_script(
            "zpanel-gost-123.service", self.tunnel, "203.0.113.10", "jumphost"
        )
        self.assertIn("systemctl is-active", command)
        self.assertIn("tcp_tunnel_listener", command)
        self.assertIn("tcp_relay_listener", command)
        self.assertIn("udp_tunnel_listener", command)
        self.assertIn("udp_relay_listener", command)
        self.assertIn("udp_probe_listener", command)
        self.assertIn("-ltn", command)
        self.assertIn("-lun", command)

    def test_landing_script_checks_persistent_tcp_reverse_link(self):
        command = _health_shell_script(
            "zpanel-gost-123.service", self.tunnel, "203.0.113.10", "server",
            "zpanel-gost-udp-echo-123.service",
        )
        self.assertIn("state established", command)
        self.assertIn("203.0.113.10", command)
        self.assertIn("dport = :24001", command)
        self.assertIn("udp_echo_unit", command)

    def test_health_output_parser(self):
        parsed = _parse_health_output(
            "unit=active\ntcp_tunnel_listener=listening\nudp_relay_listener=missing"
        )
        self.assertEqual(parsed["unit"], "active")
        self.assertEqual(parsed["tcp_tunnel_listener"], "listening")
        self.assertEqual(parsed["udp_relay_listener"], "missing")

class GostUdpProbeTests(unittest.TestCase):
    def test_echo_service_is_loopback_only_and_scoped(self):
        script = _udp_echo_script(24005)
        self.assertIn("sock.bind(('127.0.0.1', 24005))", script)
        self.assertIn("ZPANEL-GOST-UDP-PROBE:", script)
        compile(script, "zpanel-udp-echo.py", "exec")
        unit = _udp_echo_unit_content(
            "/etc/zpanel-gost/test.udp-echo.py", "test-tunnel"
        )
        self.assertIn("test-tunnel", unit)
        self.assertIn("ProtectSystem=strict", unit)

    def test_probe_command_uses_nonce_and_requires_exact_echo(self):
        command = _udp_probe_command(24005)
        self.assertIn("secrets.token_bytes(16)", command)
        self.assertIn("d==p", command)
        self.assertIn("127.0.0.1", command)
        self.assertIn("24005", command)


class GostLifecycleCommandTests(unittest.TestCase):
    def setUp(self):
        self.paths = gost_remote_paths("12345678-1234-5678-1234-567812345678")

    def test_stop_only_stops_the_tunnel_unit(self):
        command = _lifecycle_command("stop", self.paths)
        self.assertIn("systemctl stop zpanel-gost-12345678-1234-5678-1234-567812345678.service", command)
        self.assertIn("systemctl stop zpanel-gost-udp-echo-12345678-1234-5678-1234-567812345678.service", command)
        self.assertNotIn("rm -f", command)

    def test_restart_checks_service_active(self):
        command = _lifecycle_command("restart", self.paths)
        self.assertIn("systemctl restart", command)
        self.assertIn("systemctl is-active", command)

    def test_uninstall_removes_only_per_tunnel_files(self):
        command = _lifecycle_command("uninstall", self.paths)
        self.assertIn(self.paths["config"], command)
        self.assertIn(self.paths["cert"], command)
        self.assertIn(self.paths["key"], command)
        self.assertIn(self.paths["ca"], command)
        self.assertIn(self.paths["unit"], command)
        self.assertNotIn(self.paths["binary"], command)
        self.assertNotIn("ufw", command)
        self.assertNotIn("/etc/sing-box", command)
        self.assertNotIn("mtproxy", command)
        self.assertIn(self.paths["udp_echo_unit"], command)
        self.assertIn(self.paths["udp_echo_script"], command)

    def test_unknown_action_is_rejected(self):
        with self.assertRaises(ValueError):
            _lifecycle_command("delete-everything", self.paths)


if __name__ == "__main__":
    unittest.main()
