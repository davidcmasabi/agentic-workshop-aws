"""app/streamlit.py — Workshop Agent Streamlit UI.

Provides a chat interface with:
- Sidebar: session management, model picker, registry viewer
- Chat panel: streaming responses with tool call / tool result visibility
- HITL inline approval when the agent pauses for human review
- Evaluation tab: run LLM-as-judge evaluation and view results
"""

from __future__ import annotations

import logging
import sys
import uuid
from pathlib import Path

import streamlit as st

# ---------------------------------------------------------------------------
# Path setup — make src/ importable
# ---------------------------------------------------------------------------
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.WARNING)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
_MODEL_OPTIONS = ["nova-lite", "haiku", "sonnet-4.6"]
_MODEL_LABELS = {
    "haiku": "Claude Haiku (fast, balanced)",
    "nova-lite": "Amazon Nova Lite (fast, cheap)",
    "sonnet-4.6": "Claude Sonnet 4.6 (most capable)",
}


# ---------------------------------------------------------------------------
# Environment check
# ---------------------------------------------------------------------------


def _check_env_ready() -> tuple[bool, str]:
    """Check whether the minimum configuration is in place.

    Returns:
        Tuple of (ready: bool, message: str).
    """
    import sys

    repo_root_check = Path(__file__).resolve().parents[1]
    if str(repo_root_check / "src") not in sys.path:
        sys.path.insert(0, str(repo_root_check / "src"))

    config_path = repo_root_check / "config.yaml"
    if not config_path.exists():
        return False, (
            "config.yaml not found. "
            "Please ensure config.yaml exists at the repo root with active_user set. "
            "See the README for full setup instructions."
        )

    try:
        from workshop_agent.config.loader import load_harness_config

        harness = load_harness_config(config_path)
        if not harness.active_user:
            return False, (
                "active_user is not set in config.yaml. "
                "Open config.yaml and set active_user: <your-name>. "
                "See the README for full setup instructions."
            )
    except Exception as exc:
        return False, f"Could not read config.yaml: {exc}"

    return True, ""


# ---------------------------------------------------------------------------
# Agent caching
# ---------------------------------------------------------------------------


@st.cache_resource(show_spinner="Loading agent...")
def _get_agent(model_override: str | None, mode: str = "local") -> object:
    """Build and cache an agent instance for the given model and mode.

    Args:
        model_override: Model alias override, or None to use config default.
        mode: "local" for in-process, "remote" for deployed AgentCore Runtime.

    Returns:
        Agent instance (WorkshopAgent or RemoteWorkshopAgent).
    """
    if mode == "remote":
        from workshop_agent.remote import RemoteWorkshopAgent

        return RemoteWorkshopAgent.from_env()

    from workshop_agent import WorkshopAgent

    return WorkshopAgent.from_env(model_override=model_override or None)


# ---------------------------------------------------------------------------
# Session state initialisation
# ---------------------------------------------------------------------------


