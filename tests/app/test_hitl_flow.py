"""tests/app/test_hitl_flow.py — AppTest-based HITL approval flow tests.

Validates that clicking Approve/Reject on the HITL widget immediately
resumes the agent and renders the assistant's final answer without
requiring a second chat message.

Run independently:
    uv run python -m pytest tests/app/test_hitl_flow.py -v
"""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO_ROOT / "src"))

# ---------------------------------------------------------------------------
# Shared script template used by AppTest
# ---------------------------------------------------------------------------
# The script is executed inside AppTest's sandboxed runner, so all patching
# must happen *inside* the script string rather than in the outer test
# process. We replace app_mod._get_agent and _check_env_ready before
# calling app_mod.main() so the cached factory never fires.

_HITL_EVENT = {
    "type": "hitl_approval",
    "tool_name": "delete_file",
    "tool_args": {"path": "/tmp/test.txt"},
    "thread_id": "test-thread-001",
    "pending_count": 1,
}

_APPROVE_ANSWER = "DONE-AFTER-APPROVE"
_REJECT_ANSWER = "DONE-AFTER-REJECT"


def _make_app_script(resume_answer: str) -> str:
    """Build the AppTest script string with an embedded mock agent.

    The script replaces ``app_mod._get_agent`` and ``_check_env_ready``
    before calling ``main()`` so no AWS/LLM calls are made.

    Args:
        resume_answer: String returned by ``mock_agent.resume_after_hitl``.

    Returns:
        Python source string suitable for ``AppTest.from_string``.
    """
    repo_root = str(_REPO_ROOT).replace("\\", "/")
    hitl_event_repr = repr(_HITL_EVENT)
    return textwrap.dedent(f"""
        import sys, logging
        from pathlib import Path
        from unittest.mock import MagicMock

        logging.disable(logging.CRITICAL)
        _REPO_ROOT = Path("{repo_root}")
        sys.path.insert(0, str(_REPO_ROOT / "src"))

        import streamlit as st
        import app.streamlit as app_mod

        HITL_EVENT = {hitl_event_repr}

        mock_agent = MagicMock()
        mock_agent.stream.return_value = iter([HITL_EVENT])
        mock_agent.resume_after_hitl.return_value = {resume_answer!r}
        mock_agent.list_sessions.return_value = []
        mock_agent.registry.return_value = {{"tools": [], "mcps": [], "skills": []}}

        app_mod._get_agent = lambda *a, **kw: mock_agent
        app_mod._check_env_ready = lambda: (True, "")
        app_mod.main()
    """)


def _load_app(resume_answer: str) -> object:
    """Load the Streamlit app via AppTest with the given mock answer.

    Args:
        resume_answer: String that mock_agent.resume_after_hitl returns.

    Returns:
        AppTest instance ready to run.
    """
    from streamlit.testing.v1 import AppTest

    script = _make_app_script(resume_answer)
    return AppTest.from_string(script, default_timeout=30)


# ---------------------------------------------------------------------------
# AppTest-based integration tests
# ---------------------------------------------------------------------------


class TestHitlApproveFlow:
    """AppTest-based tests for the HITL approve/reject flow.

    Each test verifies that a single button click is sufficient to resume
    the agent and render the assistant's answer — no extra chat message
    required.
    """

    def test_approve_shows_hitl_widget_immediately(self) -> None:
        """Sending a message that triggers HITL must show the approval widget.

        The approval widget must appear in the SAME interaction (chat input
        submit), not only after a second user interaction.
        """
        at = _load_app(_APPROVE_ANSWER)
        at.run()

        at.chat_input[0].set_value("delete the temp file").run()

        assert at.session_state["pending_hitl"] is not None, (
            "pending_hitl must be set after a hitl_approval event"
        )
        approve_buttons = [b for b in at.button if "Approve" in b.label]
        assert approve_buttons, "Approve button must be visible in the same run that triggers HITL"
        assert len(at.warning) >= 1, (
            "HITL warning banner must be shown alongside the approval buttons"
        )

    def test_approve_completes_without_second_message(self) -> None:
        """Clicking Approve must resume the agent without a second chat message.

        Asserts:
            - pending_hitl is cleared after the click.
            - The approve answer appears in session messages.
            - No extra chat interaction is needed.
        """
        at = _load_app(_APPROVE_ANSWER)
        at.run()

        at.chat_input[0].set_value("delete the temp file").run()

        assert at.session_state["pending_hitl"] is not None
        approve_btn = next(b for b in at.button if "Approve" in b.label)

        # Single click — no second chat message sent
        approve_btn.click().run()

        assert at.session_state["pending_hitl"] is None, (
            "pending_hitl must be cleared after Approve click"
        )
        messages = at.session_state["messages"]
        contents = [m["content"] for m in messages]
        assert any(_APPROVE_ANSWER in c for c in contents), (
            f"'{_APPROVE_ANSWER}' must appear in messages after Approve; got: {contents}"
        )
        assert len(at.warning) == 0, "HITL warning must disappear after the decision is resolved"

    def test_reject_completes_without_second_message(self) -> None:
        """Clicking Reject must resume the agent without a second chat message.

        Asserts:
            - pending_hitl is cleared after the click.
            - The reject answer appears in session messages.
        """
        at = _load_app(_REJECT_ANSWER)
        at.run()

        at.chat_input[0].set_value("delete the temp file").run()

        assert at.session_state["pending_hitl"] is not None
        reject_btn = next(b for b in at.button if "Reject" in b.label)

        # Single click — no second chat message sent
        reject_btn.click().run()

        assert at.session_state["pending_hitl"] is None, (
            "pending_hitl must be cleared after Reject click"
        )
        messages = at.session_state["messages"]
        contents = [m["content"] for m in messages]
        assert any(_REJECT_ANSWER in c for c in contents), (
            f"'{_REJECT_ANSWER}' must appear in messages after Reject; got: {contents}"
        )


