"""GOST v3 configuration generation for server-to-jumphost reverse tunnels.

This module only builds configuration dictionaries. Remote installation and
service lifecycle are handled by the dedicated GOST deployer.
"""
from __future__ import annotations

import json
from typing import Any
from uuid import UUID


GOST_VERSION = "3.3.3"
_CONFIG_DIR = "/etc/zpanel-gost"
_UNIT_PREFIX = "zpanel-gost"


def _port(value: int | None, field: str) -> int:
    if value is None or not 1 <= int(value) <= 65535:
        raise ValueError(f"{field} must be a valid TCP/UDP port")
    return int(value)


def _auth(tunnel_id: Any, auth_secret: str) -> dict[str, str]:
    if not auth_secret or len(auth_secret) < 16:
        raise ValueError("A GOST auth_secret of at least 16 characters is required")
    # The tunnel UUID is a stable per-binding username; the secret is the password.
    return {
        "username": f"zpanel-{str(tunnel_id).replace('-', '')[:16]}",
        "password": auth_secret,
    }


def _tunnel_id(tunnel: Any) -> str:
    try:
        return str(UUID(str(tunnel.id)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("Tunnel id must be a UUID") from exc


def _validate_common(tunnel: Any, auth_secret: str) -> tuple[str, dict[str, str]]:
    if not tunnel.enabled:
        raise ValueError("Tunnel binding is disabled")
    if tunnel.connection_mode != "reverse":
        raise ValueError(
            "Only reverse mode is supported by the current GOST deployer; "
            "auto/forward must be implemented and connectivity-tested separately"
        )
    tunnel_id = _tunnel_id(tunnel)
    return tunnel_id, _auth(tunnel_id, auth_secret)


def generate_jumphost_gost_config(
    tunnel: Any, auth_secret: str, cert_file: str, key_file: str,
) -> dict[str, Any]:
    """Generate the GOST server config installed on the jumphost."""
    tunnel_id, auth = _validate_common(tunnel, auth_secret)
    services: list[dict[str, Any]] = []

    if tunnel.vless_reality_enabled:
        tcp_port = _port(tunnel.tcp_tunnel_port, "tcp_tunnel_port")
        if tunnel.tcp_transport not in ("tls", "wss"):
            raise ValueError(f"Unsupported TCP transport: {tunnel.tcp_transport}")
        services.append({
            "name": f"{_UNIT_PREFIX}-tcp-{tunnel_id[:8]}",
            "addr": f":{tcp_port}",
            "handler": {
                "type": "tunnel",
                "auth": auth,
                "metadata": {"tunnel.direct": True},
            },
            "listener": {
                "type": tunnel.tcp_transport,
                "tls": {"certFile": cert_file, "keyFile": key_file},
            },
        })

    if tunnel.hysteria2_enabled:
        udp_port = _port(tunnel.udp_tunnel_port, "udp_tunnel_port")
        if tunnel.udp_transport not in ("quic", "dtls"):
            raise ValueError(f"Unsupported UDP transport: {tunnel.udp_transport}")
        services.append({
            "name": f"{_UNIT_PREFIX}-udp-{tunnel_id[:8]}",
            "addr": f":{udp_port}",
            "handler": {
                "type": "tunnel",
                "auth": auth,
                "metadata": {"tunnel.direct": True},
            },
            "listener": {
                "type": tunnel.udp_transport,
                "tls": {"certFile": cert_file, "keyFile": key_file},
            },
        })

    if not services:
        raise ValueError("At least one of VLESS Reality or Hysteria2 must be enabled")

    return {"services": services}


def generate_server_gost_config(
    tunnel: Any,
    server: Any,
    jumphost: Any,
    auth_secret: str,
    ca_file: str,
) -> dict[str, Any]:
    """Generate the GOST client config installed on the NAT/landing server."""
    tunnel_id, auth = _validate_common(tunnel, auth_secret)
    services: list[dict[str, Any]] = []
    chains: list[dict[str, Any]] = []

    if tunnel.vless_reality_enabled:
        relay_port = _port(tunnel.tcp_relay_port, "tcp_relay_port")
        tunnel_port = _port(tunnel.tcp_tunnel_port, "tcp_tunnel_port")
        if tunnel.tcp_transport not in ("tls", "wss"):
            raise ValueError(f"Unsupported TCP transport: {tunnel.tcp_transport}")
        chain_name = f"{_UNIT_PREFIX}-tcp-chain"
        services.append({
            "name": f"{_UNIT_PREFIX}-tcp-forward",
            "addr": f":{relay_port}",
            "handler": {"type": "rtcp"},
            "listener": {"type": "rtcp", "chain": chain_name},
            "forwarder": {
                "nodes": [{
                    "name": "vless-reality",
                    "addr": f"127.0.0.1:{_port(server.reality_port, 'server.reality_port')}",
                }]
            },
        })
        chains.append({
            "name": chain_name,
            "hops": [{
                "name": "hop-0",
                "nodes": [{
                    "name": "jumphost",
                    "addr": f"{jumphost.ip}:{tunnel_port}",
                    "connector": {
                        "type": "tunnel",
                        "auth": auth,
                        "metadata": {"tunnel.id": tunnel_id},
                    },
                    "dialer": {
                        "type": tunnel.tcp_transport,
                        "tls": {
                            "caFile": ca_file,
                            "secure": True,
                            "serverName": jumphost.ip,
                        },
                    },
                }],
            }],
        })

    if tunnel.hysteria2_enabled:
        relay_port = _port(tunnel.udp_relay_port, "udp_relay_port")
        tunnel_port = _port(tunnel.udp_tunnel_port, "udp_tunnel_port")
        if tunnel.udp_transport not in ("quic", "dtls"):
            raise ValueError(f"Unsupported UDP transport: {tunnel.udp_transport}")
        chain_name = f"{_UNIT_PREFIX}-udp-chain"
        services.append({
            "name": f"{_UNIT_PREFIX}-udp-forward",
            "addr": f":{relay_port}",
            "handler": {"type": "rudp"},
            "listener": {"type": "rudp", "chain": chain_name},
            "forwarder": {
                "nodes": [{
                    "name": "hysteria2",
                    "addr": f"127.0.0.1:{_port(server.hysteria2_port, 'server.hysteria2_port')}",
                }]
            },
        })
        probe_port = _port(tunnel.udp_probe_port, "udp_probe_port")
        services.append({
            "name": f"{_UNIT_PREFIX}-udp-probe",
            # Reverse RUDP listener is exposed on jumphost loopback only.
            "addr": f"127.0.0.1:{probe_port}",
            "handler": {"type": "rudp"},
            "listener": {"type": "rudp", "chain": chain_name},
            "forwarder": {
                "nodes": [{
                    "name": "udp-health-echo",
                    "addr": f"127.0.0.1:{probe_port}",
                }]
            },
        })
        chains.append({
            "name": chain_name,
            "hops": [{
                "name": "hop-0",
                "nodes": [{
                    "name": "jumphost",
                    "addr": f"{jumphost.ip}:{tunnel_port}",
                    "connector": {
                        "type": "tunnel",
                        "auth": auth,
                        "metadata": {"tunnel.id": tunnel_id},
                    },
                    "dialer": {
                        "type": tunnel.udp_transport,
                        "tls": {
                            "caFile": ca_file,
                            "secure": True,
                            "serverName": jumphost.ip,
                        },
                    },
                }],
            }],
        })

    if not services:
        raise ValueError("At least one of VLESS Reality or Hysteria2 must be enabled")

    return {"services": services, "chains": chains}


def gost_config_to_json(config: dict[str, Any]) -> str:
    """Serialize a GOST configuration as UTF-8 JSON."""
    return json.dumps(config, ensure_ascii=False, indent=2) + "\n"


def gost_remote_paths(tunnel_id: Any) -> dict[str, str]:
    """Return Z Panel-owned paths; never overlap distro GOST or sing-box paths."""
    safe_id = str(UUID(str(tunnel_id)))
    return {
        "config": f"{_CONFIG_DIR}/{safe_id}.json",
        "unit": f"/etc/systemd/system/{_UNIT_PREFIX}-{safe_id}.service",
        "unit_name": f"{_UNIT_PREFIX}-{safe_id}.service",
        "binary": "/usr/local/bin/zpanel-gost",
        "cert": f"{_CONFIG_DIR}/{safe_id}.crt",
        "key": f"{_CONFIG_DIR}/{safe_id}.key",
        "ca": f"{_CONFIG_DIR}/{safe_id}.ca.crt",
        "udp_echo_script": f"{_CONFIG_DIR}/{safe_id}.udp-echo.py",
        "udp_echo_unit": f"/etc/systemd/system/{_UNIT_PREFIX}-udp-echo-{safe_id}.service",
        "udp_echo_unit_name": f"{_UNIT_PREFIX}-udp-echo-{safe_id}.service",
    }