def _init_session_state() -> None:
    """Initialise all required Streamlit session_state keys if absent."""
    defaults: dict = {
        "thread_id": f"session-{uuid.uuid4().hex[:8]}",
        "messages": [],
        "selected_model": "haiku",
        "selected_mode": "local",
        "pending_hitl": None,
        "eval_summary": None,
        "eval_running": False,
        "eval_agent_model": None,
        "eval_judge_model": "sonnet-4.6",
        "eval_judge_config": "configs/eval/judge.yaml",
        "eval_mode": "local",
        "active_tab": "Chat",
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


# ---------------------------------------------------------------------------
# Sidebar — session management
# ---------------------------------------------------------------------------


def _render_session_panel(agent: object) -> None:
    """Render the session management section in the sidebar.

    Args:
        agent: WorkshopAgent instance (used to list and load sessions).
    """
    _ = agent

    st.sidebar.markdown("### Your Conversations")

    if st.sidebar.button("Start a new conversation", width="stretch"):
        st.session_state.thread_id = f"session-{uuid.uuid4().hex[:8]}"
        st.session_state.messages = []
        st.session_state.pending_hitl = None
        st.rerun()

    st.sidebar.caption(f"Current: `{st.session_state.thread_id}`")

    with st.sidebar.expander("Resume a previous conversation", expanded=False):
        _render_session_list(agent)


def _render_session_list(agent: object) -> None:
    """Render the list of existing sessions and allow switching.

    Args:
        agent: WorkshopAgent instance.
    """
    _ = agent

    try:
        sessions = agent.list_sessions()
    except Exception as exc:
        st.warning(f"Could not load sessions: {exc}")
        return

    if not sessions:
        st.info(
            "No saved conversations found. "
            "Conversations are saved when AgentCore Memory is configured."
        )
        return

    enriched = sorted(
        ((_extract_session_id(s), _extract_session_created(s)) for s in sessions),
        key=lambda pair: pair[1] or "",
        reverse=True,
    )

    # Show the N most-recent sessions only — fetching previews for hundreds of
    # historical sessions on every rerender would burn AgentCore Memory calls.
    # Remote mode uses a lower cap because each get_history is a full
    # invoke_agent_runtime round-trip (seconds each), not a local checkpointer read.
    mode = st.session_state.get("selected_mode", "local")
    visible_limit = 10 if mode == "remote" else 25
    visible = enriched[:visible_limit]

    previews = _ensure_session_previews(agent, [sid for sid, _ in visible])

    for session_id, created in visible:
        if not session_id:
            continue
        preview = previews.get(session_id, "")
        label = _format_session_label(session_id, created, preview)
        if st.button(label, key=f"session_{session_id}", width="stretch"):
            _switch_session(agent, session_id)

    if len(enriched) > visible_limit:
        st.caption(f"+ {len(enriched) - visible_limit} older session(s) hidden.")


def _ensure_session_previews(agent: object, session_ids: list[str]) -> dict[str, str]:
    """Lazily fetch first-user-message previews; cache in session_state by mode.

    Each preview is one ``get_history`` call. We only fetch sessions we haven't
    already cached, so the second render onwards costs zero API calls.

    Remote ``get_history`` is a full ``invoke_agent_runtime`` SSE round-trip
    (seconds each), so uncached previews are fetched concurrently via a thread
    pool — without this the sidebar would block for tens of seconds on the
    first render after switching to remote mode.

    The cache is scoped to the current execution mode so that switching between
    local and remote does not serve stale previews from the other backend.
    Empty strings are NOT cached permanently — a blank result may be a transient
    failure, so we retry on the next render cycle.
    """
    mode = st.session_state.get("selected_mode", "local")
    cache_key = f"session_previews_{mode}"
    cache: dict[str, str] = st.session_state.setdefault(cache_key, {})
    missing = [sid for sid in session_ids if sid not in cache]
    if not missing:
        return cache

    for sid, text in _fetch_previews_parallel(agent, missing).items():
        if text:
            cache[sid] = text
    return cache


def _fetch_previews_parallel(agent: object, session_ids: list[str]) -> dict[str, str]:
    """Fetch first-user-message previews concurrently for the given session ids.

    Args:
        agent: WorkshopAgent or RemoteWorkshopAgent instance.
        session_ids: Session ids needing a preview fetch.

    Returns:
        Mapping of session id to first-user-message text (empty string on miss).
    """
    from concurrent.futures import ThreadPoolExecutor

    max_workers = min(len(session_ids), 10)
    results: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        for sid, text in zip(
            session_ids,
            pool.map(lambda s: _first_user_message(agent, s), session_ids),
            strict=True,
        ):
            results[sid] = text
    return results


def _first_user_message(agent: object, session_id: str) -> str:
    """Return the first user message text for ``session_id`` ('' on any failure)."""
    try:
        history = agent.get_history(session_id)
    except Exception:
        return ""
    first_user_text = next(
        (h.get("content", "") for h in history if h.get("role") == "user"),
        "",
    )
    return first_user_text.strip()


def _format_session_label(
    session_id: str,
    created: str | None,
    preview: str = "",
) -> str:
    """Compose a sidebar label — date+time on top, first-message preview below.

    Streamlit buttons render newlines as separate lines, giving a compact 2-row
    look without extra widgets.
    """
    if created:
        header = _format_iso_timestamp(created)
    else:
        header = session_id[:30] + ("..." if len(session_id) > 30 else "")

    if preview:
        snippet = preview[:48] + ("..." if len(preview) > 48 else "")
        return f"{header}\n{snippet}"
    return header


def _format_iso_timestamp(value: str) -> str:
    """Render an ISO-8601 / datetime string as ``YYYY-MM-DD HH:MM`` (local)."""
    from datetime import datetime

    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.astimezone().strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        return value[:16]


def _extract_session_created(session: object) -> str | None:
    """Pull a createdAt-style timestamp from a session summary, if present."""
    if not isinstance(session, dict):
        return None
    raw = session.get("createdAt") or session.get("created_at") or session.get("CreatedAt")
    if raw is None:
        return None
    if hasattr(raw, "isoformat"):
        return raw.isoformat()
    return str(raw)


def _extract_session_id(session: object) -> str:
    """Pull a session id out of whatever shape the memory backend returned.

    AgentCore's SDK has returned plain id strings, camelCase dicts
    (``sessionId``) and snake_case dicts (``session_id``) across versions.
    """
    if isinstance(session, str):
        return session
    if isinstance(session, dict):
        return session.get("session_id") or session.get("sessionId") or session.get("id") or ""
    return str(session)


def _switch_session(agent: object, session_id: str) -> None:
    """Switch to an existing session and load its message history.

    Args:
        agent: WorkshopAgent instance.
        session_id: The session ID to switch to.
    """
    _ = agent

    st.session_state.thread_id = session_id
    st.session_state.pending_hitl = None
    try:
        history = agent.get_history(session_id)
        st.session_state.messages = _history_to_messages(history)
    except Exception as exc:
        st.warning(f"Could not load conversation history: {exc}")
        st.session_state.messages = []
    st.rerun()


def _history_to_messages(history: list[dict]) -> list[dict]:
    """Pass through {role, content} dicts produced by ``agent.get_history``."""
    cleaned: list[dict] = []
    for item in history or []:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role in {"user", "assistant"} and content:
            cleaned.append({"role": role, "content": str(content)})
    return cleaned


# ---------------------------------------------------------------------------
# Sidebar — model picker
# ---------------------------------------------------------------------------


def _render_model_picker() -> str:
    """Render the model picker widget in the sidebar.

    Returns:
        Selected model alias string.
    """
    st.sidebar.markdown("### Model")
    st.sidebar.caption(
        "Powers the Chat tab — and the default 'Model under test' on the "
        "Evaluate tab. You can override the judge separately there."
    )
    selected = st.sidebar.radio(
        "Choose the AI model:",
        options=_MODEL_OPTIONS,
        format_func=lambda k: _MODEL_LABELS.get(k, k),
        index=_MODEL_OPTIONS.index(st.session_state.selected_model),
        key="model_radio",
    )
    if selected != st.session_state.selected_model:
        st.session_state.selected_model = selected
        st.rerun()
    return selected


# ---------------------------------------------------------------------------
# Sidebar — registry
# ---------------------------------------------------------------------------


def _render_registry(agent: object) -> None:
    """Render the registry view (tools, MCPs, skills) in the sidebar.

    Args:
        agent: WorkshopAgent instance.
    """
    _ = agent

    with st.sidebar.expander("What this agent can do", expanded=False):
        try:
            registry = agent.registry()
        except Exception as exc:
            st.warning(f"Registry unavailable: {exc}")
            return

        tools = registry.get("tools", [])
        mcps = registry.get("mcps", [])
        skills = registry.get("skills", [])

        st.markdown("**Built-in tools:**")
        if tools:
            for t in tools:
                st.markdown(f"- `{t}`")
        else:
            st.caption("No tools loaded.")

        st.markdown("**Connected services (MCP):**")
        if mcps:
            for m in mcps:
                st.markdown(f"- {m}")
        else:
            st.caption("No external services connected.")

        st.markdown("**Skills:**")
        if skills:
            for s in skills:
                name = s.get("name", "?")
                desc = s.get("description", "")
                st.markdown(f"- **{name}**: {desc}")
        else:
            st.caption("No skills loaded.")


# ---------------------------------------------------------------------------
# Chat rendering
# ---------------------------------------------------------------------------


def _render_chat_history() -> None:
    """Render the conversation history from session state."""
    for msg in st.session_state.messages:
        content = msg["content"]
        if isinstance(content, list):
            # Defensive: a list of content blocks slipped through. Flatten.
            content = "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
        with st.chat_message(msg["role"]):
            st.markdown(content)


def _render_hitl_widget(agent: object) -> None:
    """Render the HITL approval widget if a pending approval exists.

    Args:
        agent: WorkshopAgent instance.
    """
    hitl = st.session_state.pending_hitl
    if hitl is None:
        return

    _ = agent

    tool_name = hitl.get("tool_name", "unknown")
    tool_args = hitl.get("tool_args", {})
    thread_id = hitl.get("thread_id", st.session_state.thread_id)

    with st.container():
        st.warning("The agent wants to run a potentially important action and needs your OK.")
        st.markdown(f"**Action requested:** `{tool_name}`")
        if tool_args:
            st.json(tool_args)

        col_approve, col_reject = st.columns(2)
        with col_approve:
            if st.button("Approve — go ahead", type="primary", width="stretch"):
                _handle_hitl_decision(agent, thread_id, "approve")
        with col_reject:
            if st.button("Reject — cancel this action", type="secondary", width="stretch"):
                _handle_hitl_decision(agent, thread_id, "reject")


def _handle_hitl_decision(agent: object, thread_id: str, decision: str) -> None:
    """Process an approve or reject HITL decision and update chat.

    Args:
        agent: WorkshopAgent instance.
        thread_id: Thread ID that was interrupted.
        decision: 'approve' or 'reject'.
    """
    _ = agent
    st.session_state.pending_hitl = None

    try:
        answer = agent.resume_after_hitl(thread_id, decision=decision)
        st.session_state.messages.append({"role": "assistant", "content": answer})
    except Exception as exc:
        error_msg = f"Could not resume the conversation: {exc}"
        st.session_state.messages.append({"role": "assistant", "content": error_msg})

    st.rerun()


# ---------------------------------------------------------------------------
# Streaming response handler
# ---------------------------------------------------------------------------


def _stream_response(agent: object, user_input: str, thread_id: str) -> None:
    """Stream the agent response into the chat UI, handling all event types.

    Args:
        agent: WorkshopAgent instance.
        user_input: The user's message text.
        thread_id: Session thread ID.
    """
    _ = agent

    status_container = st.empty()
    token_container = st.empty()
    full_response = ""
    tool_status: list[str] = []
    paused_for_hitl = False

    def _set_status(text: str) -> None:
        if text:
            status_container.markdown(f":hourglass_flowing_sand: _{text}_")
        else:
            status_container.empty()

    # Render an immediate "thinking" indicator so the UI never looks frozen
    # before the first SSE event arrives — important in remote mode where the
    # first event can be several seconds away while the model warms up.
    _set_status("Thinking…")

    try:
        for event in agent.stream(user_input, thread_id=thread_id):
            event_type = event.get("type", "")

            if event_type == "token":
                if not full_response:
                    _set_status("Generating answer…")
                full_response += event.get("content", "")
                token_container.markdown(full_response + "...")

            elif event_type == "tool_call":
                tool_name = event.get("tool_name", "?")
                _set_status(f"Running tool: **{tool_name}** — this may take a moment")
                tool_status.append(f"Using tool: **{tool_name}**")
                token_container.markdown(
                    full_response + "\n\n" + "\n".join(f"_{s}_" for s in tool_status)
                )

            elif event_type == "tool_result":
                tool_name = event.get("tool_name", "?")
                _set_status(f"Got result from **{tool_name}** — thinking…")
                tool_status.append(f"Got result from: **{tool_name}**")
                token_container.markdown(
                    full_response + "\n\n" + "\n".join(f"_{s}_" for s in tool_status)
                )

            elif event_type == "hitl_approval":
                st.session_state.pending_hitl = event
                paused_for_hitl = True
                _set_status("")
                if full_response.strip():
                    st.session_state.messages.append(
                        {"role": "assistant", "content": full_response}
                    )
                    token_container.markdown(full_response)
                else:
                    token_container.empty()
                break

            elif event_type == "final_answer":
                full_response = event.get("content", full_response)

            elif event_type == "error":
                _set_status("")
                error_msg = event.get("message", "An unknown error occurred.")
                token_container.error(f"Something went wrong: {error_msg}")
                st.session_state.messages.append(
                    {"role": "assistant", "content": f"Error: {error_msg}"}
                )
                return

    except Exception as exc:
        _set_status("")
        token_container.error(f"Connection error: {exc}")
        st.session_state.messages.append(
            {"role": "assistant", "content": f"I encountered an error: {exc}"}
        )
        return

    _set_status("")

    # Pausing for HITL is not "no answer" — don't pollute the chat with a
    # fallback bubble that hides the approval card the user is about to act on.
    # Trigger a rerun so _render_hitl_widget can display the Approve/Reject
    # buttons in the next pass (it already ran this pass before pending_hitl
    # was set, so without a rerun the buttons would never appear).
    if paused_for_hitl:
        st.rerun()

    if full_response.strip():
        final = full_response
    elif tool_status:
        final = (
            "The agent ran some tools but produced no text response. "
            "Open AgentCore Observability or the terminal logs for tool output."
        )
    else:
        final = (
            "No response from the agent. This usually means a guardrail blocked "
            "the request, or the model returned an empty answer — try rephrasing."
        )
    token_container.markdown(final)
    st.session_state.messages.append({"role": "assistant", "content": final})


# ---------------------------------------------------------------------------
# Chat tab
# ---------------------------------------------------------------------------


def _render_chat_tab(agent: object) -> None:
    """Render the chat history and HITL widget.

    The chat input itself lives at the top level of ``main()`` so Streamlit
    docks it to the bottom of the viewport — inside a tab it would render
    inline.

    Args:
        agent: WorkshopAgent instance.
    """
    _render_chat_history()
    _render_hitl_widget(agent)


def _handle_user_message(agent: object, user_input: str) -> None:
    """Append the user's turn and stream the assistant reply.

    Args:
        agent: WorkshopAgent instance.
        user_input: Raw text from the chat input.
    """
    st.session_state.messages.append({"role": "user", "content": user_input})
    with st.chat_message("user"):
        st.markdown(user_input)
    with st.chat_message("assistant"):
        _stream_response(agent, user_input, st.session_state.thread_id)


# ---------------------------------------------------------------------------
# Evaluation tab
# ---------------------------------------------------------------------------


def _render_score_badge(score: float, threshold: float) -> str:
    """Return a pass/fail badge string based on score vs threshold.

    Args:
        score: The criterion or overall average score.
        threshold: The pass threshold.

    Returns:
        Formatted string with emoji badge.
    """
    return "Pass" if score >= threshold else "Fail"


def _render_criterion_scores(summary: dict) -> None:
    """Render per-criterion score cards in the evaluation results.

    Args:
        summary: Summary dict from run_evaluation().
    """
    criterion_avgs = summary.get("criterion_averages", {})
    threshold = summary.get("pass_threshold", 3.5)
    if not criterion_avgs:
        return

    st.markdown("#### Scores by Area")
    cols = st.columns(len(criterion_avgs))
    for col, (name, avg) in zip(cols, criterion_avgs.items(), strict=False):
        with col:
            badge = _render_score_badge(avg, threshold)
            col.metric(
                label=name.replace("_", " ").title(),
                value=f"{avg:.1f} / 5",
                delta=badge,
            )


def _render_eval_summary(summary: dict) -> None:
    """Render the top-level evaluation result summary card.

    Args:
        summary: Summary dict from run_evaluation().
    """
    passed = summary.get("passed", False)
    overall = summary.get("overall_average", 0.0)
    threshold = summary.get("pass_threshold", 3.5)
    total = summary.get("total_cases", 0)
    elapsed = summary.get("elapsed_seconds", 0.0)

    if passed:
        st.success(
            f"The agent passed the evaluation with an average score of "
            f"**{overall:.1f} out of 5** (minimum needed: {threshold})."
        )
    else:
        st.error(
            f"The agent did not pass the evaluation. Average score: "
            f"**{overall:.1f} out of 5** (minimum needed: {threshold})."
        )

    col1, col2, col3 = st.columns(3)
    col1.metric("Overall Score", f"{overall:.1f} / 5")
    col2.metric("Questions Tested", total)
    col3.metric("Time Taken", f"{elapsed:.0f}s")

    agent_model = summary.get("agent_model", "(unknown)")
    judge_model = summary.get("judge_model", "(unknown)")
    mode = summary.get("mode", "local")
    dataset = summary.get("dataset", "")
    dataset_short = Path(dataset).name if dataset else "(default)"
    st.caption(
        f"Tested: `{agent_model}` · Judge: `{judge_model}` · "
        f"Dataset: `{dataset_short}` · Mode: `{mode}`"
    )

    _render_criterion_scores(summary)

    json_path = summary.get("json_report_path", "")
    md_path = summary.get("markdown_report_path", "")
    _render_per_case_breakdown(json_path, threshold)

    if md_path and Path(md_path).exists():
        st.markdown("#### Full Report")
        with st.expander("View detailed results", expanded=False):
            st.markdown(Path(md_path).read_text(encoding="utf-8"))

    if json_path:
        st.caption("Reports saved to: `evals/reports/`")


def _render_per_case_breakdown(json_path: str, threshold: float) -> None:
    """Render a compact per-case score table directly under the summary.

    Pulls the per-case results from the JSON report so we don't re-thread the
    full ``results`` list through session_state. Each row shows the case id,
    pass/fail badge, overall score, per-criterion scores, and the question.
    """
    if not json_path or not Path(json_path).exists():
        return

    try:
        import json as _json

        payload = _json.loads(Path(json_path).read_text(encoding="utf-8"))
    except Exception:
        return

    results = payload.get("results") or []
    if not results:
        return

    st.markdown("#### Scores by Case")
    rows: list[dict] = []
    for r in results:
        criterion_scores = {s.get("criterion", "?"): s.get("score", 0) for s in r.get("scores", [])}
        overall = float(r.get("overall_score", 0.0))
        row = {
            "Case": r.get("case_id", "?"),
            "Pass": "✅" if overall >= threshold else "❌",
            "Overall": f"{overall:.2f}",
            **{name: score for name, score in criterion_scores.items()},
            "Question": (r.get("question", "") or "")[:80],
        }
        rows.append(row)

    st.dataframe(rows, hide_index=True, width="stretch")


def _run_evaluation_and_store(
    agent_model_override: str | None,
    judge_model_override: str | None,
    dataset_override: str | None,
    judge_config_path: str = "configs/eval/judge.yaml",
    mode: str = "local",
) -> None:
    """Run the evaluation and store the result in session state.

    Args:
        agent_model_override: Model alias to test, or None for user-config default.
        judge_model_override: Model alias for the judge, or None for judge config default.
        dataset_override: Path to a dataset YAML, or None to use the judge config's default.
        judge_config_path: Repo-relative path to the judge config YAML.
        mode: "local" or "remote" — which agent backend to evaluate.
    """
    sys.path.insert(0, str(_REPO_ROOT))
    from evals.run_eval import run_evaluation

    try:
        summary = run_evaluation(
            judge_config_path=judge_config_path,
            agent_model_override=agent_model_override,
            judge_model_override=judge_model_override,
            dataset_override=dataset_override,
            mode=mode,
        )
        st.session_state.eval_summary = summary
    except RuntimeError as exc:
        st.session_state.eval_summary = {"error": str(exc), "runtime_error": True}
    except Exception as exc:
        st.session_state.eval_summary = {"error": str(exc)}
    finally:
        st.session_state.eval_running = False


def _render_eval_model_pickers() -> tuple[str, str]:
    """Render the agent + judge model pickers for the evaluation tab.

    Defaults the agent-model picker to whatever the chat sidebar currently has
    selected, so flipping the sidebar radio also flips what gets evaluated.
    Returns the chosen aliases.
    """
    if st.session_state.eval_agent_model is None:
        st.session_state.eval_agent_model = st.session_state.selected_model

    col_agent, col_judge = st.columns(2)
    with col_agent:
        agent_model = st.selectbox(
            "Model under test",
            options=_MODEL_OPTIONS,
            format_func=lambda k: _MODEL_LABELS.get(k, k),
            index=_MODEL_OPTIONS.index(st.session_state.eval_agent_model),
            key="eval_agent_model_picker",
            help=(
                "Which agent model the questions are answered by. "
                "Defaults to whatever you picked in the Chat sidebar."
            ),
        )
    with col_judge:
        judge_model = st.selectbox(
            "Judge model",
            options=_MODEL_OPTIONS,
            format_func=lambda k: _MODEL_LABELS.get(k, k),
            index=_MODEL_OPTIONS.index(st.session_state.eval_judge_model),
            key="eval_judge_model_picker",
            help=(
                "Which model scores the answers. Typically use a *stronger* "
                "model than the one under test (e.g. Sonnet judging Haiku)."
            ),
        )

    st.session_state.eval_agent_model = agent_model
    st.session_state.eval_judge_model = judge_model
    return agent_model, judge_model


def _render_eval_judge_config_picker() -> str:
    """Render the judge config dropdown listing all configs/eval/*.yaml files.

    Persists the selection to ``st.session_state.eval_judge_config`` and
    returns the repo-relative path of the selected judge config.

    Returns:
        Repo-relative path to the selected judge config YAML.
    """
    sys.path.insert(0, str(_REPO_ROOT))
    from evals.run_eval import list_judge_configs

    configs = list_judge_configs()
    if not configs:
        st.caption("No judge configs found under `configs/eval/`.")
        return "configs/eval/judge.yaml"

    labels = [c["label"] for c in configs]
    paths = [c["path"] for c in configs]

    current_path = st.session_state.eval_judge_config
    try:
        current_index = paths.index(current_path)
    except ValueError:
        current_index = 0

    chosen_label = st.selectbox(
        "Judge config",
        options=labels,
        index=current_index,
        key="eval_judge_config_picker",
        help=(
            "Which evaluation rubric (criteria + pass threshold) to use. "
            "Each config in `configs/eval/` defines a different set of scoring criteria "
            "and points at its default dataset."
        ),
    )
    chosen_path = paths[labels.index(chosen_label)]
    st.session_state.eval_judge_config = chosen_path
    return chosen_path


def _render_eval_dataset_picker() -> str | None:
    """Render a dataset picker listing every YAML file under evals/datasets/.

    Returns the chosen dataset path (relative to repo root) or ``None`` to fall
    back to whichever dataset the selected judge config references.
    """
    datasets_dir = _REPO_ROOT / "evals" / "datasets"
    options: list[str] = []
    if datasets_dir.is_dir():
        for path in sorted(datasets_dir.glob("*.yaml")):
            options.append(str(path.relative_to(_REPO_ROOT)))

    if not options:
        st.caption("No datasets found under `evals/datasets/`.")
        return None

    sentinel = "(use this judge's default dataset)"
    choices = [sentinel, *options]

    chosen = st.selectbox(
        "Question set",
        options=choices,
        index=0,
        key="eval_dataset_picker",
        help=(
            "Which dataset of test questions to ask the agent. "
            "Datasets live in `evals/datasets/` — each is a YAML list of cases "
            "(`id`, `input`, `expected`). Select the sentinel to use whatever "
            "dataset the chosen judge config specifies."
        ),
    )
    return None if chosen == sentinel else chosen


_EVAL_MODE_OPTIONS = ["local", "remote"]
_EVAL_MODE_LABELS = {
    "local": "Local (in this Streamlit process)",
    "remote": "Remote (deployed AgentCore Runtime)",
}


def _render_eval_mode_picker() -> str:
    """Render the eval mode picker and return the selected mode.

    Returns:
        Selected mode string ("local" or "remote").
    """
    mode = st.radio(
        "Run against",
        options=_EVAL_MODE_OPTIONS,
        format_func=lambda m: _EVAL_MODE_LABELS.get(m, m),
        index=_EVAL_MODE_OPTIONS.index(st.session_state.eval_mode),
        key="eval_mode_picker",
        horizontal=True,
        help=(
            "Local runs the agent inside this Streamlit process for fast iteration. "
            "Remote invokes your deployed AgentCore Runtime (requires aws.runtime_arn)."
        ),
    )
    st.session_state.eval_mode = mode
    return mode


def _build_eval_description(mode: str, judge_config_label: str = "General") -> str:
    """Build the introductory description for the evaluation tab.

    Args:
        mode: Selected evaluation mode ("local" or "remote").
        judge_config_label: Friendly name of the currently selected judge config.

    Returns:
        Markdown description string reflecting the current mode and judge config.
    """
    if mode == "remote":
        target = "**remote** deployed AgentCore Runtime"
    else:
        target = "**local** agent (in this Streamlit process)"
    return (
        f"This evaluation tests the {target}. "
        f"The selected judge config **{judge_config_label}** defines the scoring rubric "
        "(criteria + pass threshold) and specifies a default question set from "
        "`evals/datasets/`. You can override the question set below."
    )


def _build_eval_caption(
    agent_model: str,
    judge_model: str,
    dataset_short: str,
    mode: str,
    judge_config_label: str = "General",
) -> str:
    """Build the caption shown below the pickers.

    Args:
        agent_model: Model alias being tested.
        judge_model: Model alias used as judge.
        dataset_short: Short name for the dataset file.
        mode: "local" or "remote".
        judge_config_label: Friendly name of the selected judge config.

    Returns:
        Caption string.
    """
    mode_label = _EVAL_MODE_LABELS.get(mode, mode)
    agent_label = _MODEL_LABELS.get(agent_model, agent_model)
    judge_label = _MODEL_LABELS.get(judge_model, judge_model)
    return (
        f"Rubric: **{judge_config_label}** · "
        f"Testing: **{agent_label}** · "
        f"Judge: **{judge_label}** · "
        f"Dataset: `{dataset_short}` · "
        f"Mode: **{mode_label}**."
    )


def _render_eval_error(summary: dict) -> None:
    """Display an error message for a failed evaluation run.

    Args:
        summary: Summary dict containing 'error' key.
    """
    is_runtime_error = summary.get("runtime_error", False)
    error_text = summary["error"]
    if is_runtime_error and "runtime_arn" in error_text:
        st.error(
            "Remote evaluation requires a deployed AgentCore Runtime. "
            "Your user config has no `aws.runtime_arn` set — deploy first with "
            "`scripts/deploy.sh`, then update your config with `bootstrap_user.py --skip-apply`. "
            f"Details: {error_text}"
        )
    else:
        st.error(
            f"The evaluation could not complete: {error_text}. "
            "Make sure your AWS credentials are configured and try again."
        )


def _render_eval_tab() -> None:
    """Render the evaluation tab with model pickers, run button, and results."""
    st.markdown("## Check How Well the Agent Is Doing")

    mode = _render_eval_mode_picker()

    agent_model, judge_model = _render_eval_model_pickers()
    judge_config_path = _render_eval_judge_config_picker()
    dataset_path = _render_eval_dataset_picker()

    sys.path.insert(0, str(_REPO_ROOT))
    from evals.run_eval import list_judge_configs

    judge_configs = list_judge_configs()
    judge_config_label = next(
        (c["label"] for c in judge_configs if c["path"] == judge_config_path),
        Path(judge_config_path).stem,
    )

    st.markdown(_build_eval_description(mode, judge_config_label))

    dataset_short = Path(dataset_path).name if dataset_path else f"{judge_config_label} default"
    st.caption(
        _build_eval_caption(agent_model, judge_model, dataset_short, mode, judge_config_label)
    )

    col_run, col_clear = st.columns([2, 1])
    with col_run:
        run_clicked = st.button(
            "Run evaluation",
            type="primary",
            disabled=st.session_state.eval_running,
            width="stretch",
        )
    with col_clear:
        if st.button("Clear results", width="stretch"):
            st.session_state.eval_summary = None
            st.rerun()

    if run_clicked:
        st.session_state.eval_running = True
        st.session_state.eval_summary = None
        with st.spinner(
            "Running evaluation — this may take a minute or two while the agent "
            "answers each question and the grader scores each response..."
        ):
            _run_evaluation_and_store(
                agent_model,
                judge_model,
                dataset_path,
                judge_config_path=judge_config_path,
                mode=mode,
            )
        st.rerun()

    summary = st.session_state.eval_summary
    if summary is None:
        st.info("No results yet. Click 'Run evaluation' to test the agent and see its scores.")
        return

    if "error" in summary:
        _render_eval_error(summary)
        return

    _render_eval_summary(summary)


# ---------------------------------------------------------------------------
# Main app
# ---------------------------------------------------------------------------


def _render_mode_picker() -> str:
    """Render the local/remote mode picker and return the selected mode."""
    st.sidebar.markdown("### Execution mode")
    mode = st.sidebar.radio(
        "Where should the agent run?",
        options=["local", "remote"],
        format_func=lambda m: (
            "Local (in this Streamlit process)"
            if m == "local"
            else "Remote (deployed AgentCore Runtime)"
        ),
        index=0 if st.session_state.selected_mode == "local" else 1,
        key="mode_radio",
        help=(
            "Local runs the agent here for fast iteration. "
            "Remote invokes your deployed AgentCore Runtime via aws.runtime_arn."
        ),
    )
    if mode != st.session_state.selected_mode:
        st.session_state.selected_mode = mode
        # Invalidate the per-mode session-preview cache so the new agent's
        # get_history() is called fresh (local vs remote use different backends).
        st.session_state.pop("session_previews", None)
        st.rerun()
    return mode


def _render_sidebar(agent: object) -> None:
    """Render the complete sidebar with all sections.

    Args:
        agent: WorkshopAgent instance.
    """
    st.sidebar.title("Workshop Agent")
    st.sidebar.markdown("---")
    _render_mode_picker()
    st.sidebar.markdown("---")
    _render_model_picker()
    st.sidebar.markdown("---")
    _render_session_panel(agent)
    st.sidebar.markdown("---")
    _render_registry(agent)


def main() -> None:
    """Streamlit application entry point."""
    st.set_page_config(
        page_title="Workshop Agent",
        page_icon="robot",
        layout="wide",
        initial_sidebar_state="expanded",
    )

    _init_session_state()

    env_ready, env_message = _check_env_ready()
    if not env_ready:
        st.error(env_message)
        st.info(
            "Once you have set up your `.env` file and restarted the app, "
            "this message will go away."
        )
        st.stop()

    try:
        agent = _get_agent(
            st.session_state.selected_model,
            mode=st.session_state.selected_mode,
        )
    except Exception as exc:
        st.error(
            f"Could not start the agent: {exc}. "
            "Check that your `.env` has the correct values and that your AWS "
            "credentials allow access to Amazon Bedrock."
        )
        st.stop()
        return

    _render_sidebar(agent)

    chat_tab, eval_tab = st.tabs(["Chat", "Evaluate the Agent"])

    with chat_tab:
        _render_chat_tab(agent)

    with eval_tab:
        _render_eval_tab()

    user_input = st.chat_input("Type your message here...")
    if user_input and not st.session_state.pending_hitl:
        with chat_tab:
            _handle_user_message(agent, user_input)


if __name__ == "__main__":
    main()
