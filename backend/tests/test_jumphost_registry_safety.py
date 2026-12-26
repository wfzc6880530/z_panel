"""Regression tests for the Jumphost registry's no-remote-mutation contract."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from app.routers import jumphosts
from app.schemas import JumphostCreate
from app.services import health
from app.services.jumphost_provisioner import provision_jumphost
from app.services.jumphost_config_pusher import push_config_to_jumphost
from app import worker


class FakeResult:
    def __init__(self, value=None):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class FakeSession:
    def __init__(self, result=None):
        self.execute = AsyncMock(return_value=FakeResult(result))
        self.add = Mock()
        self.commit = AsyncMock()
        self.refresh = AsyncMock()
        self.delete = AsyncMock()


class AsyncSessionContext:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, exc_type, exc, tb):
        return False


class JumphostRegistrySafetyTests(unittest.IsolatedAsyncioTestCase):
    async def test_create_registers_only_and_never_connects_or_runs_remote_commands(self):
        key_id = uuid4()
        db = FakeSession(SimpleNamespace(id=key_id, private_key_path="/tmp/test-key"))
        body = JumphostCreate(
            name="registry-only",
            ip="192.0.2.10",
            ssh_port=22,
            ssh_user="root",
            ssh_key_id=key_id,
        )

        with (
            patch.object(jumphosts.ssh, "connect_and_pin", new=AsyncMock()) as connect,
            patch.object(jumphosts.ssh, "run_command", new=AsyncMock()) as run_command,
        ):
            result = await jumphosts.add_jumphost(body, db, None)

        self.assertEqual(result.status, "offline")
        self.assertIn("Registered only", result.status_message)
        db.add.assert_called_once()
        db.commit.assert_awaited_once()
        connect.assert_not_awaited()
        run_command.assert_not_awaited()

    async def test_delete_removes_only_database_record(self):
        host = SimpleNamespace(id=uuid4())
        db = FakeSession(host)

        with (
            patch.object(jumphosts.ssh, "connect_and_pin", new=AsyncMock()) as connect,
            patch.object(jumphosts.ssh, "run_command", new=AsyncMock()) as run_command,
            patch.object(jumphosts.ssh, "write_file", new=AsyncMock()) as write_file,
        ):
            result = await jumphosts.delete_jumphost(str(host.id), db, None)

        self.assertEqual(result, {"message": "Jumphost deleted"})
        db.delete.assert_awaited_once_with(host)
        db.commit.assert_awaited_once()
        connect.assert_not_awaited()
        run_command.assert_not_awaited()
        write_file.assert_not_awaited()

    async def test_health_check_only_opens_and_closes_ssh_connection(self):
        key_id = uuid4()
        host = SimpleNamespace(
            id=uuid4(),
            ip="192.0.2.20",
            ssh_port=22,
            ssh_user="root",
            ssh_key_id=key_id,
            host_key="ssh-ed25519 AAAATEST",
            status="offline",
            status_message=None,
            last_health_check=None,
        )
        key = SimpleNamespace(private_key_path="/tmp/test-key")
        lookup_db = FakeSession()
        lookup_db.execute = AsyncMock(side_effect=[FakeResult(host), FakeResult(key)])
        update_db = FakeSession(host)
        sessions = iter([lookup_db, update_db])
        conn = SimpleNamespace(close=Mock(), wait_closed=AsyncMock())

        with (
            patch.object(health, "AsyncSessionLocal", side_effect=lambda: AsyncSessionContext(next(sessions))),
            patch.object(health.ssh, "connect_and_pin", new=AsyncMock(return_value=(conn, "ssh-ed25519 AAAATEST"))) as connect,
            patch.object(health.ssh, "run_command", new=AsyncMock()) as run_command,
            patch.object(health.ssh, "write_file", new=AsyncMock()) as write_file,
        ):
            await health.check_jumphost_health(str(host.id))

        connect.assert_awaited_once()
        conn.close.assert_called_once()
        conn.wait_closed.assert_awaited_once()
        run_command.assert_not_awaited()
        write_file.assert_not_awaited()
        self.assertEqual(host.status, "online")
        update_db.commit.assert_awaited_once()

    async def test_legacy_jumphost_deployment_helpers_are_noops(self):
        with (
            patch("app.services.jumphost_provisioner.logger.warning") as provision_log,
            patch("app.services.jumphost_config_pusher.logger.warning") as push_log,
        ):
            await provision_jumphost("legacy-id")
            await push_config_to_jumphost("legacy-id")

        provision_log.assert_called_once()
        push_log.assert_called_once()

    async def test_legacy_worker_mtproxy_jumphost_tasks_do_not_call_deployers(self):
        with (
            patch.object(worker, "provision_jumphost", new=AsyncMock()) as provision,
            patch.object(worker, "push_config_to_jumphost", new=AsyncMock()) as push,
        ):
            await worker.task_install_mtproxy_jumphost({}, "legacy-id")
            await worker.task_uninstall_mtproxy_jumphost({}, "legacy-id")
            await worker.task_install_mtproxy_relay({}, "legacy-id", "server-id")
            await worker.task_uninstall_mtproxy_relay({}, "legacy-id")

        provision.assert_not_awaited()
        push.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
