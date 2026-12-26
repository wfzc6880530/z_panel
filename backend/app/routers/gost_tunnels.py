"""CRUD API for GOST tunnels whose A and B endpoints are both Jumphosts.

This first iteration stores and validates topology only. It does not SSH to
either endpoint or deploy GOST; deployment is deliberately a separate phase.
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List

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


async def _check_ports(db: AsyncSession, a_id, listen_port, forward_port, exclude_id=None):
    result = await db.execute(select(GostTunnel))
    for tunnel in result.scalars().all():
        if exclude_id and str(tunnel.id) == str(exclude_id):
            continue
        if str(tunnel.endpoint_a_jumphost_id) != str(a_id):
            continue
        if listen_port in (tunnel.tcp_listen_port, tunnel.tcp_forward_port):
            raise HTTPException(status_code=409, detail=f"A 端机器上的 TCP 端口 {listen_port} 已被占用")
        if forward_port in (tunnel.tcp_listen_port, tunnel.tcp_forward_port):
            raise HTTPException(status_code=409, detail=f"A 端机器上的 TCP 端口 {forward_port} 已被占用")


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
    if body.tcp_listen_port == body.tcp_forward_port:
        raise HTTPException(status_code=400, detail="A 端隧道监听端口与客户端转发入口端口必须不同")
    await _check_ports(db, body.endpoint_a_jumphost_id, body.tcp_listen_port, body.tcp_forward_port)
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
    listen_port = updates.get("tcp_listen_port", tunnel.tcp_listen_port)
    forward_port = updates.get("tcp_forward_port", tunnel.tcp_forward_port)
    if listen_port == forward_port:
        raise HTTPException(status_code=400, detail="A 端隧道监听端口与客户端转发入口端口必须不同")
    await _check_ports(db, a_id, listen_port, forward_port, exclude_id=tunnel.id)

    for field, value in updates.items():
        setattr(tunnel, field, value)
    if body.auth_secret:
        tunnel.auth_secret = encrypt(body.auth_secret)
    tunnel.status = "draft"
    tunnel.status_message = "配置已更新；尚未部署到 A/B 两端。"
    await db.commit()
    await db.refresh(tunnel)
    return tunnel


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
