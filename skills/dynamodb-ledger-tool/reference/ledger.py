"""DynamoDB-backed ledger for agent actions and events.

This module ships two drop-in tools the agent can call:

- ``record_event``  — append a single ledger entry.
- ``query_ledger``  — read entries back, optionally scoped to a session
  and/or filtered by action.

Both tools are picked up automatically by the harness (any function
decorated with ``@tool`` in ``tools/`` is registered at startup).

Configuration
-------------
The ledger reads its settings from the active user's YAML under the
``ledger:`` block (see ``configs/users/example-user.yaml``)::

    ledger:
      enabled: true
      table_name: awsworkshop-ws-ledger-ledger
      ttl_days: 30
      region: us-east-1

When ``enabled`` is false (or the block is missing), the tools become
no-ops that return a clear "ledger disabled" string so the agent can
self-correct.
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3
import yaml
from botocore.exceptions import ClientError
from langchain_core.tools import tool
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[1]
_CONFIG_YAML = _REPO_ROOT / "config.yaml"
_USERS_DIR = _REPO_ROOT / "configs" / "users"

_ALLOWED_ACTIONS = {
    "tool_called",
    "tool_approved",
    "tool_rejected",
    "guardrail_tripped",
    "message_sent",
    "custom",
}


# ---------------------------------------------------------------------------
# Config loading (cached)
# ---------------------------------------------------------------------------


def _load_active_user_yaml() -> dict[str, Any]:
    """Resolve the active user's YAML.

    Returns:
        Parsed YAML dict, or empty dict if anything is missing.
    """
    try:
        harness = yaml.safe_load(_CONFIG_YAML.read_text(encoding="utf-8")) or {}
        user_name = harness.get("active_user", "example-user")
        user_file = _USERS_DIR / f"{user_name}.yaml"
        return yaml.safe_load(user_file.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        return {}
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to load active user config for ledger: %s", exc)
        return {}


def _ledger_settings() -> dict[str, Any]:
    """Resolve ledger settings from the active user's YAML.

    Environment overrides win so the deployed runtime can rely on env
    injection without re-reading YAML inside the container.

    Returns:
        Dict with keys: enabled, table_name, ttl_days, region.
    """
    user_cfg = _load_active_user_yaml()
    block = user_cfg.get("ledger") or {}
    raw = os.environ.get("LEDGER_ENABLED", str(block.get("enabled", False)))
    enabled = raw.lower() == "true"
    table = os.environ.get("LEDGER_TABLE_NAME") or block.get("table_name", "")
    ttl_days = int(os.environ.get("LEDGER_TTL_DAYS", str(block.get("ttl_days", 30))))
    region = os.environ.get("AWS_REGION") or block.get("region", "us-east-1")
    return {"enabled": enabled, "table_name": table, "ttl_days": ttl_days, "region": region}


# ---------------------------------------------------------------------------
# DynamoDB client (lazy, memoised)
# ---------------------------------------------------------------------------


_ddb_table_cache: dict[str, Any] = {}


def _get_table(table_name: str, region: str) -> Any:
    """Return a memoised DynamoDB Table resource for ``table_name``.

    Args:
        table_name: DynamoDB table name.
        region: AWS region.

    Returns:
        A boto3 DynamoDB Table resource.
    """
    key = f"{region}:{table_name}"
    if key not in _ddb_table_cache:
        _ddb_table_cache[key] = boto3.resource("dynamodb", region_name=region).Table(table_name)
    return _ddb_table_cache[key]


# ---------------------------------------------------------------------------
# Schema helpers
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    """Return the current UTC timestamp as ISO-8601."""
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _digest(payload: Any, max_len: int = 500) -> str:
    """Compact, JSON-safe digest of a payload for the ledger.

    Long payloads are truncated with an explicit suffix so consumers
    can tell when a value was trimmed.

    Args:
        payload: Anything JSON-serialisable.
        max_len: Maximum string length before truncation.

    Returns:
        A short string suitable for storing in DynamoDB.
    """
    try:
        text = payload if isinstance(payload, str) else json.dumps(payload, default=str)
    except Exception:  # noqa: BLE001
        text = str(payload)
    return text if len(text) <= max_len else text[:max_len] + f"...<+{len(text) - max_len}>"


def _build_item(
    user_id: str,
    session_id: str,
    action: str,
    tool_name: str,
    request_digest: str,
    response_digest: str,
    trace_id: str,
    ttl_days: int,
) -> dict[str, Any]:
    """Build the DynamoDB item dict for one ledger entry.

    Returns:
        A dict ready for ``Table.put_item(Item=...)``.
    """
    ts = _now_iso()
    suffix = uuid.uuid4().hex[:8]
    return {
        "pk": f"USER#{user_id}",
        "sk": f"SESSION#{session_id}#TS#{ts}#{suffix}",
        "user_id": user_id,
        "session_id": session_id,
        "action": action,
        "tool_name": tool_name,
        "request_digest": request_digest,
        "response_digest": response_digest,
        "trace_id": trace_id,
        "timestamp": ts,
        "expires_at": int(time.time()) + ttl_days * 86400,
    }


# ---------------------------------------------------------------------------
# Tool 1: record_event
# ---------------------------------------------------------------------------


class RecordEventInput(BaseModel):
    """Input schema for the ``record_event`` tool."""

    model_config = {"arbitrary_types_allowed": True}

    session_id: str = Field(description="The current chat/session id to scope the entry under.")
    action: str = Field(
        description=(
            "What happened. One of: tool_called, tool_approved, tool_rejected, "
            "guardrail_tripped, message_sent, custom."
        )
    )
    tool_name: str = Field(default="", description="Tool involved, if any.")
    request: str = Field(default="", description="Request payload to digest and store.")
    response: str = Field(default="", description="Response payload to digest and store.")
    trace_id: str = Field(default="", description="Optional trace id to correlate with traces.")
    user_id: str = Field(default="", description="Override user id; defaults to active user.")


@tool(args_schema=RecordEventInput)
def record_event(
    session_id: str,
    action: str,
    tool_name: str = "",
    request: str = "",
    response: str = "",
    trace_id: str = "",
    user_id: str = "",
) -> str:
    """Append one entry to the DynamoDB ledger for this agent session.

    Use this tool when you want to leave an audit trail of what happened
    in the conversation: a tool you just ran, a guardrail that fired,
    an HITL decision, or a notable message. Returns a short status string
    naming the action that was persisted.

    Args:
        session_id: The current session/thread id.
        action: One of the allowed action labels listed in the schema.
        tool_name: Name of the tool involved, if applicable.
        request: Inbound payload; will be digested before storage.
        response: Outbound payload; will be digested before storage.
        trace_id: Optional trace correlation id.
        user_id: Optional override; defaults to the active workshop user.

    Returns:
        A human-readable confirmation or a clear error string.
    """
    try:
        return _record_event_impl(
            session_id, action, tool_name, request, response, trace_id, user_id
        )
    except Exception as exc:  # noqa: BLE001
        return f"record_event failed: {exc}"


def _record_event_impl(
    session_id: str,
    action: str,
    tool_name: str,
    request: str,
    response: str,
    trace_id: str,
    user_id: str,
) -> str:
    """Internal body of ``record_event`` — kept under 20 lines for clarity."""
    settings = _ledger_settings()
    if not settings["enabled"]:
        return "Ledger is disabled (ledger.enabled=false in user YAML)."
    if not settings["table_name"]:
        return "Ledger table_name is not configured."
    if action not in _ALLOWED_ACTIONS:
        return f"Unknown action '{action}'. Allowed: {sorted(_ALLOWED_ACTIONS)}."
    resolved_user = user_id or _load_active_user_yaml().get("user_name", "unknown")
    item = _build_item(
        resolved_user, session_id, action, tool_name,
        _digest(request), _digest(response), trace_id, settings["ttl_days"],
    )
    _get_table(settings["table_name"], settings["region"]).put_item(Item=item)
    return f"Recorded '{action}' (tool={tool_name or '-'}, session={session_id}) in ledger."


# ---------------------------------------------------------------------------
# Tool 2: query_ledger
# ---------------------------------------------------------------------------


class QueryLedgerInput(BaseModel):
    """Input schema for the ``query_ledger`` tool."""

    session_id: str = Field(
        default="",
        description="Restrict to one session id. Empty = all sessions for the user.",
    )
    action: str = Field(default="", description="Optional action filter (exact match).")
    limit: int = Field(default=20, ge=1, le=200, description="Max entries to return.")
    user_id: str = Field(default="", description="Override user id; defaults to active user.")


@tool(args_schema=QueryLedgerInput)
def query_ledger(
    session_id: str = "",
    action: str = "",
    limit: int = 20,
    user_id: str = "",
) -> str:
    """Read recent ledger entries back out of DynamoDB.

    Use this tool when the user asks what the agent has done recently,
    when they want to review tool calls, or when you need to verify that
    an event was written. Returns a JSON array of matching entries
    (newest first), or a short status string when nothing matches.

    Args:
        session_id: Restrict to one session id; empty returns all sessions.
        action: Optional exact-match action filter.
        limit: Maximum number of entries to return (1-200).
        user_id: Optional override; defaults to the active workshop user.

    Returns:
        JSON string of matching entries or a status message.
    """
    try:
        return _query_ledger_impl(session_id, action, limit, user_id)
    except ClientError as exc:
        return f"query_ledger AWS error: {exc.response.get('Error', {}).get('Code', 'unknown')}"
    except Exception as exc:  # noqa: BLE001
        return f"query_ledger failed: {exc}"


def _query_ledger_impl(session_id: str, action: str, limit: int, user_id: str) -> str:
    """Internal body of ``query_ledger`` — kept short for maintainability."""
    settings = _ledger_settings()
    if not settings["enabled"]:
        return "Ledger is disabled (ledger.enabled=false in user YAML)."
    if not settings["table_name"]:
        return "Ledger table_name is not configured."
    resolved_user = user_id or _load_active_user_yaml().get("user_name", "unknown")
    items = _query_table(settings, resolved_user, session_id, action, limit)
    if not items:
        return "No ledger entries matched."
    return json.dumps(items, default=str)


def _query_table(
    settings: dict[str, Any], user_id: str, session_id: str, action: str, limit: int
) -> list[dict[str, Any]]:
    """Run the DynamoDB Query and return filtered, newest-first entries.

    Args:
        settings: Resolved ledger settings.
        user_id: Resolved workshop user id.
        session_id: Optional session scope.
        action: Optional action filter.
        limit: Max entries.

    Returns:
        List of item dicts.
    """
    table = _get_table(settings["table_name"], settings["region"])
    from boto3.dynamodb.conditions import Attr, Key

    key_cond = Key("pk").eq(f"USER#{user_id}")
    if session_id:
        key_cond = key_cond & Key("sk").begins_with(f"SESSION#{session_id}#")
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": key_cond,
        "ScanIndexForward": False,
        "Limit": limit,
    }
    if action:
        kwargs["FilterExpression"] = Attr("action").eq(action)
    return list(table.query(**kwargs).get("Items", []))
