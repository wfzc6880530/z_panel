"""Deploy one Z Panel-managed GOST reverse tunnel to both endpoints."""
from __future__ import annotations

import asyncio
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


def _lifecycle_command(
    action: str, paths: dict[str, str], udp_enabled: bool = True,
    include_echo: bool = True,
) -> str:
    """Manage this tunnel and its optional loopback-only UDP echo probe unit."""
    unit = shlex.quote(paths["unit_name"])
    echo_unit = shlex.quote(paths["udp_echo_unit_name"])
    if action == "stop":
        command = f"systemctl stop {unit}"
        if include_echo:
            command += f" && (systemctl stop {echo_unit} >/dev/null 2>&1 || true)"
        return command
    if action == "restart":
        if include_echo and udp_enabled:
            return (
                f"systemctl restart {echo_unit} && systemctl is-active {echo_unit} "
                f"&& systemctl restart {unit} && sleep 2 && systemctl is-active {unit}"
            )
        command = ""
        if include_echo:
            command = f"(systemctl stop {echo_unit} >/dev/null 2>&1 || true) && "
        return command + f"systemctl restart {unit} && sleep 2 && systemctl is-active {unit}"
    if action == "uninstall":
        owned_files = " ".join(
            shlex.quote(paths[key])
            for key in (
                "unit", "config", "cert", "key", "ca",
                "udp_echo_unit", "udp_echo_script",
            )
        )
        return (
            f"systemctl disable --now {unit} >/dev/null 2>&1 || true; "
            + (
                f"systemctl disable --now {echo_unit} >/dev/null 2>&1 || true; "
                if include_echo else ""
            )
            + f"rm -f {owned_files}; systemctl daemon-reload"
        )
    raise ValueError(f"Unsupported GOST lifecycle action: {action}")


def _udp_echo_script(port: int) -> str:
    return (
        "import socket\n"
        "sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\n"
        f"sock.bind(('127.0.0.1', {int(port)}))\n"
        "while True:\n"
        "    data, peer = sock.recvfrom(256)\n"
        "    if data.startswith(b'ZPANEL-GOST-UDP-PROBE:') and len(data) <= 128:\n"
        "        sock.sendto(data, peer)\n"
    )


