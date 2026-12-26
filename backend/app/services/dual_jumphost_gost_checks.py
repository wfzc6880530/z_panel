"""Read-only preflight and end-to-end checks for dual-Jumphost GOST tunnels."""
from __future__ import annotations

import os
import shlex
from types import SimpleNamespace

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models import GostTunnel
from app.services.dual_jumphost_gost_deployer import _load_endpoint, _set_health_status
from app.services.gost_deployer import _run_checked, _udp_probe_command
from app.services.gost_config import gost_remote_paths


def _host_capability_command(ports: list[tuple[str, int, str]]) -> str:
    script = (
        "import socket\n"
        "ports = " + repr(ports) + "\n"
        "for proto, port, bind_host in ports:\n"
        "    family = socket.AF_INET6 if ':' in bind_host else socket.AF_INET\n"
        "    sock = socket.socket(family, socket.SOCK_STREAM if proto == 'tcp' else socket.SOCK_DGRAM)\n"
        "    try:\n"
        "        sock.bind((bind_host, int(port)))\n"
        "    except OSError as exc:\n"
        "        raise SystemExit(f'port_conflict={proto}/{port}: {exc}')\n"
        "    finally:\n"
        "        sock.close()\n"
        "print('ports=free')\n"
    )
    return (
        "set -eu; "
        "arch=$(uname -m); "
        "case \"$arch\" in x86_64|aarch64|arm64) ;; *) echo \"unsupported_arch=$arch\"; exit 21;; esac; "
        "for cmd in python3 ss systemctl curl sha256sum; do "
        "command -v \"$cmd\" >/dev/null 2>&1 || { echo \"missing_dependency=$cmd\"; exit 22; }; done; "
        "printf 'arch=%s\\n' \"$arch\"; "
        f"python3 -c {shlex.quote(script)}; "
        "if command -v ufw >/dev/null 2>&1; then ufw status | head -n 1; else echo 'ufw=not-installed'; fi"
    )


def _b_target_command(target_host: str, tcp_port: int | None, udp_port: int | None, a_host: str, a_port: int) -> str:
    checks = [
        "import socket",
        f"a = {a_host!r}",
        f"a_port = {int(a_port)}",
        "s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)",
        "s.connect((a, a_port))",
        "print('route_to_a=ok local=' + str(s.getsockname()))",
        "s.close()",
        f"target = {target_host!r}",
    ]
    if tcp_port is not None:
        checks.extend([
            f"socket.create_connection((target, {int(tcp_port)}), timeout=4).close()",
            "print('tcp_target=reachable')",
        ])
    if udp_port is not None:
        checks.extend([
            "infos = socket.getaddrinfo(target, None, type=socket.SOCK_DGRAM)",
            "print('udp_target_dns=ok')",
        ])
        # A UDP socket has no generic application-level health handshake. Do not
        # send arbitrary payloads to the configured service during preflight.
    script = "; ".join(checks)
    return (
        "set -eu; command -v python3 >/dev/null 2>&1; "
        f"python3 -c {shlex.quote(script)}"
    )


async def _load_snapshot(tunnel_id: str):
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(GostTunnel).where(GostTunnel.id == tunnel_id))
        row = result.scalar_one_or_none()
        if not row:
            raise ValueError("GOST 隧道不存在")
        a_host, a_key = await _load_endpoint(db, row.endpoint_a_jumphost_id, "A")
        b_host, b_key = await _load_endpoint(db, row.endpoint_b_jumphost_id, "B")
        tunnel = SimpleNamespace(**{
            name: getattr(row, name)
            for name in (
                "id", "status", "tcp_enabled", "tcp_transport", "tcp_listen_port",
                "tcp_forward_port", "udp_enabled", "udp_forward_port",
                "udp_probe_port", "udp_target_port", "target_host", "target_port",
            )
        })
        return tunnel, a_host, a_key, b_host, b_key


