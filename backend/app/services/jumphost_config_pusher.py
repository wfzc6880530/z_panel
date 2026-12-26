"""Legacy Jumphost sing-box config pushing is intentionally disabled."""
import logging

logger = logging.getLogger(__name__)


async def push_config_to_jumphost(jumphost_id: str) -> None:
    logger.warning(
        "Ignored legacy config-push task for Jumphost %s; remote config changes are disabled.",
        jumphost_id,
    )
