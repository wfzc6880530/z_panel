"""Deploy one Z Panel-managed GOST reverse tunnel to both endpoints."""
from __future__ import annotations

import ipaddress
import logging
import shlex
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models import Jumphost, Server, ServerJumphostTunnel, SSHKey
from app.services import ssh
from app.services.crypto import decrypt
from app.services.gost_config import (
    GOST_VERSION,
    generate_jumphost_gost_config,
    generate_server_gost_config,
    gost_config_to_json,
    gost_remote_paths,
)

logger = logging.getLogger(__name__)

_RELEASE_BASE = f"https://github.com/go-gost/gost/releases/download/v{GOST_VERSION}"
_RELEASES = {
    "x86_64": (
        f"{_RELEASE_BASE}/gost_{GOST_VERSION}_linux_amd64.tar.gz",
        "f4c1255dc892a7014c0ad6e5f1c3573108f7bea4403f04f21873406ab58aa666",
    ),
    "aarch64": (
        f"{_RELEASE_BASE}/gost_{GOST_VERSION}_linux_arm64.tar.gz",
        "4c704c92df6eeea8a3b08d0de4fd3c44343095a20136b3b6cf334f98d2f174ab",
    ),
    "arm64": (
        f"{_RELEASE_BASE}/gost_{GOST_VERSION}_linux_arm64.tar.gz",
        "4c704c92df6eeea8a3b08d0de4fd3c44343095a20136b3b6cf334f98d2f174ab",
    ),
}


def _snapshot(obj, fields: tuple[str, ...]):
    return SimpleNamespace(**{field: getattr(obj, field) for field in fields})


