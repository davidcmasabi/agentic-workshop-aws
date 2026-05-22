"""AgentCore Memory checkpointer — used everywhere (local + deployed).

There is NO MemorySaver fallback. AgentCore short-term Memory is the only
checkpointer, so sessions persist across local restarts, container restarts,
and multi-process deployments — and can always be resumed from the UI.
AGENTCORE_MEMORY_ID is therefore required to run the agent.

Memory name constraint: [a-zA-Z][a-zA-Z0-9_]{0,47} — no hyphens.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


class MemoryNotConfiguredError(RuntimeError):
    """Raised when aws.agentcore_memory_id is required but not set."""


def build_checkpointer(memory_id: str, region: str = "us-east-1") -> Any:
    """Build the AgentCore Memory checkpointer.

    Args:
        memory_id: AgentCore memory resource ID (from user YAML aws.agentcore_memory_id).
        region: AWS region for the memory service.

    Returns:
        An AgentCoreMemorySaver bound to the memory resource.

    Raises:
        MemoryNotConfiguredError: If memory_id is empty.
    """
    if not memory_id:
        raise MemoryNotConfiguredError(
            "aws.agentcore_memory_id is not set in your configs/users/<name>.yaml. "
            "Run `terraform apply` to provision AgentCore Memory, then run "
            "`terraform -chdir=infra/terraform output -raw user_config_yaml` "
            "and paste the printed aws: block into your user YAML file. "
            "Sessions live in AgentCore Memory so they resume in the UI even after a restart."
        )
    return _build_agentcore_saver(memory_id, region)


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
