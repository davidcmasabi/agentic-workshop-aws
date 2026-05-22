"""AgentCore Memory checkpointer — used everywhere (local + deployed).

NO MemorySaver in production. Sessions persist across local restarts, container
restarts, and multi-process deployments when AGENTCORE_MEMORY_ID is set.

The check is on AGENTCORE_MEMORY_ID specifically — NOT on
AWS_CONTAINER_CREDENTIALS_RELATIVE_URI which is present in ALL containers,
even those without memory provisioned.

Memory name constraint: [a-zA-Z][a-zA-Z0-9_]{0,47} — no hyphens.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def build_checkpointer(memory_id: str, region: str = "us-east-1") -> Any:
    """Build an AgentCoreMemorySaver if memory_id is set, else MemorySaver.

    Args:
        memory_id: AgentCore memory resource ID (from AGENTCORE_MEMORY_ID env var).
        region: AWS region for the memory service.

    Returns:
        AgentCoreMemorySaver in production, MemorySaver for local dev.
    """
    if memory_id:
        return _build_agentcore_saver(memory_id, region)
    return _build_local_saver()


def _build_agentcore_saver(memory_id: str, region: str) -> Any:
    """Build and return AgentCoreMemorySaver.

    Args:
        memory_id: AgentCore memory resource ID.
        region: AWS region.

    Returns:
        AgentCoreMemorySaver instance.
    """
    from langgraph_checkpoint_aws import AgentCoreMemorySaver

    logger.info("Using AgentCoreMemorySaver: memory_id=%s region=%s", memory_id, region)
    return AgentCoreMemorySaver(memory_id=memory_id, region_name=region)


def _build_local_saver() -> Any:
    """Build and return MemorySaver for local development.

    Returns:
        MemorySaver instance.
    """
    from langgraph.checkpoint.memory import MemorySaver

    logger.warning(
        "AGENTCORE_MEMORY_ID is not set — using in-process MemorySaver. "
        "Sessions will NOT persist across restarts. "
        "Set AGENTCORE_MEMORY_ID after running terraform apply."
    )
    return MemorySaver()


def list_sessions(memory_id: str, region: str = "us-east-1") -> list[dict]:
    """List sessions from AgentCore memory via MemoryClient.

    Falls back to empty list when memory_id is not set or client unavailable.

    Args:
        memory_id: AgentCore memory resource ID.
        region: AWS region.

    Returns:
        List of session dicts with at least a 'session_id' key.
    """
    if not memory_id:
        logger.debug("list_sessions: no memory_id configured.")
        return []
    try:
        from bedrock_agentcore.memory import MemoryClient

        client = MemoryClient(region_name=region)
        sessions = client.list_sessions(memory_id=memory_id)
        return sessions if isinstance(sessions, list) else []
    except Exception as exc:
        logger.error("list_sessions failed: %s", exc)
        return []


def get_session_history(
    memory_id: str,
    thread_id: str,
    region: str = "us-east-1",
) -> list[dict]:
    """Retrieve event history for a session from AgentCore memory.

    Args:
        memory_id: AgentCore memory resource ID.
        thread_id: Session / thread identifier.
        region: AWS region.

    Returns:
        List of event dicts for the session.
    """
    if not memory_id:
        return []
    try:
        from bedrock_agentcore.memory import MemoryClient

        client = MemoryClient(region_name=region)
        events = client.list_events(memory_id=memory_id, session_id=thread_id)
        return events if isinstance(events, list) else []
    except Exception as exc:
        logger.error("get_session_history failed: %s", exc)
        return []