def _generate_tls_material(server_name: str) -> tuple[str, str, str]:
    """Create a private per-tunnel CA and a server certificate with SAN validation."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, "Z Panel GOST Tunnel CA"),
    ])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, content_commitment=False,
                key_encipherment=False, data_encipherment=False,
                key_agreement=False, key_cert_sign=True, crl_sign=True,
                encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .sign(ca_key, hashes.SHA256())
    )

    server_key = ec.generate_private_key(ec.SECP256R1())
    san_value = (
        x509.IPAddress(ipaddress.ip_address(server_name))
        if _is_ip_address(server_name)
        else x509.DNSName(server_name)
    )
    server_name_attr = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, server_name),
    ])
    server_cert = (
        x509.CertificateBuilder()
        .subject_name(server_name_attr)
        .issuer_name(ca_name)
        .public_key(server_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=825))
        .add_extension(x509.SubjectAlternativeName([san_value]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    cert_pem = server_cert.public_bytes(serialization.Encoding.PEM).decode()
    key_pem = server_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM).decode()
    return cert_pem, key_pem, ca_pem


def _is_ip_address(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


async def _set_status(tunnel_id: str, status: str, message: str | None) -> None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(ServerJumphostTunnel).where(ServerJumphostTunnel.id == tunnel_id)
        )
        tunnel = result.scalar_one_or_none()
        if tunnel:
            tunnel.status = status
            tunnel.status_message = message
            if status in ("deployed", "error"):
                tunnel.last_health_check = None
            tunnel.updated_at = datetime.now(timezone.utc)
            await db.commit()


async def _run_checked(host, port, username, key_path, host_key, command, timeout=120):
    stdout, stderr, code = await ssh.run_command(
        host, port, username, key_path, command,
        timeout=timeout, known_host_key=host_key,
    )
    if code != 0:
        detail = (stderr or stdout or "remote command failed").strip()
        raise RuntimeError(detail[:800])
    return stdout.strip()


async def _install_gost(host, port, username, key_path, host_key) -> None:
    arch_output = await _run_checked(
        host, port, username, key_path, host_key, "uname -m", timeout=10
    )
    release = _RELEASES.get(arch_output)
    if not release:
        raise RuntimeError(
            f"Unsupported remote architecture {arch_output!r}; "
            "GOST deployment currently supports Linux amd64 and arm64 only"
        )
    url, checksum = release
    script = (
        "set -eu; "
        "command -v curl >/dev/null 2>&1 || { echo 'curl is required'; exit 10; }; "
        "command -v sha256sum >/dev/null 2>&1 || { echo 'sha256sum is required'; exit 11; }; "
        "TMP_DIR=$(mktemp -d /tmp/zpanel-gost.XXXXXX); "
        "trap 'rm -rf \"$TMP_DIR\"' EXIT; "
        f"curl -fsSL --retry 3 {url!r} -o \"$TMP_DIR/gost.tar.gz\"; "
        f"echo '{checksum}  '\"$TMP_DIR/gost.tar.gz\" | sha256sum -c -; "
        "tar -xzf \"$TMP_DIR/gost.tar.gz\" -C \"$TMP_DIR\"; "
        "GOST_BIN=$(find \"$TMP_DIR\" -type f -name gost -perm /111 | head -n 1); "
        "test -n \"$GOST_BIN\"; "
        "install -m 0755 \"$GOST_BIN\" /usr/local/bin/zpanel-gost; "
        "/usr/local/bin/zpanel-gost -V"
    )
    version_output = await _run_checked(
        host, port, username, key_path, host_key, script, timeout=180
    )
    if GOST_VERSION not in version_output:
        raise RuntimeError(f"Installed GOST version mismatch: {version_output[:200]}")


def _lifecycle_command(action: str, paths: dict[str, str]) -> str:
    """Build a command scoped to one Z Panel tunnel; shared binary/firewall stay intact."""
    unit = shlex.quote(paths["unit_name"])
    if action == "stop":
        return f"systemctl stop {unit}"
    if action == "restart":
        return f"systemctl restart {unit} && sleep 2 && systemctl is-active {unit}"
    if action == "uninstall":
        owned_files = " ".join(
            shlex.quote(paths[key])
            for key in ("unit", "config", "cert", "key", "ca")
        )
        return (
            f"systemctl disable --now {unit} >/dev/null 2>&1 || true; "
            f"rm -f {owned_files}; systemctl daemon-reload"
        )
    raise ValueError(f"Unsupported GOST lifecycle action: {action}")


def _unit_content(config_path: str, tunnel_id: str) -> str:
    return (
        "[Unit]\n"
        f"Description=Z Panel managed GOST tunnel {tunnel_id}\n"
        "Wants=network-online.target\n"
        "After=network-online.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"ExecStart=/usr/local/bin/zpanel-gost -C {config_path}\n"
        "Restart=always\n"
        "RestartSec=5s\n"
        "LimitNOFILE=1048576\n"
        "NoNewPrivileges=true\n"
        "PrivateTmp=true\n"
        "ProtectSystem=full\n"
        "ReadWritePaths=/etc/zpanel-gost\n"
        "KillSignal=SIGTERM\n"
        "TimeoutStopSec=20s\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )


async def _deploy_endpoint(
    *,
    host: str,
    port: int,
    username: str,
    key_path: str,
    host_key: str,
    tunnel_id: str,
    config: dict,
    open_ports: list[tuple[int, str]],
    extra_files: dict[str, tuple[str, str]] | None = None,
) -> None:
    paths = gost_remote_paths(tunnel_id)
    await _install_gost(host, port, username, key_path, host_key)
    await _run_checked(
        host, port, username, key_path, host_key,
        "mkdir -p /etc/zpanel-gost && chmod 0750 /etc/zpanel-gost",
        timeout=10,
    )
    await ssh.write_file(
        host, port, username, key_path,
        paths["config"], gost_config_to_json(config),
        known_host_key=host_key,
    )
    await ssh.write_file(
        host, port, username, key_path,
        paths["unit"], _unit_content(paths["config"], tunnel_id),
        known_host_key=host_key,
    )
    await _run_checked(
        host, port, username, key_path, host_key,
        f"chmod 0600 {paths['config']} && chmod 0644 {paths['unit']}",
        timeout=10,
    )
    for remote_path, (file_content, mode) in (extra_files or {}).items():
        await ssh.write_file(
            host, port, username, key_path, remote_path, file_content,
            known_host_key=host_key,
        )
        await _run_checked(
            host, port, username, key_path, host_key,
            f"chmod {mode} {remote_path}",
            timeout=10,
        )
    if open_ports:
        rules = " && ".join(
            f"ufw allow {int(p)}/{proto}" for p, proto in open_ports
        )
        firewall = (
            'if command -v ufw >/dev/null 2>&1 && '
            'ufw status | grep -q "Status: active"; then '
            f"{rules}; fi"
        )
        await _run_checked(
            host, port, username, key_path, host_key, firewall, timeout=30
        )
    unit = paths["unit_name"]
    result = await _run_checked(
        host, port, username, key_path, host_key,
        f"systemctl daemon-reload && systemctl enable {unit} "
        f"&& systemctl restart {unit} && sleep 2 && systemctl is-active {unit}",
        timeout=45,
    )
    if result.splitlines()[-1:] != ["active"]:
        raise RuntimeError(f"{unit} did not become active: {result[:200]}")


async def deploy_server_tunnel(tunnel_id: str) -> None:
    """Install/update the GOST service on the jumphost and landing server."""
    try:
        async with AsyncSessionLocal() as db:
            tunnel_result = await db.execute(
                select(ServerJumphostTunnel).where(ServerJumphostTunnel.id == tunnel_id)
            )
            tunnel_row = tunnel_result.scalar_one_or_none()
            if not tunnel_row:
                logger.error("GOST tunnel %s not found", tunnel_id)
                return
            if not tunnel_row.enabled:
                raise ValueError("Tunnel binding is disabled")
            if not tunnel_row.auth_secret:
                raise ValueError("GOST authentication secret has not been configured")

            server_result = await db.execute(
                select(Server).where(Server.id == tunnel_row.server_id)
            )
            server_row = server_result.scalar_one_or_none()
            jumphost_result = await db.execute(
                select(Jumphost).where(Jumphost.id == tunnel_row.jumphost_id)
            )
            jumphost_row = jumphost_result.scalar_one_or_none()
            if not server_row or not jumphost_row:
                raise ValueError("The linked server or jumphost no longer exists")

            server_key_result = await db.execute(
                select(SSHKey).where(SSHKey.id == server_row.ssh_key_id)
            )
            jumphost_key_result = await db.execute(
                select(SSHKey).where(SSHKey.id == jumphost_row.ssh_key_id)
            )
            server_key_row = server_key_result.scalar_one_or_none()
            jumphost_key_row = jumphost_key_result.scalar_one_or_none()
            if not server_key_row or not jumphost_key_row:
                raise ValueError("SSH key record missing for one of the tunnel endpoints")
            if not server_row.host_key or not jumphost_row.host_key:
                raise ValueError("SSH host key has not been pinned for both endpoints")

            secret = decrypt(tunnel_row.auth_secret)
            tunnel = _snapshot(tunnel_row, (
                "id", "enabled", "connection_mode", "tcp_transport", "udp_transport",
                "vless_reality_enabled", "hysteria2_enabled", "tcp_relay_port",
                "udp_relay_port", "tcp_tunnel_port", "udp_tunnel_port",
            ))
            if tunnel_row.vless_reality_enabled and not server_row.vless_reality_enabled:
                raise ValueError("VLESS Reality is disabled on the landing server")
            if tunnel_row.hysteria2_enabled and not server_row.hysteria2_enabled:
                raise ValueError("Hysteria2 is disabled on the landing server")
            server = _snapshot(server_row, (
                "ip", "ssh_port", "ssh_user", "host_key", "reality_port",
                "hysteria2_port", "vless_reality_enabled", "hysteria2_enabled",
            ))
            jumphost = _snapshot(jumphost_row, (
                "ip", "ssh_port", "ssh_user", "host_key",
            ))
            server_key_path = server_key_row.private_key_path
            jumphost_key_path = jumphost_key_row.private_key_path
            tunnel_row.status = "deploying"
            tunnel_row.status_message = "Preparing GOST configuration for both endpoints."
            tunnel_row.last_health_check = None
            await db.commit()

        paths = gost_remote_paths(tunnel.id)
        cert_pem, key_pem, ca_pem = _generate_tls_material(jumphost.ip)
        jump_config = generate_jumphost_gost_config(
            tunnel, secret, paths["cert"], paths["key"]
        )
        server_config = generate_server_gost_config(
            tunnel, server, jumphost, secret, paths["ca"]
        )

        jump_ports: list[tuple[int, str]] = []
        if tunnel.vless_reality_enabled:
            jump_ports.extend([
                (int(tunnel.tcp_tunnel_port), "tcp"),
                (int(tunnel.tcp_relay_port), "tcp"),
            ])
        if tunnel.hysteria2_enabled:
            jump_ports.extend([
                (int(tunnel.udp_tunnel_port), "udp"),
                (int(tunnel.udp_relay_port), "udp"),
            ])

        # Start the listener first; the landing server then establishes its reverse tunnel.
        await _deploy_endpoint(
            host=jumphost.ip, port=jumphost.ssh_port, username=jumphost.ssh_user,
            key_path=jumphost_key_path, host_key=jumphost.host_key,
            tunnel_id=str(tunnel.id), config=jump_config, open_ports=jump_ports,
            extra_files={
                paths["cert"]: (cert_pem, "0644"),
                paths["key"]: (key_pem, "0600"),
            },
        )
        await _deploy_endpoint(
            host=server.ip, port=server.ssh_port, username=server.ssh_user,
            key_path=server_key_path, host_key=server.host_key,
            tunnel_id=str(tunnel.id), config=server_config, open_ports=[],
            extra_files={paths["ca"]: (ca_pem, "0644")},
        )
        await _set_status(
            tunnel_id, "deployed",
            "Both GOST services are active. End-to-end TCP/UDP forwarding health checks are still pending.",
        )
        logger.info("GOST tunnel %s deployed on both endpoints", tunnel_id)
    except Exception as exc:
        logger.exception("GOST tunnel deployment failed for %s", tunnel_id)
        await _set_status(tunnel_id, "error", f"GOST deployment failed: {str(exc)[:700]}")


async def manage_server_tunnel(tunnel_id: str, action: str) -> None:
    """Stop, restart, or uninstall only this tunnel's Z Panel-owned systemd unit/files."""
    if action not in ("stop", "restart", "uninstall"):
        raise ValueError(f"Unsupported GOST lifecycle action: {action}")

    try:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(ServerJumphostTunnel).where(ServerJumphostTunnel.id == tunnel_id)
            )
            tunnel_row = result.scalar_one_or_none()
            if not tunnel_row:
                logger.warning("GOST tunnel %s no longer exists", tunnel_id)
                return

            server_result = await db.execute(
                select(Server).where(Server.id == tunnel_row.server_id)
            )
            server_row = server_result.scalar_one_or_none()
            jumphost_result = await db.execute(
                select(Jumphost).where(Jumphost.id == tunnel_row.jumphost_id)
            )
            jumphost_row = jumphost_result.scalar_one_or_none()
            if not server_row or not jumphost_row:
                raise ValueError("The linked server or jumphost no longer exists")

            server_key_result = await db.execute(
                select(SSHKey).where(SSHKey.id == server_row.ssh_key_id)
            )
            jumphost_key_result = await db.execute(
                select(SSHKey).where(SSHKey.id == jumphost_row.ssh_key_id)
            )
            server_key_row = server_key_result.scalar_one_or_none()
            jumphost_key_row = jumphost_key_result.scalar_one_or_none()
            if not server_key_row or not jumphost_key_row:
                raise ValueError("SSH key record missing for one of the tunnel endpoints")
            if not server_row.host_key or not jumphost_row.host_key:
                raise ValueError("SSH host key has not been pinned for both tunnel endpoints")

            tunnel_uuid = str(tunnel_row.id)
            server = _snapshot(server_row, ("ip", "ssh_port", "ssh_user", "host_key"))
            jumphost = _snapshot(jumphost_row, ("ip", "ssh_port", "ssh_user", "host_key"))
            endpoints = [
                (
                    jumphost.ip, jumphost.ssh_port, jumphost.ssh_user,
                    jumphost_key_row.private_key_path, jumphost.host_key,
                ),
                (
                    server.ip, server.ssh_port, server.ssh_user,
                    server_key_row.private_key_path, server.host_key,
                ),
            ]
            tunnel_row.status = {
                "stop": "stopping",
                "restart": "restarting",
                "uninstall": "uninstalling",
            }[action]
            tunnel_row.status_message = f"GOST {action} requested for both endpoints."
            tunnel_row.last_health_check = None
            await db.commit()

        paths = gost_remote_paths(tunnel_uuid)
        for host, port, username, key_path, host_key in endpoints:
            # The shared binary and firewall rules are deliberately retained on uninstall.
            command = _lifecycle_command(action, paths)
            output = await _run_checked(
                host, port, username, key_path, host_key, command, timeout=45
            )
            if action == "restart" and output.splitlines()[-1:] != ["active"]:
                raise RuntimeError(f"{unit} is not active after restart on {host}")

        final_status = {
            "stop": "stopped",
            "restart": "deployed",
            "uninstall": "uninstalled",
        }[action]
        final_message = {
            "stop": "GOST service stopped on both endpoints; configuration and files were retained.",
            "restart": "GOST service restarted and active on both endpoints.",
            "uninstall": (
                "Z Panel GOST service units and per-tunnel files removed from both endpoints. "
                "The shared GOST binary and firewall rules were retained."
            ),
        }[action]
        await _set_status(tunnel_id, final_status, final_message)
        logger.info("GOST tunnel %s action %s completed", tunnel_id, action)
    except Exception as exc:
        logger.exception("GOST tunnel %s action %s failed", tunnel_id, action)
        await _set_status(tunnel_id, "error", f"GOST {action} failed: {str(exc)[:700]}")
