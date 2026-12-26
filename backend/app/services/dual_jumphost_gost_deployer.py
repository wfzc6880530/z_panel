"""Deploy a reverse TCP GOST tunnel between two Jumphost records.

A is the public GOST Server/listener. B is the GOST Client which initiates
an outbound connection to A and exposes B's local target through A's port.
"""
from __future__ import annotations

import ipaddress
import logging
from types import SimpleNamespace

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models import GostTunnel, Jumphost, SSHKey
from app.services.crypto import decrypt
from app.services.gost_config import (
    gost_remote_paths,
    generate_jumphost_gost_config,
)
from app.services.gost_deployer import (
    _deploy_endpoint,
    _generate_tls_material,
    _lifecycle_command,
    _run_checked,
    _deploy_udp_echo,
    _udp_probe_command,
)

logger = logging.getLogger(__name__)


def _format_host_port(host: str, port: int) -> str:
    value = host.strip()
    try:
        parsed = ipaddress.ip_address(value)
        if parsed.version == 6:
            value = f"[{value}]"
    except ValueError:
        if (
            not value
            or any(ch.isspace() for ch in value)
            or any(ch in value for ch in "/[]:")
        ):
            raise ValueError("目标地址格式无效")
    return f"{value}:{int(port)}"


def generate_a_server_config(tunnel, auth_secret: str, cert_file: str, key_file: str) -> dict:
    """A-side GOST Server: TLS/WSS tunnel listener with direct tunnel routing."""
    server_model = SimpleNamespace(
        id=tunnel.id,
        enabled=True,
        connection_mode="reverse",
        # Shared TCP TLS/WSS listener carries both RTCP and RUDP services.
        vless_reality_enabled=True,
        hysteria2_enabled=False,
        tcp_transport=tunnel.tcp_transport,
        tcp_tunnel_port=tunnel.tcp_listen_port,
        udp_transport="quic",
        udp_tunnel_port=None,
    )
    return generate_jumphost_gost_config(
        server_model, auth_secret, cert_file, key_file
    )


def generate_b_client_config(tunnel, a_host: str, ca_file: str, auth_secret: str) -> dict:
    """B-side client: multiplex RTCP and RUDP over one authenticated TLS/WSS tunnel."""
    if not tunnel.tcp_enabled and not tunnel.udp_enabled:
        raise ValueError("至少启用 TCP 或 UDP 一种转发服务")
    if tunnel.tcp_transport not in ("tls", "wss"):
        raise ValueError("隧道承载方式仅支持 TLS/WSS")
    if not auth_secret or len(auth_secret) < 16:
        raise ValueError("GOST 认证密钥至少需要 16 位")
    tunnel_id = str(tunnel.id)
    auth = {
        "username": f"zpanel-{tunnel_id.replace('-', '')[:16]}",
        "password": auth_secret,
    }
    chain_name = f"zpanel-gost-{tunnel_id[:8]}-shared"
    services = []
    if tunnel.tcp_enabled:
        services.append({
            "name": f"zpanel-gost-{tunnel_id[:8]}-tcp-forward",
            "addr": f":{int(tunnel.tcp_forward_port)}",
            "handler": {"type": "rtcp"},
            "listener": {"type": "rtcp", "chain": chain_name},
            "forwarder": {"nodes": [{
                "name": "b-local-tcp-target",
                "addr": _format_host_port(tunnel.target_host, tunnel.target_port),
            }]},
        })
    if tunnel.udp_enabled:
        if not tunnel.udp_forward_port or not tunnel.udp_probe_port or not tunnel.udp_target_port:
            raise ValueError("UDP 入口、探测或目标端口缺失")
        services.append({
            "name": f"zpanel-gost-{tunnel_id[:8]}-udp-forward",
            "addr": f":{int(tunnel.udp_forward_port)}",
            "handler": {"type": "rudp"},
            "listener": {
                "type": "rudp", "chain": chain_name,
                "metadata": {"keepalive": True, "ttl": "60s"},
            },
            "forwarder": {"nodes": [{
                "name": "b-local-udp-target",
                "addr": _format_host_port(tunnel.target_host, tunnel.udp_target_port),
            }]},
        })
        services.append({
            "name": f"zpanel-gost-{tunnel_id[:8]}-udp-probe",
            "addr": f"127.0.0.1:{int(tunnel.udp_probe_port)}",
            "handler": {"type": "rudp"},
            "listener": {
                "type": "rudp", "chain": chain_name,
                "metadata": {"keepalive": True, "ttl": "15s"},
            },
            "forwarder": {"nodes": [{
                "name": "b-loopback-udp-echo",
                "addr": f"127.0.0.1:{int(tunnel.udp_probe_port)}",
            }]},
        })
    node = {
        "name": "a-gost-server",
        "addr": _format_host_port(a_host, tunnel.tcp_listen_port),
        "connector": {
            "type": "tunnel", "auth": auth,
            "metadata": {"tunnel.id": tunnel_id},
        },
        "dialer": {
            "type": tunnel.tcp_transport,
            "tls": {"caFile": ca_file, "secure": True, "serverName": a_host},
        },
    }
    return {
        "services": services,
        "chains": [{"name": chain_name, "hops": [{"name": "hop-0", "nodes": [node]}]}],
    }

