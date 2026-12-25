"""Server-to-jumphost GOST tunnel binding and deployment API."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List
from arq.connections import create_pool

from app.database import get_db
from app.deps import get_current_user
from app.models import (
    AdminUser,
    Jumphost,
    Server,
    ServerJumphostTunnel,
)
from app.schemas import (
    ServerJumphostTunnelCreate,
    ServerJumphostTunnelUpdate,
    ServerJumphostTunnelResponse,
)
from app.services.crypto import encrypt
from app.config import settings

router = APIRouter()


async def _get_arq_pool():
    from app.worker import _parse_redis_url
    return await create_pool(_parse_redis_url(settings.REDIS_URL))


async def _validate_references(db: AsyncSession, server_id, jumphost_id):
    server_result = await db.execute(select(Server).where(Server.id == server_id))
    if not server_result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Server not found")

    jumphost_result = await db.execute(select(Jumphost).where(Jumphost.id == jumphost_id))
    if not jumphost_result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Jumphost not found")


async def _check_port_conflicts(
    db: AsyncSession,
    jumphost_id,
    tcp_port,
    udp_port,
    tcp_tunnel_port,
    udp_tunnel_port,
    udp_probe_port,
    exclude_id=None,
):
    tcp_candidates = {port for port in (tcp_port, tcp_tunnel_port) if port is not None}
    for candidate in tcp_candidates:
        query = select(ServerJumphostTunnel).where(
            ServerJumphostTunnel.jumphost_id == jumphost_id,
            ServerJumphostTunnel.enabled.is_(True),
            ServerJumphostTunnel.vless_reality_enabled.is_(True),
            (ServerJumphostTunnel.tcp_relay_port == candidate)
            | (ServerJumphostTunnel.tcp_tunnel_port == candidate),
        )
        if exclude_id:
            query = query.where(ServerJumphostTunnel.id != exclude_id)
        if (await db.execute(query)).scalar_one_or_none():
            raise HTTPException(
                status_code=409,
                detail=f"TCP port {candidate} is already allocated on this jumphost",
            )

    udp_candidates = {port for port in (udp_port, udp_tunnel_port, udp_probe_port) if port is not None}
    for candidate in udp_candidates:
        query = select(ServerJumphostTunnel).where(
            ServerJumphostTunnel.jumphost_id == jumphost_id,
            ServerJumphostTunnel.enabled.is_(True),
            ServerJumphostTunnel.hysteria2_enabled.is_(True),
            (ServerJumphostTunnel.udp_relay_port == candidate)
            | (ServerJumphostTunnel.udp_tunnel_port == candidate)
            | (ServerJumphostTunnel.udp_probe_port == candidate),
        )
        if exclude_id:
            query = query.where(ServerJumphostTunnel.id != exclude_id)
        if (await db.execute(query)).scalar_one_or_none():
            raise HTTPException(
                status_code=409,
                detail=f"UDP port {candidate} is already allocated on this jumphost",
            )


def _validate_enabled_ports(
    enabled, reality_enabled, hy2_enabled,
    tcp_port, udp_port, tcp_tunnel_port, udp_tunnel_port, udp_probe_port,
):
    if enabled and not reality_enabled and not hy2_enabled:
        raise HTTPException(status_code=400, detail="Enable at least one forwarded protocol")
    if enabled and reality_enabled:
        if tcp_port is None:
            raise HTTPException(status_code=400, detail="TCP relay port is required when VLESS Reality forwarding is enabled")
        if tcp_tunnel_port is None:
            raise HTTPException(status_code=400, detail="TCP tunnel listener port is required when VLESS Reality forwarding is enabled")
    if enabled and hy2_enabled:
        if udp_port is None:
            raise HTTPException(status_code=400, detail="UDP relay port is required when Hysteria2 forwarding is enabled")
        if udp_tunnel_port is None:
            raise HTTPException(status_code=400, detail="UDP tunnel listener port is required when Hysteria2 forwarding is enabled")
    if enabled and reality_enabled and tcp_port == tcp_tunnel_port:
        raise HTTPException(status_code=400, detail="TCP relay and tunnel listener ports must be different")
    if enabled and hy2_enabled and udp_port == udp_tunnel_port:
        raise HTTPException(status_code=400, detail="UDP relay and tunnel listener ports must be different")
    if enabled and hy2_enabled and udp_probe_port is not None:
        if udp_probe_port in (udp_port, udp_tunnel_port):
            raise HTTPException(status_code=400, detail="UDP probe port must differ from relay and tunnel listener ports")


@router.get("", response_model=List[ServerJumphostTunnelResponse])
async def list_server_tunnels(
    db: AsyncSession = Depends(get_db),
    _: AdminUser = Depends(get_current_user),
):
    result = await db.execute(
        select(ServerJumphostTunnel).order_by(ServerJumphostTunnel.created_at.desc())
    )
    return list(result.scalars().all())


@router.post("", response_model=ServerJumphostTunnelResponse, status_code=201)
async def create_server_tunnel(
    body: ServerJumphostTunnelCreate,
    db: AsyncSession = Depends(get_db),
    _: AdminUser = Depends(get_current_user),
):
    await _validate_references(db, body.server_id, body.jumphost_id)
    existing = await db.execute(
        select(ServerJumphostTunnel).where(ServerJumphostTunnel.server_id == body.server_id)
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="This server already has a jumphost tunnel binding")

    _validate_enabled_ports(
        body.enabled,
        body.vless_reality_enabled,
        body.hysteria2_enabled,
        body.tcp_relay_port,
        body.udp_relay_port,
        body.tcp_tunnel_port,
        body.udp_tunnel_port,
        body.udp_probe_port,
    )
    await _check_port_conflicts(
        db,
        body.jumphost_id,
        body.tcp_relay_port if body.enabled and body.vless_reality_enabled else None,
        body.udp_relay_port if body.enabled and body.hysteria2_enabled else None,
        body.tcp_tunnel_port if body.enabled and body.vless_reality_enabled else None,
        body.udp_tunnel_port if body.enabled and body.hysteria2_enabled else None,
        body.udp_probe_port if body.enabled and body.hysteria2_enabled else None,
    )

    values = body.model_dump(exclude={"auth_secret"})
    if body.auth_secret:
        values["auth_secret"] = encrypt(body.auth_secret)
    tunnel = ServerJumphostTunnel(**values)
    db.add(tunnel)
    await db.commit()
    await db.refresh(tunnel)
    return tunnel


@router.get("/{tunnel_id}", response_model=ServerJumphostTunnelResponse)
async def get_server_tunnel(
    tunnel_id: str,
    db: AsyncSession = Depends(get_db),
    _: AdminUser = Depends(get_current_user),
):
    result = await db.execute(
        select(ServerJumphostTunnel).where(ServerJumphostTunnel.id == tunnel_id)
    )
    tunnel = result.scalar_one_or_none()
    if not tunnel:
        raise HTTPException(status_code=404, detail="Tunnel binding not found")
    return tunnel


@router.patch("/{tunnel_id}", response_model=ServerJumphostTunnelResponse)
async def update_server_tunnel(
    tunnel_id: str,
    body: ServerJumphostTunnelUpdate,
    db: AsyncSession = Depends(get_db),
    _: AdminUser = Depends(get_current_user),
):
    result = await db.execute(
        select(ServerJumphostTunnel).where(ServerJumphostTunnel.id == tunnel_id)
    )
    tunnel = result.scalar_one_or_none()
    if not tunnel:
        raise HTTPException(status_code=404, detail="Tunnel binding not found")

    updates = body.model_dump(exclude_unset=True)
    new_jumphost_id = updates.get("jumphost_id", tunnel.jumphost_id)
    await _validate_references(db, tunnel.server_id, new_jumphost_id)

    enabled = updates.get("enabled", tunnel.enabled)
    reality_enabled = updates.get("vless_reality_enabled", tunnel.vless_reality_enabled)
    hy2_enabled = updates.get("hysteria2_enabled", tunnel.hysteria2_enabled)
    tcp_port = updates.get("tcp_relay_port", tunnel.tcp_relay_port)
    udp_port = updates.get("udp_relay_port", tunnel.udp_relay_port)
    tcp_tunnel_port = updates.get("tcp_tunnel_port", tunnel.tcp_tunnel_port)
    udp_tunnel_port = updates.get("udp_tunnel_port", tunnel.udp_tunnel_port)
    udp_probe_port = updates.get("udp_probe_port", tunnel.udp_probe_port)
    _validate_enabled_ports(
        enabled, reality_enabled, hy2_enabled,
        tcp_port, udp_port, tcp_tunnel_port, udp_tunnel_port, udp_probe_port,
    )
    await _check_port_conflicts(
        db,
        new_jumphost_id,
        tcp_port if enabled and reality_enabled else None,
        udp_port if enabled and hy2_enabled else None,
        tcp_tunnel_port if enabled and reality_enabled else None,
        udp_tunnel_port if enabled and hy2_enabled else None,
        udp_probe_port if enabled and hy2_enabled else None,
        exclude_id=tunnel.id,
    )

    secret = updates.pop("auth_secret", None)
    if secret:
        updates["auth_secret"] = encrypt(secret)
    for field, value in updates.items():
        setattr(tunnel, field, value)

    # Configuration changes invalidate any previously reported remote state.
    if updates:
        tunnel.status = "pending"
        tunnel.status_message = "Configuration changed; synchronize the tunnel to apply it."
        tunnel.tcp_health_status = "unknown"
        tunnel.udp_health_status = "unknown"
        tunnel.last_health_check = None

    await db.commit()
    await db.refresh(tunnel)
    return tunnel


@router.post("/{tunnel_id}/sync")
async def sync_server_tunnel(
    tunnel_id: str,
    db: AsyncSession = Depends(get_db),
    _: AdminUser = Depends(get_current_user),
):
    result = await db.execute(
        select(ServerJumphostTunnel).where(ServerJumphostTunnel.id == tunnel_id)
    )
    tunnel = result.scalar_one_or_none()
    if not tunnel:
        raise HTTPException(status_code=404, detail="Tunnel binding not found")
    if not tunnel.enabled:
        raise HTTPException(status_code=400, detail="Enable the tunnel binding before synchronizing")
    if not tunnel.auth_secret:
        raise HTTPException(status_code=400, detail="Configure the GOST authentication secret before synchronizing")

    pool = await _get_arq_pool()
    job = await pool.enqueue_job(
        "task_deploy_server_tunnel",
        str(tunnel.id),
        _job_id=f"gost-deploy-{tunnel.id}",
    )
    tunnel.status = "queued"
    tunnel.status_message = "GOST deployment has been queued for both endpoints."
    tunnel.tcp_health_status = "unknown"
    tunnel.udp_health_status = "unknown"
    tunnel.last_health_check = None
    await db.commit()
    return {
        "message": "GOST deployment queued for the jumphost and landing server.",
        "status": "queued",
        "job_id": job.job_id if job else None,
    }


async def _queue_gost_lifecycle_action(
    tunnel_id: str,
    action: str,
    db: AsyncSession,
):
    result = await db.execute(
        select(ServerJumphostTunnel).where(ServerJumphostTunnel.id == tunnel_id)
    )
    tunnel = result.scalar_one_or_none()
    if not tunnel:
        raise HTTPException(status_code=404, detail="Tunnel binding not found")

    pool = await _get_arq_pool()
    job = await pool.enqueue_job(
        "task_manage_server_tunnel",
        str(tunnel.id),
        action,
        _job_id=f"gost-{action}-{tunnel.id}",
    )
    if job is None:
        return {
            "message": f"GOST {action} task is already queued or running.",
            "status": tunnel.status,
            "job_id": None,
        }

    tunnel.status = {
        "stop": "stopping",
        "restart": "restarting",
        "uninstall": "uninstalling",
    }[action]
    tunnel.status_message = f"GOST {action} queued for both endpoints."
    tunnel.last_health_check = None
    await db.commit()
    return {
        "message": f"GOST {action} queued for both endpoints.",
        "status": tunnel.status,
        "job_id": job.job_id,
    }


@router.post("/{tunnel_id}/stop")
async def stop_server_tunnel(
    tunnel_id: str,
    db: AsyncSession = Depends(get_db),
    _: AdminUser = Depends(get_current_user),
):
    return await _queue_gost_lifecycle_action(tunnel_id, "stop", db)


@router.post("/{tunnel_id}/restart")
async def restart_server_tunnel(
    tunnel_id: str,
    db: AsyncSession = Depends(get_db),
    _: AdminUser = Depends(get_current_user),
):
    return await _queue_gost_lifecycle_action(tunnel_id, "restart", db)


@router.post("/{tunnel_id}/uninstall")
async def uninstall_server_tunnel(
    tunnel_id: str,
    db: AsyncSession = Depends(get_db),
    _: AdminUser = Depends(get_current_user),
):
    return await _queue_gost_lifecycle_action(tunnel_id, "uninstall", db)


@router.delete("/{tunnel_id}")
async def delete_server_tunnel(
    tunnel_id: str,
    db: AsyncSession = Depends(get_db),
    _: AdminUser = Depends(get_current_user),
):
    result = await db.execute(
        select(ServerJumphostTunnel).where(ServerJumphostTunnel.id == tunnel_id)
    )
    tunnel = result.scalar_one_or_none()
    if not tunnel:
        raise HTTPException(status_code=404, detail="Tunnel binding not found")
    if tunnel.status not in ("unconfigured", "uninstalled"):
        raise HTTPException(
            status_code=409,
            detail=(
                "Remote GOST may still exist. Run the uninstall action on both endpoints "
                "and wait for status=uninstalled before deleting this binding."
            ),
        )
    await db.delete(tunnel)
    await db.commit()
    return {"message": "Tunnel binding deleted; remote Z Panel GOST files were already uninstalled."}
