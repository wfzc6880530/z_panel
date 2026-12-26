"""Safety tests for the dual-Jumphost GOST tunnel configuration API."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException

from app.routers import gost_tunnels
from app.schemas import GostTunnelCreate


class FakeResult:
    def __init__(self, value=None):
        self.value = value

    def scalar_one_or_none(self):
        return self.value

    def scalars(self):
        return self

    def all(self):
        return self.value or []


class FakeSession:
    def __init__(self, result=None):
        self.result = result
        self.execute = AsyncMock(return_value=FakeResult(result))
        self.add = lambda item: setattr(self, "added", item)
        self.commit = AsyncMock()
        self.refresh = AsyncMock()
        self.delete = AsyncMock()


class DualJumphostGostApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_rejects_same_machine_for_both_endpoints(self):
        endpoint_id = uuid4()
        with self.assertRaises(HTTPException) as raised:
            await gost_tunnels._get_endpoints(FakeSession(), endpoint_id, endpoint_id)
        self.assertEqual(raised.exception.status_code, 400)

    async def test_create_saves_a_and_b_as_distinct_jumphosts(self):
        a_id, b_id = uuid4(), uuid4()
        body = GostTunnelCreate(
            name="A-to-B",
            endpoint_a_jumphost_id=a_id,
            endpoint_b_jumphost_id=b_id,
            tcp_listen_port=24001,
            tcp_forward_port=24002,
            target_host="127.0.0.1",
            target_port=443,
            auth_secret="0123456789abcdef",
        )
        db = FakeSession()
        with (
            patch.object(gost_tunnels, "_get_endpoints", new=AsyncMock(return_value=(object(), object()))),
            patch.object(gost_tunnels, "_check_ports", new=AsyncMock()),
            patch.object(gost_tunnels, "encrypt", return_value="encrypted-secret"),
        ):
            result = await gost_tunnels.create_gost_tunnel(body, db, None)

        self.assertEqual(result.endpoint_a_jumphost_id, a_id)
        self.assertEqual(result.endpoint_b_jumphost_id, b_id)
        self.assertEqual(result.auth_secret, "encrypted-secret")
        self.assertEqual(result.status, "draft")
        db.commit.assert_awaited_once()

    async def test_create_allows_same_port_number_on_different_hosts(self):
        a_id, b_id = uuid4(), uuid4()
        body = GostTunnelCreate(
            name="invalid",
            endpoint_a_jumphost_id=a_id,
            endpoint_b_jumphost_id=b_id,
            tcp_listen_port=24001,
            tcp_forward_port=24001,
            target_port=443,
        )
        db = FakeSession()
        with (
            patch.object(gost_tunnels, "_get_endpoints", new=AsyncMock(return_value=(object(), object()))),
            patch.object(gost_tunnels, "_check_ports", new=AsyncMock()),
        ):
            result = await gost_tunnels.create_gost_tunnel(body, db, None)
        self.assertEqual(result.tcp_listen_port, result.tcp_forward_port)
        db.commit.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