async def _set_health_status(tunnel_id: str, tcp_status: str, udp_status: str) -> None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(GostTunnel).where(GostTunnel.id == tunnel_id))
        row = result.scalar_one_or_none()
        if row:
            row.tcp_health_status = tcp_status
            row.udp_health_status = udp_status
            await db.commit()


async def _set_status(tunnel_id: str, status: str, message: str) -> None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(GostTunnel).where(GostTunnel.id == tunnel_id)
        )
        row = result.scalar_one_or_none()
        if row:
            row.status = status
            row.status_message = message[:1000]
            await db.commit()


async def _load_endpoint(db, host_id, label: str):
    result = await db.execute(select(Jumphost).where(Jumphost.id == host_id))
    host = result.scalar_one_or_none()
    if not host:
        raise ValueError(f"{label} 端 Jumphost 记录不存在")
    if host.status != "online":
        raise ValueError(f"{label} 端状态为 {host.status!r}，必须先达到 online")
    if not host.host_key:
        raise ValueError(f"{label} 端尚未固定 SSH 主机指纹")
    key_result = await db.execute(select(SSHKey).where(SSHKey.id == host.ssh_key_id))
    key = key_result.scalar_one_or_none()
    if not key or not key.private_key_path:
        raise ValueError(f"{label} 端 SSH Key 记录或私钥路径缺失")
    return host, key.private_key_path


async def _cleanup_endpoint(host, key_path: str, tunnel_id: str, include_echo: bool = False) -> None:
    paths = gost_remote_paths(tunnel_id)
    command = _lifecycle_command("uninstall", paths, udp_enabled=include_echo, include_echo=include_echo)
    await _run_checked(
        host.ip, host.ssh_port, host.ssh_user, key_path, host.host_key,
        command, timeout=30,
    )


