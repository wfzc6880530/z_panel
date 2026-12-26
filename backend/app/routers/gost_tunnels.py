"""API for configuring and operating reverse TCP GOST tunnels between Jumphosts.

A is the GOST Server/listener; B is the GOST Client/initiator.
Remote operations run asynchronously through the ARQ worker.
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List
from arq.connections import create_pool

from app.config import settings

from app.database import get_db
from app.deps import get_current_user
from app.models import AdminUser, GostTunnel, Jumphost
from app.schemas import GostTunnelCreate, GostTunnelUpdate, GostTunnelResponse
from app.services.crypto import encrypt

router = APIRouter()


async def _get_endpoints(db: AsyncSession, endpoint_a_id, endpoint_b_id):
    if endpoint_a_id == endpoint_b_id:
        raise HTTPException(status_code=400, detail="A 端和 B 端不能选择同一台机器")
    a_result = await db.execute(select(Jumphost).where(Jumphost.id == endpoint_a_id))
    b_result = await db.execute(select(Jumphost).where(Jumphost.id == endpoint_b_id))
    endpoint_a = a_result.scalar_one_or_none()
    endpoint_b = b_result.scalar_one_or_none()
    if not endpoint_a:
        raise HTTPException(status_code=404, detail="A 端跳板机不存在")
    if not endpoint_b:
        raise HTTPException(status_code=404, detail="B 端跳板机不存在")
    return endpoint_a, endpoint_b


async def _check_ports(
    db: AsyncSession, a_id, listen_port, forward_port,
    udp_enabled=False, udp_forward_port=None, udp_probe_port=None, exclude_id=None,
):
    if listen_port == forward_port:
        raise HTTPException(status_code=400, detail="A 端 TCP 隧道监听端口与 TCP 转发入口端口必须不同")
    if udp_enabled:
        if udp_forward_port is None or udp_probe_port is None:
            raise HTTPException(status_code=400, detail="启用 UDP 时必须设置 UDP 入口端口和 UDP 探测端口")
        if udp_forward_port == udp_probe_port:
            raise HTTPException(status_code=400, detail="UDP 转发入口与探测端口必须不同")
    result = await db.execute(select(GostTunnel))
    for tunnel in result.scalars().all():
        if exclude_id and str(tunnel.id) == str(exclude_id):
            continue
        if str(tunnel.endpoint_a_jumphost_id) == str(a_id):
            tcp_used = {tunnel.tcp_listen_port, tunnel.tcp_forward_port}
            if listen_port in tcp_used or forward_port in tcp_used:
                raise HTTPException(status_code=409, detail="A 端机器上的 GOST TCP 端口与现有隧道冲突")
            if udp_enabled and tunnel.udp_enabled:
                udp_used = {tunnel.udp_forward_port, tunnel.udp_probe_port}
                if udp_forward_port in udp_used or udp_probe_port in udp_used:
                    raise HTTPException(status_code=409, detail="A 端机器上的 GOST UDP 端口与现有隧道冲突")


@router.get("", response_model=List[GostTunnelResponse])
async def list_gost_tunnels(
    db: AsyncSession = Depends(get_db),
    _: AdminUser = Depends(get_current_user),
):
    result = await db.execute(select(GostTunnel).order_by(GostTunnel.created_at.desc()))
    return list(result.scalars().all())


@router.post("", response_model=GostTunnelResponse, status_code=201)
async def create_gost_tunnel(
    body: GostTunnelCreate,
    db: AsyncSession = Depends(get_db),
    _: AdminUser = Depends(get_current_user),
):
    await _get_endpoints(db, body.endpoint_a_jumphost_id, body.endpoint_b_jumphost_id)
    if not body.auth_secret:
        raise HTTPException(status_code=400, detail="首次创建必须设置独立的 GOST 隧道认证密钥")
    if not body.tcp_enabled and not body.udp_enabled:
        raise HTTPException(status_code=400, detail="TCP 和 UDP 至少启用一种")
    if body.udp_enabled and body.udp_target_port is None:
        raise HTTPException(status_code=400, detail="启用 UDP 时必须填写 B 端 UDP 目标端口")
    await _check_ports(
        db, body.endpoint_a_jumphost_id, body.tcp_listen_port,
        body.tcp_forward_port, body.udp_enabled, body.udp_forward_port,
        body.udp_probe_port,
    )
    values = body.model_dump(exclude={"auth_secret"})
    if body.auth_secret:
        values["auth_secret"] = encrypt(body.auth_secret)
    tunnel = GostTunnel(**values, status="draft",
                        status_message="配置已保存；尚未部署到 A/B 两端。")
    db.add(tunnel)
    await db.commit()
    await db.refresh(tunnel)
    return tunnel


@router.patch("/{tunnel_id}", response_model=GostTunnelResponse)
async def update_gost_tunnel(
    tunnel_id: str,
    body: GostTunnelUpdate,
    db: AsyncSession = Depends(get_db),
    _: AdminUser = Depends(get_current_user),
):
    result = await db.execute(select(GostTunnel).where(GostTunnel.id == tunnel_id))
    tunnel = result.scalar_one_or_none()
    if not tunnel:
        raise HTTPException(status_code=404, detail="GOST 隧道不存在")

    updates = body.model_dump(exclude_unset=True, exclude={"auth_secret"})
    a_id = updates.get("endpoint_a_jumphost_id", tunnel.endpoint_a_jumphost_id)
    b_id = updates.get("endpoint_b_jumphost_id", tunnel.endpoint_b_jumphost_id)
    await _get_endpoints(db, a_id, b_id)
    tcp_enabled = updates.get("tcp_enabled", tunnel.tcp_enabled)
    udp_enabled = updates.get("udp_enabled", tunnel.udp_enabled)
    if not tcp_enabled and not udp_enabled:
        raise HTTPException(status_code=400, detail="TCP 和 UDP 至少启用一种")
    listen_port = updates.get("tcp_listen_port", tunnel.tcp_listen_port)
    forward_port = updates.get("tcp_forward_port", tunnel.tcp_forward_port)
    udp_forward_port = updates.get("udp_forward_port", tunnel.udp_forward_port)
    udp_probe_port = updates.get("udp_probe_port", tunnel.udp_probe_port)
    udp_target_port = updates.get("udp_target_port", tunnel.udp_target_port)
    if udp_enabled and udp_target_port is None:
        raise HTTPException(status_code=400, detail="启用 UDP 时必须填写 B 端 UDP 目标端口")
    await _check_ports(
        db, a_id, listen_port, forward_port, udp_enabled,
        udp_forward_port, udp_probe_port, exclude_id=tunnel.id,
    )

    for field, value in updates.items():
        setattr(tunnel, field, value)
    if body.auth_secret:
        tunnel.auth_secret = encrypt(body.auth_secret)
    tunnel.status = "draft"
    tunnel.status_message = "配置已更新；尚未部署到 A/B 两端。"
    await db.commit()
    await db.refresh(tunnel)
    return tunnel


@router.post("/{tunnel_id}/preflight")
async def preflight_gost_tunnel(
    tunnel_id: str,
    db: AsyncSession = Depends(get_db),
    _: AdminUser = Depends(get_current_user),
):
    result = await db.execute(select(GostTunnel).where(GostTunnel.id == tunnel_id))
    if result.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="GOST 隧道不存在")
    from app.services.dual_jumphost_gost_checks import preflight_dual_jumphost_gost
    try:
        return await preflight_dual_jumphost_gost(tunnel_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.post("/{tunnel_id}/test")
async def test_gost_tunnel(
    tunnel_id: str,
    db: AsyncSession = Depends(get_db),
    _: AdminUser = Depends(get_current_user),
):
    result = await db.execute(select(GostTunnel).where(GostTunnel.id == tunnel_id))
    if result.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="GOST 隧道不存在")
    from app.services.dual_jumphost_gost_checks import test_dual_jumphost_gost
    try:
        return await test_dual_jumphost_gost(tunnel_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.post("/{tunnel_id}/deploy")
async def deploy_gost_tunnel(
    tunnel_id: str,
    db: AsyncSession = Depends(get_db),
    _: AdminUser = Depends(get_current_user),
):
    result = await db.execute(select(GostTunnel).where(GostTunnel.id == tunnel_id))
    tunnel = result.scalar_one_or_none()
    if not tunnel:
        raise HTTPException(status_code=404, detail="GOST 隧道不存在")
    if not tunnel.tcp_enabled and not tunnel.udp_enabled:
        raise HTTPException(status_code=400, detail="TCP 和 UDP 至少启用一种")
    if tunnel.udp_enabled and (
        tunnel.udp_forward_port is None or tunnel.udp_probe_port is None
        or tunnel.udp_target_port is None
    ):
        raise HTTPException(status_code=400, detail="UDP 配置不完整，请填写入口、探测和目标端口")
    if not tunnel.auth_secret:
        raise HTTPException(status_code=400, detail="请先配置 GOST 隧道认证密钥")
    if tunnel.status not in ("draft", "error", "uninstalled"):
        raise HTTPException(status_code=409, detail="只有草稿、失败或已卸载的隧道可以重新部署")

    a_host, b_host = await _get_endpoints(
        db, tunnel.endpoint_a_jumphost_id, tunnel.endpoint_b_jumphost_id
    )
    for label, host in (("A", a_host), ("B", b_host)):
        if host.status != "online":
            raise HTTPException(status_code=409, detail=f"{label} 端跳板机状态不是 online，不能部署")
        if not host.host_key:
            raise HTTPException(status_code=409, detail=f"{label} 端尚未完成 SSH 主机指纹固定")
        key_result = await db.execute(select(Jumphost.ssh_key_id).where(Jumphost.id == host.id))
        if not key_result.scalar_one_or_none():
            raise HTTPException(status_code=409, detail=f"{label} 端未配置 SSH Key")

    tunnel.status = "queued"
    tunnel.status_message = "部署任务已排队：先在 A 端启动 GOST Server，再由 B 端主动连接。"
    await db.commit()

    from app.worker import _parse_redis_url
    pool = await create_pool(_parse_redis_url(settings.REDIS_URL))
    try:
        job = await pool.enqueue_job(
            "task_deploy_dual_jumphost_gost",
            str(tunnel.id),
            _job_id=f"gost-dual-deploy-{tunnel.id}",
        )
    except Exception:
        tunnel.status = "error"
        tunnel.status_message = "部署任务入队失败，请检查 Redis/Worker。"
        await db.commit()
        raise
    finally:
        await pool.close()
    if job is None:
        tunnel.status = "error"
        tunnel.status_message = "部署任务未入队（可能已有同 ID 任务）。"
        await db.commit()
        raise HTTPException(status_code=409, detail="该隧道部署任务已在队列中")
    return {"message": "GOST 双端部署任务已排队", "status": "queued", "job_id": job.job_id}


async def _queue_gost_lifecycle(tunnel_id: str, action: str, db: AsyncSession):
    result = await db.execute(select(GostTunnel).where(GostTunnel.id == tunnel_id))
    tunnel = result.scalar_one_or_none()
    if not tunnel:
        raise HTTPException(status_code=404, detail="GOST 隧道不存在")
    allowed = {
        "stop": ("deployed",),
        "restart": ("stopped", "deployed", "error"),
        "uninstall": ("deployed", "stopped", "error"),
    }[action]
    if tunnel.status not in allowed:
        raise HTTPException(status_code=409, detail=f"当前状态 {tunnel.status} 不允许执行 {action}")
    tunnel.status = {
        "stop": "stopping",
        "restart": "restarting",
        "uninstall": "uninstalling",
    }[action]
    tunnel.status_message = f"GOST {action} 操作已排队。"
    await db.commit()

    from app.worker import _parse_redis_url
    pool = await create_pool(_parse_redis_url(settings.REDIS_URL))
    try:
        job = await pool.enqueue_job(
            "task_manage_dual_jumphost_gost",
            str(tunnel.id),
            action,
            _job_id=f"gost-dual-{action}-{tunnel.id}",
        )
    except Exception:
        tunnel.status = "error"
        tunnel.status_message = f"GOST {action} 任务入队失败，请检查 Redis/Worker。"
        await db.commit()
        raise
    finally:
        await pool.close()
    if job is None:
        tunnel.status = "error"
        tunnel.status_message = f"GOST {action} 任务未入队（可能已有同 ID 任务）。"
        await db.commit()
        raise HTTPException(status_code=409, detail="该隧道操作任务已在队列中")
    return {"message": f"GOST {action} 任务已排队", "status": tunnel.status, "job_id": job.job_id}


@router.post("/{tunnel_id}/stop")
async def stop_gost_tunnel(
    tunnel_id: str,
    db: AsyncSession = Depends(get_db),
    _: AdminUser = Depends(get_current_user),
):
    return await _queue_gost_lifecycle(tunnel_id, "stop", db)


@router.post("/{tunnel_id}/restart")
async def restart_gost_tunnel(
    tunnel_id: str,
    db: AsyncSession = Depends(get_db),
    _: AdminUser = Depends(get_current_user),
):
    return await _queue_gost_lifecycle(tunnel_id, "restart", db)


@router.post("/{tunnel_id}/uninstall")
async def uninstall_gost_tunnel(
    tunnel_id: str,
    db: AsyncSession = Depends(get_db),
    _: AdminUser = Depends(get_current_user),
):
    return await _queue_gost_lifecycle(tunnel_id, "uninstall", db)


@router.delete("/{tunnel_id}")
async def delete_gost_tunnel(
    tunnel_id: str,
    db: AsyncSession = Depends(get_db),
    _: AdminUser = Depends(get_current_user),
):
    result = await db.execute(select(GostTunnel).where(GostTunnel.id == tunnel_id))
    tunnel = result.scalar_one_or_none()
    if not tunnel:
        raise HTTPException(status_code=404, detail="GOST 隧道不存在")
    if tunnel.status not in ("draft", "uninstalled"):
        raise HTTPException(status_code=409, detail="只有未部署或已卸载的隧道才能删除")
    await db.delete(tunnel)
    await db.commit()
    return {"message": "GOST 隧道配置已删除"}
