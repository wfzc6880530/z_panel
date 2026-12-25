"""API safety tests for server-to-jumphost GOST tunnel bindings.

These tests call route functions with isolated fake sessions; they never open a
database connection, Redis connection, SSH session, or remote GOST service.
"""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException

from app.routers import server_tunnels
from app.schemas import ServerJumphostTunnelCreate, ServerJumphostTunnelUpdate


class FakeResult:
    def __init__(self, value=None):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class FakeSession:
    def __init__(self, result=None):
        self.result = result
        self.execute = AsyncMock(return_value=FakeResult(result))
        self.commit = AsyncMock()
        self.refresh = AsyncMock()
        self.delete = AsyncMock()


class ServerTunnelApiSafetyTests(unittest.IsolatedAsyncioTestCase):
    async def test_create_rejects_second_binding_for_same_server(self):
        server_id, jumphost_id = uuid4(), uuid4()
        db = FakeSession(result=SimpleNamespace(id=uuid4()))
        body = ServerJumphostTunnelCreate(
            server_id=server_id,
            jumphost_id=jumphost_id,
        )

        with patch.object(server_tunnels, "_validate_references", new=AsyncMock()):
            with self.assertRaises(HTTPException) as raised:
                await server_tunnels.create_server_tunnel(body, db, None)

        self.assertEqual(raised.exception.status_code, 409)
        db.commit.assert_not_awaited()

    async def test_port_conflict_checks_tcp_tunnel_listener(self):
        db = FakeSession(result=SimpleNamespace(id=uuid4()))

        with self.assertRaises(HTTPException) as raised:
            await server_tunnels._check_port_conflicts(
                db,
                uuid4(),
                tcp_port=None,
                udp_port=None,
                tcp_tunnel_port=25001,
                udp_tunnel_port=None,
                udp_probe_port=None,
            )

        self.assertEqual(raised.exception.status_code, 409)
        self.assertIn("TCP port 25001", raised.exception.detail)

    async def test_port_conflict_checks_udp_probe_port(self):
        db = FakeSession(result=SimpleNamespace(id=uuid4()))

        with self.assertRaises(HTTPException) as raised:
            await server_tunnels._check_port_conflicts(
                db,
                uuid4(),
                tcp_port=None,
                udp_port=None,
                tcp_tunnel_port=None,
                udp_tunnel_port=None,
                udp_probe_port=26001,
            )

        self.assertEqual(raised.exception.status_code, 409)
        self.assertIn("UDP port 26001", raised.exception.detail)

    async def test_configuration_update_invalidates_previous_health(self):
        tunnel = SimpleNamespace(
            id=uuid4(),
            server_id=uuid4(),
            jumphost_id=uuid4(),
            enabled=False,
            vless_reality_enabled=True,
            hysteria2_enabled=True,
            tcp_relay_port=None,
            udp_relay_port=None,
            tcp_tunnel_port=None,
            udp_tunnel_port=None,
            udp_probe_port=None,
            status="deployed",
            status_message=None,
            tcp_health_status="healthy",
            udp_health_status="healthy",
            last_health_check=object(),
        )
        db = FakeSession(result=tunnel)
        body = ServerJumphostTunnelUpdate(tcp_relay_port=25002)

        with (
            patch.object(server_tunnels, "_validate_references", new=AsyncMock()),
            patch.object(server_tunnels, "_check_port_conflicts", new=AsyncMock()),
        ):
            result = await server_tunnels.update_server_tunnel(str(tunnel.id), body, db, None)

        self.assertIs(result, tunnel)
        self.assertEqual(tunnel.status, "pending")
        self.assertEqual(tunnel.tcp_health_status, "unknown")
        self.assertEqual(tunnel.udp_health_status, "unknown")
        self.assertIsNone(tunnel.last_health_check)
        db.commit.assert_awaited_once()

    async def test_delete_refuses_binding_until_remote_uninstall_completed(self):
        tunnel = SimpleNamespace(id=uuid4(), status="deployed")
        db = FakeSession(result=tunnel)

        with self.assertRaises(HTTPException) as raised:
            await server_tunnels.delete_server_tunnel(str(tunnel.id), db, None)

        self.assertEqual(raised.exception.status_code, 409)
        db.delete.assert_not_awaited()
        db.commit.assert_not_awaited()

    async def test_restart_and_uninstall_are_scoped_to_exact_tunnel(self):
        for action, expected_status in (("restart", "restarting"), ("uninstall", "uninstalling")):
            with self.subTest(action=action):
                tunnel_id = uuid4()
                tunnel = SimpleNamespace(
                    id=tunnel_id, status="deployed", status_message=None,
                    last_health_check=object(),
                )
                db = FakeSession(result=tunnel)
                job = SimpleNamespace(job_id=f"gost-{action}-test")
                pool = SimpleNamespace(enqueue_job=AsyncMock(return_value=job))

                with patch.object(
                    server_tunnels, "_get_arq_pool", new=AsyncMock(return_value=pool)
                ):
                    result = await server_tunnels._queue_gost_lifecycle_action(
                        str(tunnel_id), action, db
                    )

                pool.enqueue_job.assert_awaited_once_with(
                    "task_manage_server_tunnel",
                    str(tunnel_id),
                    action,
                    _job_id=f"gost-{action}-{tunnel_id}",
                )
                self.assertEqual(result["status"], expected_status)
                self.assertEqual(tunnel.status, expected_status)
                db.commit.assert_awaited_once()

    async def test_duplicate_lifecycle_job_does_not_change_tunnel_state(self):
        tunnel_id = uuid4()
        tunnel = SimpleNamespace(
            id=tunnel_id, status="stopping", status_message="already queued",
            last_health_check=object(),
        )
        db = FakeSession(result=tunnel)
        pool = SimpleNamespace(enqueue_job=AsyncMock(return_value=None))

        with patch.object(server_tunnels, "_get_arq_pool", new=AsyncMock(return_value=pool)):
            result = await server_tunnels._queue_gost_lifecycle_action(
                str(tunnel_id), "stop", db
            )

        self.assertEqual(result["status"], "stopping")
        self.assertIsNotNone(tunnel.last_health_check)
        db.commit.assert_not_awaited()

    async def test_lifecycle_action_is_queued_for_exact_tunnel(self):
        tunnel_id = uuid4()
        tunnel = SimpleNamespace(id=tunnel_id, status="deployed", status_message=None,
                                 last_health_check=object())
        db = FakeSession(result=tunnel)
        job = SimpleNamespace(job_id="gost-stop-test")
        pool = SimpleNamespace(enqueue_job=AsyncMock(return_value=job))

        with patch.object(server_tunnels, "_get_arq_pool", new=AsyncMock(return_value=pool)):
            result = await server_tunnels._queue_gost_lifecycle_action(
                str(tunnel_id), "stop", db
            )

        pool.enqueue_job.assert_awaited_once_with(
            "task_manage_server_tunnel",
            str(tunnel_id),
            "stop",
            _job_id=f"gost-stop-{tunnel_id}",
        )
        self.assertEqual(result["status"], "stopping")
        self.assertEqual(tunnel.status, "stopping")
        db.commit.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
