"""tests/app/test_session_sidebar.py — Session sidebar routing and preview tests.

Validates three things:
1. The sidebar calls list_sessions()/get_history() on the CURRENTLY selected
   agent object in both local and remote modes — not on a hard-coded local agent.
2. Each session button label shows the first-user-message preview (truncated),
   not just the timestamp.
3. Empty/blank get_history() results are not cached permanently so the next
   render retries.

Run independently:
    uv run python -m pytest tests/app/test_session_sidebar.py -v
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
# Helpers shared by AppTest-based tests
# ---------------------------------------------------------------------------

_SESSION_ID = "session-abc123"
_SESSION_CREATED = "2026-05-29T11:00:00Z"
_FIRST_USER_MSG = "How do I configure the agent?"
_FIRST_USER_MSG_TRUNCATED = _FIRST_USER_MSG[:48]

_FAKE_SESSIONS = [
    {"session_id": _SESSION_ID, "createdAt": _SESSION_CREATED},
]
_FAKE_HISTORY = [
    {"role": "user", "content": _FIRST_USER_MSG},
    {"role": "assistant", "content": "You edit config.yaml."},
]


def _make_sidebar_script(mode: str, sessions: list, history: list) -> str:
    """Build an AppTest script string that renders the sidebar with a mock agent.

    Args:
        mode: "local" or "remote" — sets st.session_state.selected_mode.
        sessions: Return value for mock_agent.list_sessions().
        history: Return value for mock_agent.get_history().

    Returns:
        Python source string for AppTest.from_string.
    """
    repo_root = str(_REPO_ROOT).replace("\\", "/")
    sessions_repr = repr(sessions)
    history_repr = repr(history)
    return textwrap.dedent(f"""
        import sys, logging
        from pathlib import Path
        from unittest.mock import MagicMock

        logging.disable(logging.CRITICAL)
        _REPO_ROOT = Path("{repo_root}")
        sys.path.insert(0, str(_REPO_ROOT / "src"))

        import streamlit as st
        import app.streamlit as app_mod

        mock_agent = MagicMock()
        mock_agent.list_sessions.return_value = {sessions_repr}
        mock_agent.get_history.return_value = {history_repr}
        mock_agent.registry.return_value = {{"tools": [], "mcps": [], "skills": []}}
        mock_agent.stream.return_value = iter([])
        mock_agent.resume_after_hitl.return_value = ""

        app_mod._get_agent = lambda *a, **kw: mock_agent
        app_mod._check_env_ready = lambda: (True, "")

        st.session_state["selected_mode"] = {mode!r}
        st.session_state["selected_model"] = "haiku"

        app_mod.main()
    """)


def _load_sidebar_app(mode: str, sessions: list, history: list) -> object:
    """Load AppTest for the sidebar with given mode and mock data.

    Args:
        mode: Execution mode string.
        sessions: Sessions returned by mock list_sessions.
        history: History returned by mock get_history.

    Returns:
        AppTest instance ready to run.
    """
    from streamlit.testing.v1 import AppTest

    script = _make_sidebar_script(mode, sessions, history)
    return AppTest.from_string(script, default_timeout=30)


# ---------------------------------------------------------------------------
# AppTest-based integration tests for sidebar session routing
# ---------------------------------------------------------------------------


class TestSidebarSessionRouting:
    """Verify the sidebar calls the passed-in agent (not a newly created one).

    Both local and remote agent mocks expose list_sessions()/get_history();
    the sidebar must use whichever object _get_agent returned.
    """

    def test_local_mode_renders_sessions(self) -> None:
        """Sidebar renders the session list in local mode."""
        at = _load_sidebar_app("local", _FAKE_SESSIONS, _FAKE_HISTORY)
        at.run()

        all_labels = [b.label for b in at.button]
        assert any(_SESSION_ID in label or "2026-05-29" in label for label in all_labels), (
            f"Expected a session button with id or date; buttons: {all_labels}"
        )

    def test_remote_mode_renders_sessions(self) -> None:
        """Sidebar renders the session list in remote mode.

        Previously broken: the sidebar would either skip list_sessions()
        in remote mode or call it on a newly constructed local agent instead
        of the RemoteWorkshopAgent passed in.
        """
        at = _load_sidebar_app("remote", _FAKE_SESSIONS, _FAKE_HISTORY)
        at.run()

        all_labels = [b.label for b in at.button]
        assert any(_SESSION_ID in label or "2026-05-29" in label for label in all_labels), (
            f"Session button missing in remote mode; buttons: {all_labels}"
        )

    def test_local_mode_shows_preview_in_label(self) -> None:
        """Session button shows the first-user-message preview in local mode."""
        at = _load_sidebar_app("local", _FAKE_SESSIONS, _FAKE_HISTORY)
        at.run()

        all_labels = [b.label for b in at.button]
        preview_visible = any(_FIRST_USER_MSG_TRUNCATED[:20] in label for label in all_labels)
        assert preview_visible, f"First-user-message preview not found in buttons: {all_labels}"

    def test_remote_mode_shows_preview_in_label(self) -> None:
        """Session button shows the first-user-message preview in remote mode."""
        at = _load_sidebar_app("remote", _FAKE_SESSIONS, _FAKE_HISTORY)
        at.run()

        all_labels = [b.label for b in at.button]
        preview_visible = any(_FIRST_USER_MSG_TRUNCATED[:20] in label for label in all_labels)
        assert preview_visible, (
            f"First-user-message preview missing in remote mode; buttons: {all_labels}"
        )

    def test_empty_history_falls_back_to_timestamp(self) -> None:
        """When get_history returns empty, label shows only the timestamp."""
        at = _load_sidebar_app("local", _FAKE_SESSIONS, [])
        at.run()

        all_labels = [b.label for b in at.button]
        timestamp_visible = any("2026-05-29" in label for label in all_labels)
        assert timestamp_visible, (
            f"Timestamp fallback not found when history empty; buttons: {all_labels}"
        )
        no_preview = all(_FIRST_USER_MSG[:10] not in label for label in all_labels)
        assert no_preview, f"Preview must not appear when history is empty; buttons: {all_labels}"


# ---------------------------------------------------------------------------
# Unit tests for _format_session_label (preview truncation helper)
# ---------------------------------------------------------------------------


class TestFormatSessionLabel:
    """Unit tests for the label-formatting helper."""

    def _label(self, session_id: str, created: str | None, preview: str = "") -> str:
        import app.streamlit as app_mod

        return app_mod._format_session_label(session_id, created, preview)

    def test_preview_truncated_to_48_chars(self) -> None:
        """Long preview text is truncated at 48 characters with ellipsis."""
        long_msg = "a" * 60
        label = self._label("sess-1", "2026-05-29T11:00:00Z", long_msg)
        assert "a" * 48 + "..." in label

    def test_short_preview_not_truncated(self) -> None:
        """Short preview text is shown in full without ellipsis."""
        short_msg = "Short message"
        label = self._label("sess-1", "2026-05-29T11:00:00Z", short_msg)
        assert short_msg in label
        assert "..." not in label

    def test_empty_preview_shows_only_timestamp(self) -> None:
        """Empty preview shows only the formatted timestamp (date always preserved)."""
        label = self._label("sess-1", "2026-05-29T11:00:00Z", "")
        # Only assert on the date portion — time shown is local-tz-converted.
        assert "2026-05-29" in label
        assert "\n" not in label

    def test_none_created_falls_back_to_session_id(self) -> None:
        """When created is None, the session_id is used as the header."""
        label = self._label("sess-id-abcde", None, "")
        assert "sess-id-abcde" in label

    def test_label_with_both_timestamp_and_preview(self) -> None:
        """Label with both timestamp and preview has newline separator."""
        label = self._label("sess-1", "2026-05-29T11:00:00Z", "Hello agent")
        # Only assert on the date portion — time shown is local-tz-converted.
        assert "2026-05-29" in label
        assert "Hello agent" in label
        assert "\n" in label


# ---------------------------------------------------------------------------
# Unit tests for _ensure_session_previews (caching + retry logic)
# ---------------------------------------------------------------------------


class TestEnsureSessionPreviews:
    """Unit tests for the preview-fetching and caching helper."""

    def _run(
        self,
        agent: object,
        session_ids: list[str],
        mode: str = "local",
        existing_cache: dict | None = None,
    ) -> dict[str, str]:
        """Invoke _ensure_session_previews with a minimal session_state mock.

        Args:
            agent: Mock agent with get_history.
            session_ids: Session IDs to fetch previews for.
            mode: Simulated selected_mode.
            existing_cache: Pre-populated cache dict (simulates prior calls).

        Returns:
            Preview cache dict.
        """
        import app.streamlit as app_mod

        cache_key = f"session_previews_{mode}"
        fake_state: dict = {"selected_mode": mode, cache_key: existing_cache or {}}

        with patch("streamlit.session_state", fake_state):
            result = app_mod._ensure_session_previews(agent, session_ids)

        return result

    def test_fetches_first_user_message(self) -> None:
        """Preview is the first user-role message content."""
        agent = MagicMock()
        agent.get_history.return_value = _FAKE_HISTORY
        result = self._run(agent, [_SESSION_ID])
        assert result.get(_SESSION_ID) == _FIRST_USER_MSG

    def test_empty_history_not_cached(self) -> None:
        """Empty get_history result does NOT populate the cache (allows retry)."""
        agent = MagicMock()
        agent.get_history.return_value = []
        result = self._run(agent, [_SESSION_ID])
        assert _SESSION_ID not in result, "Empty history must not be cached"

    def test_exception_in_get_history_not_cached(self) -> None:
        """get_history exception does NOT populate the cache (allows retry)."""
        agent = MagicMock()
        agent.get_history.side_effect = RuntimeError("Network error")
        result = self._run(agent, [_SESSION_ID])
        assert _SESSION_ID not in result, "Exceptions must not be cached"

    def test_already_cached_session_not_refetched(self) -> None:
        """Cached previews are returned without calling get_history again."""
        agent = MagicMock()
        prior_cache = {_SESSION_ID: "Cached preview text"}
        result = self._run(agent, [_SESSION_ID], existing_cache=prior_cache)
        agent.get_history.assert_not_called()
        assert result[_SESSION_ID] == "Cached preview text"

    def test_cache_scoped_by_mode(self) -> None:
        """Local and remote modes use separate cache namespaces."""
        agent = MagicMock()
        agent.get_history.return_value = _FAKE_HISTORY

        local_result = self._run(agent, [_SESSION_ID], mode="local")
        remote_result = self._run(agent, [_SESSION_ID], mode="remote")

        assert local_result.get(_SESSION_ID) == _FIRST_USER_MSG
        assert remote_result.get(_SESSION_ID) == _FIRST_USER_MSG
        assert agent.get_history.call_count == 2, (
            "get_history must be called once per mode (caches are separate)"
        )


# ---------------------------------------------------------------------------
# Unit tests for _extract_session_id (shape normalisation)
# ---------------------------------------------------------------------------


class TestExtractSessionId:
    """Unit tests for the session-id extraction helper."""

    def _extract(self, session: object) -> str:
        import app.streamlit as app_mod

        return app_mod._extract_session_id(session)

    def test_plain_string(self) -> None:
        assert self._extract("my-session") == "my-session"

    def test_camel_case_dict(self) -> None:
        assert self._extract({"sessionId": "sess-camel"}) == "sess-camel"

    def test_snake_case_dict(self) -> None:
        assert self._extract({"session_id": "sess-snake"}) == "sess-snake"

    def test_id_key_dict(self) -> None:
        assert self._extract({"id": "sess-id"}) == "sess-id"

    def test_empty_dict_returns_empty_string(self) -> None:
        assert self._extract({}) == ""


# ---------------------------------------------------------------------------
# Unit tests for Bug 3: _stream_response empty-answer gating
# ---------------------------------------------------------------------------


class _AttrDict(dict):
    """A dict subclass that also supports attribute-style access.

    Streamlit's session_state supports both ``st.session_state["key"]`` and
    ``st.session_state.key``. When unit-testing functions that use both styles,
    a plain dict fails on attribute access. This minimal shim supports both.
    """

    def __getattr__(self, name: str) -> object:
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None

    def __setattr__(self, name: str, value: object) -> None:
        self[name] = value


class TestStreamResponseEmptyAnswerGating:
    """Verify that _stream_response shows real answer text, not the generic fallback."""

    def _make_mock_agent(self, events: list[dict]) -> MagicMock:
        agent = MagicMock()
        agent.stream.return_value = iter(events)
        return agent

    def _make_fake_state(self) -> _AttrDict:
        return _AttrDict(
            thread_id="test-thread",
            messages=[],
            pending_hitl=None,
        )

    def test_real_final_answer_displayed_not_fallback(self) -> None:
        """When agent returns a non-empty final_answer, it is shown verbatim."""
        import app.streamlit as app_mod

        real_answer = "Here is your answer from the guardrail."
        events = [{"type": "final_answer", "content": real_answer}]

        fake_state = self._make_fake_state()
        captured: list[str] = []
        mock_container = MagicMock()
        mock_container.markdown.side_effect = lambda text: captured.append(text)

        with (
            patch("streamlit.session_state", fake_state),
            patch("streamlit.empty", return_value=mock_container),
            patch("streamlit.rerun"),
        ):
            agent = self._make_mock_agent(events)
            app_mod._stream_response(agent, "What is 2+2?", "test-thread")

        assert any(real_answer in c for c in captured), (
            f"Real answer must be displayed; captured: {captured}"
        )
        fallback_phrase = "No response from the agent"
        assert all(fallback_phrase not in c for c in captured), (
            f"Fallback must not appear when agent returns real text; captured: {captured}"
        )

    def test_empty_final_answer_shows_fallback(self) -> None:
        """When agent returns empty content, the generic fallback is shown."""
        import app.streamlit as app_mod

        events = [{"type": "final_answer", "content": ""}]
        fake_state = self._make_fake_state()
        captured: list[str] = []
        mock_container = MagicMock()
        mock_container.markdown.side_effect = lambda text: captured.append(text)

        with (
            patch("streamlit.session_state", fake_state),
            patch("streamlit.empty", return_value=mock_container),
            patch("streamlit.rerun"),
        ):
            agent = self._make_mock_agent(events)
            app_mod._stream_response(agent, "blocked question", "test-thread")

        fallback_phrase = "No response from the agent"
        assert any(fallback_phrase in c for c in captured), (
            f"Fallback must appear when agent returns empty text; captured: {captured}"
        )


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