# ---------------------------------------------------------------------------
# Unit tests for _handle_hitl_decision
# ---------------------------------------------------------------------------


class TestHitlDecisionUnit:
    """Unit tests for _handle_hitl_decision.

    These tests monkeypatch ``st.session_state`` and ``st.rerun`` to verify
    the decision-handling logic in isolation.
    """

    def _build_mock_agent(self, resume_answer: str) -> MagicMock:
        """Build a minimal mock agent for unit tests.

        Args:
            resume_answer: Value returned by resume_after_hitl.

        Returns:
            Configured MagicMock agent.
        """
        agent = MagicMock()
        agent.resume_after_hitl.return_value = resume_answer
        return agent

    def test_approve_clears_pending_hitl(self) -> None:
        """_handle_hitl_decision must set pending_hitl to None on approve."""
        import streamlit as st

        mock_agent = self._build_mock_agent(_APPROVE_ANSWER)
        st.session_state["pending_hitl"] = _HITL_EVENT
        st.session_state["messages"] = []

        with patch("streamlit.rerun", side_effect=lambda **kw: None):
            import app.streamlit as app_mod

            app_mod._handle_hitl_decision(mock_agent, "test-thread-001", "approve")

        assert st.session_state["pending_hitl"] is None

    def test_approve_appends_answer_to_messages(self) -> None:
        """_handle_hitl_decision must append resume_after_hitl answer to messages."""
        import streamlit as st

        mock_agent = self._build_mock_agent(_APPROVE_ANSWER)
        st.session_state["pending_hitl"] = _HITL_EVENT
        st.session_state["messages"] = []

        with patch("streamlit.rerun", side_effect=lambda **kw: None):
            import app.streamlit as app_mod

            app_mod._handle_hitl_decision(mock_agent, "test-thread-001", "approve")

        assert st.session_state["messages"]
        assert _APPROVE_ANSWER in st.session_state["messages"][-1]["content"]

    def test_approve_calls_st_rerun(self) -> None:
        """_handle_hitl_decision must call st.rerun() to re-render the chat."""
        import streamlit as st

        mock_agent = self._build_mock_agent(_APPROVE_ANSWER)
        st.session_state["pending_hitl"] = _HITL_EVENT
        st.session_state["messages"] = []

        rerun_calls: list[bool] = []

        with patch("streamlit.rerun", side_effect=lambda **kw: rerun_calls.append(True)):
            import app.streamlit as app_mod

            app_mod._handle_hitl_decision(mock_agent, "test-thread-001", "approve")

        assert rerun_calls, "st.rerun() must be called so the new message renders"

    def test_reject_calls_resume_with_reject_decision(self) -> None:
        """_handle_hitl_decision must pass decision='reject' to resume_after_hitl."""
        import streamlit as st

        mock_agent = self._build_mock_agent(_REJECT_ANSWER)
        st.session_state["pending_hitl"] = _HITL_EVENT
        st.session_state["messages"] = []

        with patch("streamlit.rerun", side_effect=lambda **kw: None):
            import app.streamlit as app_mod

            app_mod._handle_hitl_decision(mock_agent, "test-thread-001", "reject")

        mock_agent.resume_after_hitl.assert_called_once_with("test-thread-001", decision="reject")
        assert _REJECT_ANSWER in st.session_state["messages"][-1]["content"]

    def test_error_in_resume_is_caught_and_rerun_still_called(self) -> None:
        """st.rerun() must be called even when resume_after_hitl raises."""
        import streamlit as st

        mock_agent = MagicMock()
        mock_agent.resume_after_hitl.side_effect = RuntimeError("LLM offline")
        st.session_state["pending_hitl"] = _HITL_EVENT
        st.session_state["messages"] = []

        rerun_calls: list[bool] = []

        with patch("streamlit.rerun", side_effect=lambda **kw: rerun_calls.append(True)):
            import app.streamlit as app_mod

            app_mod._handle_hitl_decision(mock_agent, "test-thread-001", "approve")

        assert rerun_calls, "st.rerun() must still fire after an error"
        assert st.session_state["messages"]
        assert "Could not resume" in st.session_state["messages"][-1]["content"]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