def _port_plan(tunnel) -> list[tuple[str, int, str]]:
    ports = [("tcp", int(tunnel.tcp_listen_port), "0.0.0.0")]
    if tunnel.tcp_enabled:
        ports.append(("tcp", int(tunnel.tcp_forward_port), "0.0.0.0"))
    if tunnel.udp_enabled:
        ports.extend([
            ("udp", int(tunnel.udp_forward_port), "0.0.0.0"),
            ("udp", int(tunnel.udp_probe_port), "127.0.0.1"),
        ])
    return ports


async def preflight_dual_jumphost_gost(tunnel_id: str) -> dict:
    """Check SSH access, host prerequisites, A ports and B targets without changing either host."""
    tunnel, a_host, a_key, b_host, b_key = await _load_snapshot(tunnel_id)
    if tunnel.status not in ("draft", "error", "uninstalled"):
        raise ValueError("部署前预检查只允许草稿、失败或已卸载状态；已部署隧道请使用真实测试")
    checks = []

    for label, host, key_path in (("A", a_host, a_key), ("B", b_host, b_key)):
        exists = os.path.isfile(key_path) and os.access(key_path, os.R_OK)
        checks.append({
            "name": f"{label} 端 SSH 私钥文件",
            "endpoint": label,
            "status": "pass" if exists else "fail",
            "detail": "后端运行环境可读取该私钥文件" if exists else "后端运行环境找不到登记的 SSH 私钥文件",
        })
        if not exists:
            continue
        try:
            # _run_checked uses the pinned known_host_key; this is a read-only SSH session.
            output = await _run_checked(
                host.ip, host.ssh_port, host.ssh_user, key_path, host.host_key,
                _host_capability_command(_port_plan(tunnel) if label == "A" else []),
                timeout=20,
            )
            checks.append({
                "name": f"{label} 端 SSH / 系统依赖 / 架构" + (" / 端口占用" if label == "A" else ""),
                "endpoint": label,
                "status": "pass",
                "detail": output[:700],
            })
        except Exception as exc:
            checks.append({
                "name": f"{label} 端 SSH / 系统依赖 / 架构" + (" / 端口占用" if label == "A" else ""),
                "endpoint": label,
                "status": "fail",
                "detail": str(exc)[:500],
            })

    if os.path.isfile(b_key):
        try:
            output = await _run_checked(
                b_host.ip, b_host.ssh_port, b_host.ssh_user, b_key, b_host.host_key,
                _b_target_command(
                    tunnel.target_host,
                    int(tunnel.target_port) if tunnel.tcp_enabled else None,
                    int(tunnel.udp_target_port) if tunnel.udp_enabled else None,
                    a_host.ip, int(tunnel.tcp_listen_port),
                ),
                timeout=15,
            )
            checks.append({
                "name": "B 端目标服务 / 到 A 端路由",
                "endpoint": "B",
                "status": "pass" if (not tunnel.tcp_enabled or "tcp_target=reachable" in output) else "warn",
                "detail": output[:700] + ("；UDP 目标仅完成 DNS 检查，未发送探测数据。" if tunnel.udp_enabled else ""),
            })
        except Exception as exc:
            checks.append({
                "name": "B 端目标服务 / 到 A 端路由",
                "endpoint": "B",
                "status": "fail",
                "detail": str(exc)[:500],
            })

    checks.append({
        "name": "云厂商安全组 / 外部防火墙",
        "endpoint": "A/B",
        "status": "warn",
        "detail": "面板无法读取所有云厂商安全组策略；请确认 A 的 TLS/WSS TCP 隧道端口允许 B 的公网 IP，客户端 TCP/UDP 入口按来源开放。",
    })
    return {
        "ok": not any(item["status"] == "fail" for item in checks),
        "mode": "preflight-read-only",
        "checks": checks,
    }