def _udp_echo_unit_content(script_path: str, tunnel_id: str) -> str:
    return (
        "[Unit]\n"
        f"Description=Z Panel GOST UDP probe echo {tunnel_id}\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"ExecStart=/usr/bin/env python3 -u {script_path}\n"
        "Restart=always\n"
        "RestartSec=3s\n"
        "NoNewPrivileges=true\n"
"
        "PrivateTmp=true\n"
        "ProtectSystem=strict\n"
        "ProtectHome=true\n"
        "RestrictAddressFamilies=AF_INET\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )


async def _remove_udp_echo(
    host, port, username, key_path, host_key, tunnel_id: str,
) -> None:
    paths = gost_remote_paths(tunnel_id)
    command = (
        f"systemctl disable --now {shlex.quote(paths['udp_echo_unit_name'])} "
        ">/dev/null 2>&1 || true; "
        f"rm -f {shlex.quote(paths['udp_echo_unit'])} "
        f"{shlex.quote(paths['udp_echo_script'])}; systemctl daemon-reload"
    )
    await _run_checked(
        host, port, username, key_path, host_key, command, timeout=20
    )


async def _deploy_udp_echo(
    host, port, username, key_path, host_key, tunnel_id: str, probe_port: int,
) -> None:
    paths = gost_remote_paths(tunnel_id)
    check = (
        "set -eu; "
        f"(systemctl stop {shlex.quote(paths['udp_echo_unit_name'])} >/dev/null 2>&1 || true); "
        "command -v python3 >/dev/null 2>&1; "
        f"! ss -H -lun 'sport = :{int(probe_port)}' | grep -q .; "
        "mkdir -p /etc/zpanel-gost && chmod 0750 /etc/zpanel-gost"
    )
    await _run_checked(
        host, port, username, key_path, host_key, check, timeout=15
    )
    await ssh.write_file(
        host, port, username, key_path, paths["udp_echo_script"],
        _udp_echo_script(probe_port), known_host_key=host_key,
    )
    await ssh.write_file(
        host, port, username, key_path, paths["udp_echo_unit"],
        _udp_echo_unit_content(paths["udp_echo_script"], tunnel_id),
        known_host_key=host_key,
    )
    await _run_checked(
        host, port, username, key_path, host_key,
        f"chmod 0644 {shlex.quote(paths['udp_echo_script'])} "
        f"&& chmod 0644 {shlex.quote(paths['udp_echo_unit'])} "
        f"&& systemctl daemon-reload "
        f"&& systemctl enable {shlex.quote(paths['udp_echo_unit_name'])} "
        f"&& systemctl restart {shlex.quote(paths['udp_echo_unit_name'])} "
        f"&& sleep 1 && systemctl is-active {shlex.quote(paths['udp_echo_unit_name'])}",
        timeout=30,
    )


def _udp_probe_command(port: int) -> str:
    probe = (
        "import secrets,socket; "
        "s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); "
        "s.settimeout(2); "
        "p=b'ZPANEL-GOST-UDP-PROBE:'+secrets.token_bytes(16); "
        f"s.sendto(p,('127.0.0.1',{int(port)})); "
        "d,_=s.recvfrom(256); "
        "assert d==p, 'UDP probe payload mismatch'; "
        "print('udp_probe=ok')"
    )
    return f"python3 -c {shlex.quote(probe)}"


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
            if tunnel_row.hysteria2_enabled and tunnel_row.udp_probe_port is None:
                allocated_result = await db.execute(
                    select(
                        ServerJumphostTunnel.udp_relay_port,
                        ServerJumphostTunnel.udp_tunnel_port,
                        ServerJumphostTunnel.udp_probe_port,
                    ).where(
                        ServerJumphostTunnel.jumphost_id == tunnel_row.jumphost_id,
                        ServerJumphostTunnel.enabled.is_(True),
                        ServerJumphostTunnel.hysteria2_enabled.is_(True),
                        ServerJumphostTunnel.id != tunnel_row.id,
                    )
                )
                used_ports = {
                    int(port)
                    for row in allocated_result.all()
                    for port in row
                    if port is not None
                }
                used_ports.update({
                    int(tunnel_row.udp_relay_port),
                    int(tunnel_row.udp_tunnel_port),
                })
                start_port = 20000 + (int(tunnel_row.id.hex[:8], 16) % 10000)
                for offset in range(10000):
                    candidate = 20000 + ((start_port - 20000 + offset) % 10000)
                    if candidate not in used_ports:
                        tunnel_row.udp_probe_port = candidate
                        break
                if tunnel_row.udp_probe_port is None:
                    raise RuntimeError("No free UDP probe port is available on this jumphost")
                await db.commit()

            tunnel = _snapshot(tunnel_row, (
                "id", "enabled", "connection_mode", "tcp_transport", "udp_transport",
                "vless_reality_enabled", "hysteria2_enabled", "tcp_relay_port",
                "udp_relay_port", "tcp_tunnel_port", "udp_tunnel_port", "udp_probe_port",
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
            tunnel_row.tcp_health_status = "unknown"
            tunnel_row.udp_health_status = "unknown"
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

        if tunnel.hysteria2_enabled:
            await _run_checked(
                jumphost.ip, jumphost.ssh_port, jumphost.ssh_user,
                jumphost_key_path, jumphost.host_key,
                "command -v python3 >/dev/null 2>&1",
                timeout=10,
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
        if tunnel.hysteria2_enabled:
            await _deploy_udp_echo(
                server.ip, server.ssh_port, server.ssh_user,
                server_key_path, server.host_key, str(tunnel.id),
                int(tunnel.udp_probe_port),
            )
        else:
            await _remove_udp_echo(
                server.ip, server.ssh_port, server.ssh_user,
                server_key_path, server.host_key, str(tunnel.id),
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
            udp_enabled = bool(tunnel_row.hysteria2_enabled)
            server = _snapshot(server_row, ("ip", "ssh_port", "ssh_user", "host_key"))
            jumphost = _snapshot(jumphost_row, ("ip", "ssh_port", "ssh_user", "host_key"))
            endpoints = [
                (
                    jumphost.ip, jumphost.ssh_port, jumphost.ssh_user,
                    jumphost_key_row.private_key_path, jumphost.host_key, False,
                ),
                (
                    server.ip, server.ssh_port, server.ssh_user,
                    server_key_row.private_key_path, server.host_key, True,
                ),
            ]
            tunnel_row.status = {
                "stop": "stopping",
                "restart": "restarting",
                "uninstall": "uninstalling",
            }[action]
            tunnel_row.status_message = f"GOST {action} requested for both endpoints."
            tunnel_row.tcp_health_status = "unknown"
            tunnel_row.udp_health_status = "unknown"
            tunnel_row.last_health_check = None
            await db.commit()

        paths = gost_remote_paths(tunnel_uuid)
        for host, port, username, key_path, host_key, is_landing in endpoints:
            # The shared binary and firewall rules are deliberately retained on uninstall.
            command = _lifecycle_command(
                action, paths, udp_enabled=udp_enabled, include_echo=is_landing,
            )
            output = await _run_checked(
                host, port, username, key_path, host_key, command, timeout=45
            )
            if action == "restart" and output.splitlines()[-1:] != ["active"]:
                raise RuntimeError(
                    f"{paths['unit_name']} is not active after restart on {host}"
                )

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


def _health_shell_script(
    unit_name: str, tunnel: Any, jumphost_ip: str, side: str,
    udp_echo_unit_name: str | None = None,
) -> str:
    """Build read-only checks for this tunnel's unit and listener sockets."""
    unit = shlex.quote(unit_name)
    lines = [
        f"printf 'unit='; systemctl is-active {unit} 2>/dev/null || true",
    ]
    if side == "jumphost":
        checks = (
            ("tcp_tunnel_listener", "tcp_tunnel_port", "tcp"),
            ("tcp_relay_listener", "tcp_relay_port", "tcp"),
            ("udp_tunnel_listener", "udp_tunnel_port", "udp"),
            ("udp_relay_listener", "udp_relay_port", "udp"),
            ("udp_probe_listener", "udp_probe_port", "udp"),
        )
        for key, field, proto in checks:
            port = getattr(tunnel, field)
            if port is None:
                continue
            flag = "-ltn" if proto == "tcp" else "-lun"
            lines.append(
                f"printf '{key}='; ss -H {flag} 'sport = :{int(port)}' 2>/dev/null "
                " | grep -q . && echo listening || echo missing"
            )
    else:
        if tunnel.hysteria2_enabled and udp_echo_unit_name:
            echo_unit = shlex.quote(udp_echo_unit_name)
            lines.append(
                f"printf 'udp_echo_unit='; systemctl is-active {echo_unit} 2>/dev/null || true"
            )
        if tunnel.vless_reality_enabled and tunnel.tcp_tunnel_port is not None:
            ip = shlex.quote(jumphost_ip)
            port = int(tunnel.tcp_tunnel_port)
            lines.append(
                "printf 'tcp_reverse_link='; "
                f"ss -H -tn state established dst {ip} dport = :{port} 2>/dev/null "
                "| grep -q . && echo established || echo missing"
            )
    return "; ".join(lines)


def _parse_health_output(output: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in output.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


async def _check_one_server_tunnel_health(tunnel_id: str) -> None:
    async with AsyncSessionLocal() as db:
        tunnel_result = await db.execute(
            select(ServerJumphostTunnel).where(ServerJumphostTunnel.id == tunnel_id)
        )
        tunnel_row = tunnel_result.scalar_one_or_none()
        if not tunnel_row or not tunnel_row.enabled:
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
            raise RuntimeError("The linked server or jumphost no longer exists")

        server_key_result = await db.execute(
            select(SSHKey).where(SSHKey.id == server_row.ssh_key_id)
        )
        jumphost_key_result = await db.execute(
            select(SSHKey).where(SSHKey.id == jumphost_row.ssh_key_id)
        )
        server_key_row = server_key_result.scalar_one_or_none()
        jumphost_key_row = jumphost_key_result.scalar_one_or_none()
        if not server_key_row or not jumphost_key_row:
            raise RuntimeError("SSH key record missing for one of the tunnel endpoints")
        if not server_row.host_key or not jumphost_row.host_key:
            raise RuntimeError("Pinned SSH host keys are required for GOST health checks")

        tunnel = _snapshot(tunnel_row, (
            "enabled", "vless_reality_enabled", "hysteria2_enabled",
            "tcp_tunnel_port", "tcp_relay_port", "udp_tunnel_port", "udp_relay_port",
            "udp_probe_port",
        ))
        server = _snapshot(server_row, (
            "ip", "ssh_port", "ssh_user", "host_key",
        ))
        jumphost = _snapshot(jumphost_row, (
            "ip", "ssh_port", "ssh_user", "host_key",
        ))
        server_key_path = server_key_row.private_key_path
        jumphost_key_path = jumphost_key_row.private_key_path
        paths = gost_remote_paths(tunnel_id)
        unit_name = paths["unit_name"]

    tcp_status = "disabled" if not tunnel.vless_reality_enabled else "failed"
    udp_status = "disabled" if not tunnel.hysteria2_enabled else "failed"
    details: list[str] = []

    try:
        jump_command = _health_shell_script(unit_name, tunnel, jumphost.ip, "jumphost")
        jump_stdout, jump_stderr, jump_code = await ssh.run_command(
            jumphost.ip, jumphost.ssh_port, jumphost.ssh_user,
            jumphost_key_path, jump_command, timeout=10,
            known_host_key=jumphost.host_key,
        )
        if jump_code != 0:
            raise RuntimeError((jump_stderr or jump_stdout or "jumphost health command failed").strip())
        jump_state = _parse_health_output(jump_stdout)

        server_command = _health_shell_script(
            unit_name, tunnel, jumphost.ip, "server", paths["udp_echo_unit_name"],
        )
        server_stdout, server_stderr, server_code = await ssh.run_command(
            server.ip, server.ssh_port, server.ssh_user,
            server_key_path, server_command, timeout=10,
            known_host_key=server.host_key,
        )
        if server_code != 0:
            raise RuntimeError((server_stderr or server_stdout or "landing server health command failed").strip())
        server_state = _parse_health_output(server_stdout)

        both_units_active = (
            jump_state.get("unit") == "active"
            and server_state.get("unit") == "active"
        )
        if tunnel.vless_reality_enabled:
            tcp_checks = (
                jump_state.get("tcp_tunnel_listener") == "listening",
                jump_state.get("tcp_relay_listener") == "listening",
                server_state.get("tcp_reverse_link") == "established",
                both_units_active,
            )
            tcp_status = "connected" if all(tcp_checks) else "failed"
            if tcp_status == "connected":
                details.append(
                    "TCP reverse connection and both jumphost listeners are present; "
                    "this does not yet prove a VLESS Reality client handshake or payload forwarding."
                )
            if tcp_status == "failed":
                details.append(
                    "TCP check failed: "
                    f"jumphost unit={jump_state.get('unit')}, "
                    f"landing unit={server_state.get('unit')}, "
                    f"tunnel listener={jump_state.get('tcp_tunnel_listener')}, "
                    f"relay listener={jump_state.get('tcp_relay_listener')}, "
                    f"reverse link={server_state.get('tcp_reverse_link')}"
                )

        if tunnel.hysteria2_enabled:
            udp_checks = (
                jump_state.get("udp_tunnel_listener") == "listening",
                jump_state.get("udp_relay_listener") == "listening",
                jump_state.get("udp_probe_listener") == "listening",
                server_state.get("udp_echo_unit") == "active",
                both_units_active,
            )
            probe_ok = False
            if all(udp_checks):
                probe_stdout, probe_stderr, probe_code = await ssh.run_command(
                    jumphost.ip, jumphost.ssh_port, jumphost.ssh_user,
                    jumphost_key_path, _udp_probe_command(int(tunnel.udp_probe_port)),
                    timeout=8, known_host_key=jumphost.host_key,
                )
                probe_ok = probe_code == 0 and "udp_probe=ok" in probe_stdout
                if not probe_ok:
                    details.append(
                        "UDP echo probe failed: "
                        + (probe_stderr or probe_stdout or "no matching response").strip()[:300]
                    )
            udp_status = "ok" if all(udp_checks) and probe_ok else "failed"
            if udp_status == "ok":
                details.append(
                    "UDP datagram challenge completed a matching echo round trip through "
                    "the GOST tunnel to the landing host's loopback probe service."
                )
            else:
                details.append(
                    "UDP check failed: "
                    f"jumphost unit={jump_state.get('unit')}, "
                    f"landing unit={server_state.get('unit')}, "
                    f"echo unit={server_state.get('udp_echo_unit')}, "
                    f"tunnel listener={jump_state.get('udp_tunnel_listener')}, "
                    f"relay listener={jump_state.get('udp_relay_listener')}, "
                    f"probe listener={jump_state.get('udp_probe_listener')}"
                )
    except Exception as exc:
        message = str(exc)[:500]
        if tunnel.vless_reality_enabled:
            tcp_status = "failed"
        if tunnel.hysteria2_enabled:
            udp_status = "failed"
        details.append(f"SSH health inspection failed: {message}")
        logger.warning("GOST health check failed for tunnel %s: %s", tunnel_id, message)

    failed = "failed" in (tcp_status, udp_status)
    overall_status = "degraded" if failed else "deployed"
    summary = (
        f"TCP={tcp_status}; UDP={udp_status}. "
        + " ".join(details)
    )
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(ServerJumphostTunnel).where(ServerJumphostTunnel.id == tunnel_id)
        )
        current = result.scalar_one_or_none()
        if not current:
            return
        current.tcp_health_status = tcp_status
        current.udp_health_status = udp_status
        current.status = overall_status
        current.status_message = summary[:1500]
        current.last_health_check = datetime.now(timezone.utc)
        current.updated_at = datetime.now(timezone.utc)
        await db.commit()


async def run_gost_health_checks() -> None:
    """Inspect deployed GOST tunnels with bounded concurrency."""
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(ServerJumphostTunnel.id).where(
                ServerJumphostTunnel.enabled.is_(True),
                ServerJumphostTunnel.status.in_(("deployed", "degraded", "error")),
            )
        )
        tunnel_ids = [str(row[0]) for row in result.all()]

    semaphore = asyncio.Semaphore(5)

    async def check_one(tunnel_id: str) -> None:
        async with semaphore:
            try:
                await _check_one_server_tunnel_health(tunnel_id)
            except Exception as exc:
                logger.exception("Unexpected GOST health check error for %s: %s", tunnel_id, exc)
                async with AsyncSessionLocal() as db:
                    result = await db.execute(
                        select(ServerJumphostTunnel).where(
                            ServerJumphostTunnel.id == tunnel_id
                        )
                    )
                    tunnel = result.scalar_one_or_none()
                    if tunnel:
                        if tunnel.vless_reality_enabled:
                            tunnel.tcp_health_status = "failed"
                        if tunnel.hysteria2_enabled:
                            tunnel.udp_health_status = "failed"
                        tunnel.status = "degraded"
                        tunnel.status_message = f"GOST health check error: {str(exc)[:1000]}"
                        tunnel.last_health_check = datetime.now(timezone.utc)
                        await db.commit()

    await asyncio.gather(*(check_one(tunnel_id) for tunnel_id in tunnel_ids))
