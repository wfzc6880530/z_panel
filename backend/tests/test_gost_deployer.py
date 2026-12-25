"""Safety tests for GOST remote lifecycle commands."""
import unittest

from app.services.gost_config import gost_remote_paths
from app.services.gost_deployer import _lifecycle_command


class GostLifecycleCommandTests(unittest.TestCase):
    def setUp(self):
        self.paths = gost_remote_paths("12345678-1234-5678-1234-567812345678")

    def test_stop_only_stops_the_tunnel_unit(self):
        command = _lifecycle_command("stop", self.paths)
        self.assertEqual(command, "systemctl stop zpanel-gost-12345678-1234-5678-1234-567812345678.service")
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

    def test_unknown_action_is_rejected(self):
        with self.assertRaises(ValueError):
            _lifecycle_command("delete-everything", self.paths)


if __name__ == "__main__":
    unittest.main()
