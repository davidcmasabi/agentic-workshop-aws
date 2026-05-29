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

from botocore.exceptions import ClientError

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
            "Run the one-shot bootstrap to provision AgentCore Memory and patch your user YAML:\n"
            "  uv run python scripts/bootstrap_user.py <your-name>\n"
            "If you already ran terraform apply, refresh with:\n"
            "  uv run python scripts/bootstrap_user.py <your-name> --skip-apply\n"
            "Sessions live in AgentCore Memory so they resume in the UI even after a restart."
        )
    return _build_agentcore_saver(memory_id, region)


def _build_agentcore_saver(memory_id: str, region: str) -> Any:
    """Build AgentCoreMemorySaver with a 50-conn pool so parallel evals + UI
    streams don't spam ``Connection pool is full, discarding connection`` warnings.

    Why this hack: AgentCoreEventClient hardcodes ``config=Config(retries=...)``
    in its own ``__init__`` (see langgraph_checkpoint_aws/agentcore/helpers.py).
    You can't override via kwargs without a "got multiple values for 'config'"
    error, so we let it build the default client and then swap in a pool-sized
    one on the proxy's internal ``_client`` slot.

    Args:
        memory_id: AgentCore memory resource ID.
        region: AWS region.

    Returns:
        AgentCoreMemorySaver instance with pool size 50.
    """
    import boto3
    from botocore.config import Config
    from langgraph_checkpoint_aws import AgentCoreMemorySaver

    logger.info("Using AgentCoreMemorySaver: memory_id=%s region=%s", memory_id, region)
    saver = AgentCoreMemorySaver(memory_id=memory_id, region_name=region)
    try:
        pool_client = boto3.client(
            "bedrock-agentcore",
            region_name=region,
            config=Config(
                max_pool_connections=50,
                retries={"max_attempts": 5, "mode": "standard"},
            ),
        )
        # The chain is: saver.checkpoint_event_client -> .client (retry proxy)
        # -> ._client (raw boto3). The raw client is the one with the pool.
        saver.checkpoint_event_client.client._client = pool_client
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not swap saver client pool size: %s", exc)
    return saver


def _memory_client(region: str) -> Any:
    """Build a MemoryClient. AgentCore SDK changed the kw arg name across versions.

    Also bumps the underlying boto3 client connection pool to 50 to avoid
    ``Connection pool is full`` warnings during parallel evals / paginated reads.
    """
    import boto3
    from bedrock_agentcore.memory import MemoryClient
    from botocore.config import Config

    try:
        client = MemoryClient(region_name=region)
    except TypeError:
        client = MemoryClient(region=region)

    pool_config = Config(max_pool_connections=50, user_agent_extra="workshop-agent")
    session = boto3.Session()
    try:
        client.gmdp_client = session.client(
            "bedrock-agentcore", region_name=region, config=pool_config
        )
        client.gmcp_client = session.client(
            "bedrock-agentcore-control", region_name=region, config=pool_config
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not override MemoryClient pool size: %s", exc)
    return client


def list_sessions(
    memory_id: str,
    region: str = "us-east-1",
    actor_id: str = "",
) -> list[dict]:
    """List sessions for an actor from AgentCore memory.

    Falls back to empty list when memory_id is not set or client unavailable.

    Args:
        memory_id: AgentCore memory resource ID.
        region: AWS region.
        actor_id: Required by AgentCore — sessions are scoped per actor.

    Returns:
        List of session dicts with at least a 'session_id' key.
    """
    if not memory_id:
        logger.debug("list_sessions: no memory_id configured.")
        return []
    if not actor_id:
        logger.debug("list_sessions: no actor_id; returning empty.")
        return []
    try:
        client = _memory_client(region)
        response = client.list_sessions(memory_id=memory_id, actor_id=actor_id)
        return _normalize_session_list(response)
    except ClientError as exc:
        if _is_actor_not_found(exc):
            logger.debug("No sessions yet for actor %s (not created until first event)", actor_id)
            return []
        logger.error("list_sessions failed: %s", exc)
        return []
    except Exception as exc:
        logger.error("list_sessions failed: %s", exc)
        return []


def _is_actor_not_found(exc: ClientError) -> bool:
    """Return True when a ClientError signals an unknown actor (fresh user).

    AgentCore raises ResourceNotFoundException with a message containing
    "Actor" and "not found" before the actor's first event is written.

    Args:
        exc: A botocore ClientError to inspect.

    Returns:
        True if the error represents a missing actor, False otherwise.
    """
    code = exc.response.get("Error", {}).get("Code", "")
    message = exc.response.get("Error", {}).get("Message", "")
    return code == "ResourceNotFoundException" and (
        "Actor" in message or "not found" in message.lower()
    )


def _normalize_session_list(response: object) -> list[dict]:
    """Unwrap the various shapes ``list_sessions`` may return.

    The boto3 client returns ``{"sessionSummaries": [...], "ResponseMetadata":
    {...}}``; some SDK wrappers return the list directly, and older versions
    yielded plain id strings.
    """
    if response is None:
        return []
    if isinstance(response, dict):
        summaries = response.get("sessionSummaries") or response.get("sessions") or []
        return list(summaries)
    if isinstance(response, list):
        return response
    return list(response)


def get_session_history(
    memory_id: str,
    thread_id: str,
    region: str = "us-east-1",
    actor_id: str = "",
) -> list[dict]:
    """Retrieve event history for a session from AgentCore memory.

    Args:
        memory_id: AgentCore memory resource ID.
        thread_id: Session / thread identifier.
        region: AWS region.
        actor_id: Required by AgentCore — events are scoped per actor.

    Returns:
        List of event dicts for the session.
    """
    if not memory_id or not actor_id:
        return []
    try:
        client = _memory_client(region)
        response = client.list_events(
            memory_id=memory_id,
            session_id=thread_id,
            actor_id=actor_id,
        )
        return _normalize_event_list(response)
    except ClientError as exc:
        if _is_actor_not_found(exc):
            logger.debug("No sessions yet for actor %s (not created until first event)", actor_id)
            return []
        logger.error("get_session_history failed: %s", exc)
        return []
    except Exception as exc:
        logger.error("get_session_history failed: %s", exc)
        return []


def _normalize_event_list(response: object) -> list[dict]:
    """Unwrap the various shapes ``list_events`` may return.

    The boto3 client returns
    ``{"events"/"eventSummaries": [...], "ResponseMetadata": {...}}``; some
    SDK wrappers return the list directly.
    """
    if response is None:
        return []
    if isinstance(response, dict):
        events = (
            response.get("events") or response.get("eventSummaries") or response.get("Events") or []
        )
        return list(events)
    if isinstance(response, list):
        return response
    return list(response)