async def deploy_dual_jumphost_gost(tunnel_id: str) -> None:
    """Deploy A listener first, then B outbound client; never touch sing-box."""
    a_host = b_host = None
    a_key_path = b_key_path = None
    try:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(GostTunnel).where(GostTunnel.id == tunnel_id)
            )
            row = result.scalar_one_or_none()
            if not row:
                logger.error("Dual-Jumphost GOST tunnel %s not found", tunnel_id)
                return
            if not row.tcp_enabled and not row.udp_enabled:
                raise ValueError("TCP 和 UDP 至少启用一种转发服务")
            if row.udp_enabled and (
                row.udp_forward_port is None or row.udp_probe_port is None
                or row.udp_target_port is None
            ):
                raise ValueError("UDP 隧道配置不完整")
            if not row.auth_secret:
                raise ValueError("GOST 认证密钥尚未设置")
            a_host, a_key_path = await _load_endpoint(
                db, row.endpoint_a_jumphost_id, "A"
            )
            b_host, b_key_path = await _load_endpoint(
                db, row.endpoint_b_jumphost_id, "B"
            )
            tunnel = SimpleNamespace(**{
                name: getattr(row, name)
                for name in (
                    "id", "name", "tcp_enabled", "tcp_transport",
                    "tcp_listen_port", "tcp_forward_port", "udp_enabled",
                    "udp_forward_port", "udp_probe_port", "udp_target_port",
                    "target_host", "target_port",
                )
            })
            secret = decrypt(row.auth_secret)
            row.status = "deploying"
            row.status_message = "正在部署 A 端 GOST Server…"
            await db.commit()

        paths = gost_remote_paths(tunnel.id)
        cert_pem, key_pem, ca_pem = _generate_tls_material(a_host.ip)
        a_config = generate_a_server_config(
            tunnel, secret, paths["cert"], paths["key"]
        )
        b_config = generate_b_client_config(
            tunnel, a_host.ip, paths["ca"], secret
        )

        # Restrict the tunnel listener to B's public address; the client-facing
        # reverse entry remains open on A for intended consumers.
        restricted_tunnel_rule = (
            'if command -v ufw >/dev/null 2>&1 && ufw status | grep -q "Status: active"; then '
            f"ufw allow from {b_host.ip} to any port {int(tunnel.tcp_listen_port)} proto tcp; fi"
        )
        await _run_checked(
            a_host.ip, a_host.ssh_port, a_host.ssh_user, a_key_path,
            a_host.host_key, restricted_tunnel_rule, timeout=20,
        )
        await _deploy_endpoint(
            host=a_host.ip, port=a_host.ssh_port, username=a_host.ssh_user,
            key_path=a_key_path, host_key=a_host.host_key,
            tunnel_id=str(tunnel.id), config=a_config,
            open_ports=(
                ([(int(tunnel.tcp_forward_port), "tcp")] if tunnel.tcp_enabled else [])
                + ([(int(tunnel.udp_forward_port), "udp")] if tunnel.udp_enabled else [])
            ),
            extra_files={
                paths["cert"]: (cert_pem, "0644"),
                paths["key"]: (key_pem, "0600"),
            },
        )
        await _set_status(
            tunnel_id, "deploying",
            "A 端 GOST Server 已启动，正在部署 B 端主动连接服务…",
        )

        if tunnel.udp_enabled:
            await _deploy_udp_echo(
                b_host.ip, b_host.ssh_port, b_host.ssh_user, b_key_path,
                b_host.host_key, str(tunnel.id), int(tunnel.udp_probe_port),
            )
        await _deploy_endpoint(
            host=b_host.ip, port=b_host.ssh_port, username=b_host.ssh_user,
            key_path=b_key_path, host_key=b_host.host_key,
            tunnel_id=str(tunnel.id), config=b_config,
            open_ports=[],
            extra_files={paths["ca"]: (ca_pem, "0644")},
        )

        # Verify B's client process and A's TCP/UDP listeners.
        await _run_checked(
            b_host.ip, b_host.ssh_port, b_host.ssh_user, b_key_path,
            b_host.host_key,
            f"systemctl is-active {paths['unit_name']}",
            timeout=15,
        )
        checks = [f"ss -H -lnt 'sport = :{int(tunnel.tcp_listen_port)}' | grep -q ."]
        if tunnel.tcp_enabled:
            checks.append(f"ss -H -lnt 'sport = :{int(tunnel.tcp_forward_port)}' | grep -q .")
        if tunnel.udp_enabled:
            checks.extend([
                f"ss -H -lun 'sport = :{int(tunnel.udp_forward_port)}' | grep -q .",
                f"ss -H -lun 'sport = :{int(tunnel.udp_probe_port)}' | grep -q .",
            ])
        await _run_checked(
            a_host.ip, a_host.ssh_port, a_host.ssh_user, a_key_path,
            a_host.host_key, " && ".join(checks), timeout=15,
        )
        if tunnel.tcp_enabled:
            tcp_probe = f"timeout 5 bash -c 'echo > /dev/tcp/127.0.0.1/{int(tunnel.tcp_forward_port)}'"
            await _run_checked(
                a_host.ip, a_host.ssh_port, a_host.ssh_user, a_key_path,
                a_host.host_key, tcp_probe, timeout=10,
            )
        udp_ok = True
        if tunnel.udp_enabled:
            udp_result = await _run_checked(
                a_host.ip, a_host.ssh_port, a_host.ssh_user, a_key_path,
                a_host.host_key, _udp_probe_command(int(tunnel.udp_probe_port)),
                timeout=10,
            )
            udp_ok = "udp_probe=ok" in udp_result
            if not udp_ok:
                raise RuntimeError("UDP 隧道回环探测未收到匹配的数据报")
        await _set_health_status(
            tunnel_id,
            "ok" if tunnel.tcp_enabled else "disabled",
            "ok" if tunnel.udp_enabled and udp_ok else ("disabled" if not tunnel.udp_enabled else "failed"),
        )
        await _set_status(
            tunnel_id, "deployed",
            "A/B 双端服务已启动；"
            + ("TCP 入口探测通过。" if tunnel.tcp_enabled else "TCP 转发已禁用。")
            + (" UDP 数据报往返探测通过。" if tunnel.udp_enabled else " UDP 转发已禁用。"),
        )
        logger.info("Dual-Jumphost GOST tunnel %s deployed", tunnel_id)
    except Exception as exc:
        logger.exception("Dual-Jumphost GOST deployment failed for %s", tunnel_id)
        # Best-effort rollback is limited to this tunnel's Z Panel-owned unit/files.
        for host, key_path in ((b_host, b_key_path), (a_host, a_key_path)):
            if host and key_path:
                try:
                    await _cleanup_endpoint(
                        host, key_path, tunnel_id,
                        include_echo=bool(host is b_host and "tunnel" in locals() and getattr(tunnel, "udp_enabled", False)),
                    )
                except Exception:
                    logger.exception("GOST rollback failed on %s", host.ip)
        await _set_status(tunnel_id, "error", f"部署失败：{str(exc)[:850]}")


