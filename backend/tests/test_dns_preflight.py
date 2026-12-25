"""Tests for remote DNS preflight script generation."""
import unittest

from app.services.dns_preflight import build_dns_preflight_script


class DNSPreflightTests(unittest.TestCase):
    def test_checks_route_before_removing_ipv6_resolver(self):
        script = build_dns_preflight_script()
        self.assertIn("ip -6 route get", script)
        self.assertIn("unreachable IPv6 resolver", script)
        self.assertIn("BAD_V6_LIST", script)

    def test_uses_persistent_resolved_config_and_protects_managed_files(self):
        script = build_dns_preflight_script()
        self.assertIn("systemd-resolved", script)
        self.assertIn("90-zpanel-acme-dns.conf", script)
        self.assertIn("refusing to overwrite it", script)

    def test_validates_acme_and_cloudflare_resolution(self):
        script = build_dns_preflight_script()
        self.assertIn("acme-v02.api.letsencrypt.org", script)
        self.assertIn("api.cloudflare.com", script)
        self.assertIn("DNS_PREFLIGHT_OK", script)


if __name__ == "__main__":
    unittest.main()