async def test_dual_jumphost_gost(tunnel_id: str) -> dict:
    """Run actual TCP connection and UDP datagram round-trip probes on a deployed tunnel."""
    tunnel, a_host, a_key, b_host, b_key = await _load_snapshot(tunnel_id)
    if tunnel.status != "deployed":
        raise ValueError("只有已部署状态的隧道才能执行真实测试")
    paths = gost_remote_paths(tunnel_id)
    checks = []
    tcp_status = "disabled"
    udp_status = "disabled"

    try:
        output = await _run_checked(
            b_host.ip, b_host.ssh_port, b_host.ssh_user, b_key, b_host.host_key,
            f"systemctl is-active {shlex.quote(paths['unit_name'])}",
            timeout=15,
        )
        checks.append({"name": "B 端 GOST Client", "endpoint": "B", "status": "pass", "detail": output})
    except Exception as exc:
        checks.append({"name": "B 端 GOST Client", "endpoint": "B", "status": "fail", "detail": str(exc)[:500]})

    try:
        checks_cmd = [
            f"systemctl is-active {shlex.quote(paths['unit_name'])} >/dev/null",
            f"ss -H -lnt 'sport = :{int(tunnel.tcp_listen_port)}' | grep -q ."
        ]
        if tunnel.tcp_enabled:
            checks_cmd.append(f"ss -H -lnt 'sport = :{int(tunnel.tcp_forward_port)}' | grep -q .")
        if tunnel.udp_enabled:
            checks_cmd.append(f"ss -H -lun 'sport = :{int(tunnel.udp_forward_port)}' | grep -q .")
            checks_cmd.append(f"ss -H -lun 'sport = :{int(tunnel.udp_probe_port)}' | grep -q .")
        output = await _run_checked(
            a_host.ip, a_host.ssh_port, a_host.ssh_user, a_key, a_host.host_key,
            " && ".join(checks_cmd), timeout=15,
        )
        checks.append({"name": "A 端 GOST Server / TCP/UDP 监听端口", "endpoint": "A", "status": "pass", "detail": "A 端专属服务处于 active，所有已启用协议的监听端口均存在"})
    except Exception as exc:
        checks.append({"name": "A 端 GOST Server / TCP/UDP 监听端口", "endpoint": "A", "status": "fail", "detail": str(exc)[:500]})

    if tunnel.tcp_enabled:
        try:
            await _run_checked(
                a_host.ip, a_host.ssh_port, a_host.ssh_user, a_key, a_host.host_key,
                f"timeout 5 bash -c 'echo > /dev/tcp/127.0.0.1/{int(tunnel.tcp_forward_port)}'",
                timeout=10,
            )
            tcp_status = "ok"
            checks.append({"name": "TCP 转发入口握手", "endpoint": "A → B", "status": "pass", "detail": f"A:{tunnel.tcp_forward_port} TCP 连接握手成功；未发送应用层数据，因此不等于目标应用协议响应验收。"})
        except Exception as exc:
            tcp_status = "failed"
            checks.append({"name": "TCP 转发入口握手", "endpoint": "A → B", "status": "fail", "detail": str(exc)[:500]})

    if tunnel.udp_enabled:
        try:
            output = await _run_checked(
                a_host.ip, a_host.ssh_port, a_host.ssh_user, a_key, a_host.host_key,
                _udp_probe_command(int(tunnel.udp_probe_port)), timeout=10,
            )
            if "udp_probe=ok" not in output:
                raise RuntimeError("未收到匹配的 UDP echo 数据报")
            udp_status = "ok"
            checks.append({"name": "UDP 数据报往返", "endpoint": "A → GOST RUDP → B → A", "status": "pass", "detail": "收到与随机探测载荷完全匹配的 UDP echo 响应。"})
        except Exception as exc:
            udp_status = "failed"
            checks.append({"name": "UDP 数据报往返", "endpoint": "A → GOST RUDP → B → A", "status": "fail", "detail": str(exc)[:500]})

    await _set_health_status(tunnel_id, tcp_status, udp_status)
    return {
        "ok": not any(item["status"] == "fail" for item in checks),
        "mode": "live-end-to-end-test",
        "checks": checks,
        "tcp_health_status": tcp_status,
        "udp_health_status": udp_status,
    }
