"""Legacy Jumphost provisioning is intentionally disabled.

Jumphost registration must never install, stop, restart, or reconfigure remote services.
"""
import logging

logger = logging.getLogger(__name__)


async def provision_jumphost(jumphost_id: str) -> None:
    logger.warning(
        "Ignored legacy provisioning task for Jumphost %s; remote provisioning is disabled.",
        jumphost_id,
    )
