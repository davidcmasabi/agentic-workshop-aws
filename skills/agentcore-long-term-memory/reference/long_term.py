"""AgentCore long-term memory: strategy provisioning + recall/remember tools.

Long-term memory works by attaching built-in extraction strategies
(user_preference, semantic, summary) to the existing AgentCore Memory
resource. The strategies asynchronously extract durable records from the
short-term session events that the harness already writes via
AgentCoreMemorySaver. Records live in namespaces keyed by the workshop user
name (the actor_id), so recall works across every session for that user.

The Terraform `aws_bedrockagentcore_memory` resource does not expose
strategies, so they are provisioned at agent start-up via the AgentCore SDK.
Provisioning is idempotent — strategies already present are left untouched.
"""

from __future__ import annotations

import logging
from typing import Any

from langchain_core.tools import tool
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


_BUILTIN_STRATEGIES = {"user_preference", "semantic", "summary"}


class _RecallInput(BaseModel):
    query: str = Field(description="What to search the user's long-term memory for.")


class _RememberInput(BaseModel):
    fact: str = Field(description="A short factual statement to remember about the user.")


def ensure_strategies(
    memory_id: str,
    region: str,
    strategies: list[str],
    namespace_prefix: str,
) -> None:
    """Idempotently attach the requested built-in strategies to a memory.

    Args:
        memory_id: AgentCore memory resource ID.
        region: AWS region.
        strategies: Subset of {user_preference, semantic, summary}.
        namespace_prefix: Namespace root for extracted records.
    """
    requested = _validate_strategies(strategies)
    if not requested:
        return
    client = _memory_client(region)
    existing = _existing_strategy_types(client, memory_id)
    for kind in requested:
        if kind in existing:
            logger.info("long_term: strategy '%s' already present, skipping.", kind)
            continue
        _add_strategy(client, memory_id, kind, namespace_prefix)


def build_long_term_tools(
    memory_id: str,
    region: str,
    actor_id: str,
    namespace_prefix: str,
    top_k: int,
) -> list[Any]:
    """Build the recall_memory and remember tools bound to the user's memory.

    Args:
        memory_id: AgentCore memory resource ID.
        region: AWS region.
        actor_id: Sanitized user/actor ID for record scoping.
        namespace_prefix: Namespace root configured for this user.
        top_k: Max records returned per recall_memory call.

    Returns:
        A list with the two tools.
    """
    namespace_root = namespace_prefix or actor_id

    @tool("recall_memory", args_schema=_RecallInput)
    def recall_memory(query: str) -> str:
        """Search the user's long-term memory for facts saved in past sessions.

        Use this whenever the user refers to something they told you earlier
        ("what did I say my favorite color was?"), or before answering a
        personalised question. Returns up to a few matching memory snippets.
        """
        return _do_recall(memory_id, region, namespace_root, actor_id, query, top_k)

    @tool("remember", args_schema=_RememberInput)
    def remember(fact: str) -> str:
        """Save a short fact about the user to long-term memory.

        Use this when the user shares a stable preference or detail worth
        recalling in future sessions ("I'm vegetarian", "my project is X").
        Do not use for one-off chit-chat.
        """
        return _do_remember(memory_id, region, actor_id, fact)

    return [recall_memory, remember]


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _validate_strategies(strategies: list[str]) -> list[str]:
    out: list[str] = []
    for s in strategies:
        kind = s.strip().lower()
        if kind not in _BUILTIN_STRATEGIES:
            logger.warning("long_term: unknown strategy '%s' (skipped).", s)
            continue
        out.append(kind)
    return out


def _memory_client(region: str) -> Any:
    from bedrock_agentcore.memory import MemoryClient

    try:
        return MemoryClient(region_name=region)
    except TypeError:
        return MemoryClient(region=region)


def _existing_strategy_types(client: Any, memory_id: str) -> set[str]:
    try:
        strategies = client.get_memory_strategies(memory_id=memory_id) or []
    except Exception as exc:
        logger.warning("long_term: get_memory_strategies failed: %s", exc)
        return set()
    found: set[str] = set()
    for s in strategies:
        raw = (s.get("type") or s.get("strategyType") or "").lower().replace("_", "")
        if "userpreference" in raw:
            found.add("user_preference")
        elif "semantic" in raw:
            found.add("semantic")
        elif "summar" in raw:
            found.add("summary")
    return found


def _add_strategy(
    client: Any,
    memory_id: str,
    kind: str,
    namespace_prefix: str,
) -> None:
    name = f"ws_{kind}"
    # Summary strategy is per-session — AgentCore requires {sessionId} in the
    # namespace. User-preference and semantic extract durable, cross-session
    # records and only need {actorId}.
    if kind == "summary":
        namespaces = [f"{namespace_prefix}/{kind}/{{actorId}}/{{sessionId}}"]
    else:
        namespaces = [f"{namespace_prefix}/{kind}/{{actorId}}"]
    try:
        if kind == "user_preference":
            client.add_user_preference_strategy_and_wait(
                memory_id=memory_id, name=name, namespaces=namespaces
            )
        elif kind == "semantic":
            client.add_semantic_strategy_and_wait(
                memory_id=memory_id, name=name, namespaces=namespaces
            )
        elif kind == "summary":
            client.add_summary_strategy_and_wait(
                memory_id=memory_id, name=name, namespaces=namespaces
            )
        logger.info("long_term: attached '%s' strategy (namespace=%s).", kind, namespaces[0])
    except Exception as exc:
        logger.error("long_term: failed to attach '%s' strategy: %s", kind, exc)


def _do_recall(
    memory_id: str,
    region: str,
    namespace_prefix: str,
    actor_id: str,
    query: str,
    top_k: int,
) -> str:
    try:
        client = _memory_client(region)
        records: list[str] = []
        # Only the durable, cross-session strategies are queried here.
        # Summary records are scoped per session (namespace requires {sessionId})
        # and surface via the AgentCoreMemorySaver, not direct recall.
        for kind in ("user_preference", "semantic"):
            namespace = f"{namespace_prefix}/{kind}/{actor_id}"
            try:
                hits = client.retrieve_memories(
                    memory_id=memory_id,
                    namespace=namespace,
                    query=query,
                    top_k=top_k,
                )
            except Exception as exc:
                logger.debug("recall: namespace %s skipped: %s", namespace, exc)
                continue
            records.extend(_format_record(r) for r in (hits or []))
        if not records:
            return "No long-term memories matched."
        return "\n".join(f"- {r}" for r in records[:top_k])
    except Exception as exc:
        return f"recall_memory failed: {exc}"


def _do_remember(memory_id: str, region: str, actor_id: str, fact: str) -> str:
    try:
        client = _memory_client(region)
        session_id = f"longterm-{actor_id}"
        client.create_event(
            memory_id=memory_id,
            actor_id=actor_id,
            session_id=session_id,
            messages=[(fact, "USER")],
        )
        return "Saved to long-term memory."
    except Exception as exc:
        return f"remember failed: {exc}"


def _format_record(record: dict) -> str:
    content = record.get("content") or record.get("text") or record
    if isinstance(content, dict):
        return content.get("text") or str(content)
    return str(content)
