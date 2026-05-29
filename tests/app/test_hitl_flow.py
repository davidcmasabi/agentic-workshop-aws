"""tests/app/test_hitl_flow.py — AppTest-based HITL approval flow tests.

Validates that clicking Approve/Reject on the HITL widget immediately
resumes the agent and renders the assistant's final answer without
requiring a second chat message.

Run independently:
    uv run python -m pytest tests/app/test_hitl_flow.py -v
"""

from __future__ import annotations

import sys
import types
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO_ROOT / "src"))

# ---------------------------------------------------------------------------
# Mock agent factory
# ---------------------------------------------------------------------------

_HITL_EVENT = {
    "type": "hitl_approval",
    "tool_name": "delete_file",
    "tool_args": {"path": "/tmp/test.txt"},
    "thread_id": "test-thread-001",
    "pending_count": 1,
}

_APPROVE_ANSWER = "DONE-AFTER-APPROVE"
_REJECT_ANSWER = "DONE-AFTER-REJECT"


def _make_mock_agent(resume_answer: str = _APPROVE_ANSWER) -> MagicMock:
    """Build a mock agent whose stream() yields a hitl_approval event.

    Args:
        resume_answer: The string returned by resume_after_hitl.

    Returns:
        Configured MagicMock agent.
    """
    agent = MagicMock()
    agent.stream.return_value = iter([_HITL_EVENT])
    agent.resume_after_hitl.return_value = resume_answer
    agent.list_sessions.return_value = []
    agent.get_tools.return_value = []
    return agent


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _patch_app_for_test(agent: MagicMock) -> dict:
    """Build the patch dictionary to inject mock agent into the app.

    Args:
        agent: Mock agent instance.

    Returns:
        Dict of patch targets to values.
    """
    return {
        "app.streamlit._get_agent": lambda *args, **kwargs: agent,
        "app.streamlit._check_env_ready": lambda: (True, ""),
    }


def _load_app() -> object:
    """Load the Streamlit app via AppTest.

    Returns:
        AppTest instance pointed at app/streamlit.py.
    """
    from streamlit.testing.v1 import AppTest

    app_path = str(_REPO_ROOT / "app" / "streamlit.py")
    return AppTest.from_file(app_path, default_timeout=30)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestHitlApproveFlow:
    """Tests for HITL approve flow completing in a single click."""

    def test_approve_renders_answer_without_second_message(self) -> None:
        """Approve click must show assistant answer with no extra chat message.

        Steps:
            1. Load app with mocked agent.
            2. Submit a user message that triggers a hitl_approval event.
            3. Assert pending_hitl is set and approval widget is present.
            4. Click Approve.
            5. Assert pending_hitl is cleared and answer appears in messages.
        """
        mock_agent = _make_mock_agent(resume_answer=_APPROVE_ANSWER)
        at = _load_app()

        with patch("app.streamlit._get_agent", return_value=mock_agent), patch(
            "app.streamlit._check_env_ready", return_value=(True, "")
        ):
            at.run()

            # Send an initial message to trigger the HITL pause
            at.chat_input[0].set_value("delete the temp file").run()

            # After streaming, pending_hitl should be set
            assert at.session_state["pending_hitl"] is not None, (
                "Expected pending_hitl to be set after hitl_approval event"
            )

            # Find and click the Approve button
            approve_buttons = [b for b in at.button if "Approve" in (b.label or "")]
            assert approve_buttons, "Approve button not found in rendered UI"

            approve_buttons[0].click().run()

            # After clicking Approve — WITHOUT sending another message —
            # pending_hitl must be cleared
            assert at.session_state["pending_hitl"] is None, (
                "pending_hitl should be None after Approve click (no extra message needed)"
            )

            # The approve answer must appear in session messages
            messages = at.session_state["messages"]
            contents = [m["content"] for m in messages]
            assert any(_APPROVE_ANSWER in c for c in contents), (
                f"Expected '{_APPROVE_ANSWER}' in messages after Approve, got: {contents}"
            )

    def test_reject_renders_answer_without_second_message(self) -> None:
        """Reject click must show assistant answer with no extra chat message.

        Steps:
            1. Load app with mocked agent configured with reject answer.
            2. Submit a user message that triggers a hitl_approval event.
            3. Click Reject.
            4. Assert pending_hitl is cleared and reject answer appears.
        """
        mock_agent = _make_mock_agent(resume_answer=_REJECT_ANSWER)
        at = _load_app()

        with patch("app.streamlit._get_agent", return_value=mock_agent), patch(
            "app.streamlit._check_env_ready", return_value=(True, "")
        ):
            at.run()

            at.chat_input[0].set_value("delete the temp file").run()

            assert at.session_state["pending_hitl"] is not None, (
                "Expected pending_hitl to be set after hitl_approval event"
            )

            reject_buttons = [b for b in at.button if "Reject" in (b.label or "")]
            assert reject_buttons, "Reject button not found in rendered UI"

            reject_buttons[0].click().run()

            assert at.session_state["pending_hitl"] is None, (
                "pending_hitl should be None after Reject click (no extra message needed)"
            )

            messages = at.session_state["messages"]
            contents = [m["content"] for m in messages]
            assert any(_REJECT_ANSWER in c for c in contents), (
                f"Expected '{_REJECT_ANSWER}' in messages after Reject, got: {contents}"
            )


class TestHitlDecisionUnit:
    """Unit tests for _handle_hitl_decision as a fallback verification."""

    def test_handle_hitl_decision_approve_appends_and_clears(self) -> None:
        """_handle_hitl_decision must append answer and clear pending_hitl.

        This is a unit test that monkeypatches st.session_state and st.rerun
        to verify the logic without a full Streamlit runtime.
        """
        import importlib

        import streamlit as st

        mock_agent = _make_mock_agent(resume_answer=_APPROVE_ANSWER)

        # Set up fake session state
        st.session_state["pending_hitl"] = _HITL_EVENT
        st.session_state["messages"] = []

        rerun_called = []

        with patch("streamlit.rerun", side_effect=lambda **kw: rerun_called.append(True)):
            import app.streamlit as app_mod

            app_mod._handle_hitl_decision(mock_agent, "test-thread-001", "approve")

        assert st.session_state["pending_hitl"] is None, "pending_hitl must be cleared"
        assert st.session_state["messages"], "messages must have been appended"
        assert _APPROVE_ANSWER in st.session_state["messages"][-1]["content"]
        assert rerun_called, "st.rerun() must have been called"

    def test_handle_hitl_decision_reject_appends_and_clears(self) -> None:
        """_handle_hitl_decision must handle reject decision correctly.

        Verifies pending_hitl is cleared and resume_after_hitl is called
        with decision='reject'.
        """
        import streamlit as st

        mock_agent = _make_mock_agent(resume_answer=_REJECT_ANSWER)

        st.session_state["pending_hitl"] = _HITL_EVENT
        st.session_state["messages"] = []

        rerun_called = []

        with patch("streamlit.rerun", side_effect=lambda **kw: rerun_called.append(True)):
            import app.streamlit as app_mod

            app_mod._handle_hitl_decision(mock_agent, "test-thread-001", "reject")

        mock_agent.resume_after_hitl.assert_called_once_with(
            "test-thread-001", decision="reject"
        )
        assert st.session_state["pending_hitl"] is None
        assert _REJECT_ANSWER in st.session_state["messages"][-1]["content"]
        assert rerun_called


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