async def manage_dual_jumphost_gost(tunnel_id: str, action: str) -> None:
    """Manage only the two systemd units and files owned by this tunnel."""
    if action not in ("stop", "restart", "uninstall"):
        raise ValueError(f"Unsupported GOST action: {action}")
    try:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(GostTunnel).where(GostTunnel.id == tunnel_id)
            )
            row = result.scalar_one_or_none()
            if not row:
                logger.warning("Dual-Jumphost GOST tunnel %s no longer exists", tunnel_id)
                return
            a_host, a_key_path = await _load_endpoint(
                db, row.endpoint_a_jumphost_id, "A"
            )
            b_host, b_key_path = await _load_endpoint(
                db, row.endpoint_b_jumphost_id, "B"
            )
            tunnel_name = row.name
            row.status = {
                "stop": "stopping",
                "restart": "restarting",
                "uninstall": "uninstalling",
            }[action]
            row.status_message = f"正在执行 GOST {action}…"
            await db.commit()

        paths = gost_remote_paths(tunnel_id)
        endpoints = [
            (a_host, a_key_path),
            (b_host, b_key_path),
        ]
        if action == "stop":
            endpoints.reverse()  # Stop B's client before A's listener.
        elif action == "uninstall":
            endpoints.reverse()  # Remove B's client before A's server.
        # Restart in dependency order: A listener first, then B reconnects.
        for host, key_path in endpoints:
            is_b = host.id == b_host.id
            udp_enabled = bool(getattr(row, "udp_enabled", False))
            command = _lifecycle_command(
                action, paths, udp_enabled=udp_enabled,
                include_echo=bool(is_b and udp_enabled),
            )
            await _run_checked(
                host.ip, host.ssh_port, host.ssh_user, key_path,
                host.host_key, command, timeout=45,
            )
        final_status = {
            "stop": "stopped",
            "restart": "deployed",
            "uninstall": "uninstalled",
        }[action]
        await _set_status(
            tunnel_id, final_status,
            f"GOST {action} 已在 A/B 两端完成；防火墙规则保留，未触碰 sing-box。",
        )
        logger.info("Dual-Jumphost GOST %s completed for %s", action, tunnel_name)
    except Exception as exc:
        logger.exception("Dual-Jumphost GOST %s failed for %s", action, tunnel_id)
        await _set_status(tunnel_id, "error", f"GOST {action} 失败：{str(exc)[:850]}")
