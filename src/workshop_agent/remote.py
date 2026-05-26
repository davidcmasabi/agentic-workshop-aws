"""Remote agent adapter — invokes a deployed AgentCore Runtime.

Mirrors the subset of the WorkshopAgent API that the Streamlit UI uses:
  - stream(message, thread_id) -> generator of typed events
  - invoke(message, thread_id) -> str
  - list_sessions() -> list
  - get_history(thread_id) -> list
  - registry() -> dict
  - resume_after_hitl(...) -> str  (no-op for remote; HITL not bridged)

This lets the UI swap between "local in-process agent" and "deployed runtime"
behind one interface.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Generator
from typing import Any

from workshop_agent.config.loader import (
    load_active_user_config,
    load_harness_config,
)
from workshop_agent.core.runtime import sanitize_id
from workshop_agent.memory.agentcore_memory import (
    get_session_history,
    list_sessions,
)

logger = logging.getLogger(__name__)


class RemoteWorkshopAgent:
    """Thin adapter that calls a deployed AgentCore Runtime via boto3."""

    def __init__(self, user_config: Any, harness_config: Any) -> None:
        self._user = user_config
        self._harness = harness_config
        self._client: Any = None

    @classmethod
    def from_env(cls) -> RemoteWorkshopAgent:
        harness = load_harness_config()
        user = load_active_user_config(harness)
        if not user.aws.runtime_arn:
            raise RuntimeError(
                "aws.runtime_arn is empty in your user config — deploy first with "
                "scripts/deploy.sh, then refresh with bootstrap_user.py --skip-apply."
            )
        return cls(user, harness)

    def _get_client(self) -> Any:
        if self._client is None:
            import boto3

            self._client = boto3.client(
                "bedrock-agentcore",
                region_name=self._harness.aws.region,
            )
        return self._client

    def stream(
        self,
        message: str,
        thread_id: str = "default",
    ) -> Generator[dict, None, None]:
        try:
            answer = self.invoke(message, thread_id=thread_id)
            yield {"type": "final_answer", "content": answer}
        except Exception as exc:
            yield {"type": "error", "message": str(exc)}

    def invoke(self, message: str, thread_id: str = "default") -> str:
        actor_id = sanitize_id(self._user.user_name)
        payload = json.dumps(
            {"prompt": message, "thread_id": sanitize_id(thread_id), "actor_id": actor_id}
        ).encode("utf-8")

        client = self._get_client()
        resp = client.invoke_agent_runtime(
            agentRuntimeArn=self._user.aws.runtime_arn,
            runtimeSessionId=sanitize_id(thread_id),
            payload=payload,
        )
        body = resp.get("response") or resp.get("body")
        text = _decode_runtime_body(body)
        return _extract_response_text(text)

    def list_sessions(self) -> list[dict]:
        return list_sessions(
            self._user.aws.agentcore_memory_id,
            self._harness.aws.region,
            actor_id=sanitize_id(self._user.user_name),
        )

    def get_history(self, thread_id: str) -> list[dict]:
        return get_session_history(
            self._user.aws.agentcore_memory_id,
            thread_id,
            self._harness.aws.region,
            actor_id=sanitize_id(self._user.user_name),
        )

    def registry(self) -> dict:
        # Remote runtime registry mirrors the deployed image; we surface the
        # configured names only so the UI can render something useful.
        return {
            "tools": [],
            "mcps": list(self._user.mcp_servers),
            "skills": [],
        }

    def resume_after_hitl(
        self,
        thread_id: str,
        decision: str = "approve",
        edited_args: dict | None = None,
    ) -> str:
        return (
            "HITL approval is not bridged through the remote runtime in this "
            "workshop scaffold. Use the local mode for HITL flows."
        )


def _decode_runtime_body(body: Any) -> str:
    """Read the response body returned by InvokeAgentRuntime.

    Args:
        body: A StreamingBody, bytes, or str.

    Returns:
        Body content as text.
    """
    if body is None:
        return ""
    if isinstance(body, bytes):
        return body.decode("utf-8", errors="replace")
    if isinstance(body, str):
        return body
    if hasattr(body, "read"):
        data = body.read()
        if isinstance(data, bytes):
            return data.decode("utf-8", errors="replace")
        return str(data)
    return str(body)


def _extract_response_text(raw: str) -> str:
    """Pull the assistant text out of the runtime handler's JSON envelope."""
    if not raw:
        return ""
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return raw
    if isinstance(parsed, dict):
        return str(parsed.get("response") or parsed.get("output") or parsed)
    return str(parsed)
