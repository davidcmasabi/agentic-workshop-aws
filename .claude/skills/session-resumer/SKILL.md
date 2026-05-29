---
name: session-resumer
description: Helps a workshop participant resume a prior chat session with their WorkshopAgent so the agent picks up its prior context — using the Streamlit sidebar session list, `WorkshopAgent.list_sessions()` / `get_history()`, and AgentCore Memory short-term storage. Triggers on "resume a session", "pick up from yesterday", "my agent forgot context", "continue an old conversation", "list my sessions", "session history", "where did we leave off", "switch to a previous chat". Also triggers when the user asks why a fresh Streamlit tab lost their conversation, or how to keep chatting in a thread they started earlier from the CLI. Do NOT use for long-term cross-session recall / "remember facts forever" (that needs PR #2 AgentCore Memory long-term strategies — a different skill), and do NOT use for cross-user session sharing (each workshop user has isolated sessions keyed to their `actor_id`).
---

# Session Resumer

This skill drives the **Streamlit sidebar session list** + `WorkshopAgent.list_sessions()` / `WorkshopAgent.get_history()` (and the `app/cli.py list` / `app/cli.py chat --session-id` commands) on top of **AgentCore Memory short-term** to put a participant back into a prior conversation with the agent's prior context intact.

## How AgentCore short-term memory actually behaves

- Each session is a **thread** identified by `thread_id` and scoped to the participant's `actor_id` (their sanitized workshop user name).
- Every message inside one thread is checkpointed to AgentCore Memory. Restarting Streamlit, closing the browser, switching laptops — none of that wipes the thread. **Resuming the same `thread_id` re-injects the full prior history as context** on the next turn.
- A **new session** = a fresh `thread_id` = a blank slate. The agent will not see anything from prior threads.
- Sessions are **per-user isolated**. Another workshop participant cannot see or resume your sessions.

## The Streamlit flow

1. Open Streamlit (`uv run streamlit run app/streamlit.py`).
2. In the left sidebar, find **Your Conversations**.
3. Expand **Resume a previous conversation**. You will see up to the **25 most-recent sessions** (10 in remote mode), each rendered as a 2-line button:
   - top line: `YYYY-MM-DD HH:MM` (local time)
   - bottom line: the first user message of that thread, truncated to ~48 chars
4. Click the session you want. The sidebar reloads, the message history fills the chat panel, and the next message you type continues that thread.
5. If you have more than 25 sessions, older ones are hidden with a `+ N older session(s) hidden.` caption — you cannot click them from the sidebar; use the CLI (`app/cli.py list`) to see every session.

To start a fresh thread instead, click **Start a new conversation** at the top of the sidebar.

## The CLI flow

```bash
# See everything wired up for your user — tools, MCPs, skills, AND sessions.
uv run python app/cli.py list

# Resume a specific session by id (use --stream for live token output).
uv run python app/cli.py chat --thread-id <session-id>
uv run python app/cli.py chat --thread-id <session-id> --stream
```

The `list` subcommand prints sessions under a `Found N session(s):` header — one id per line. Copy the id you want into the `--thread-id` flag.

## Recipes

- **"I want to continue where I left off yesterday."**
  Open Streamlit → sidebar → **Resume a previous conversation** → click yesterday's session (top of the list, sorted by recency). Type your next message — the agent already has the prior turns in context.

- **"I want to verify the agent actually remembers what I told it."**
  Resume the session, then ask something only the prior turns would answer: *"what's my name?"*, *"what task were we doing?"*, *"summarize what we agreed on last time."* If the agent doesn't know, you are on a different `thread_id` than you think — re-check the sidebar caption `Current: <id>`.

- **"My session got too long, things are slowing down."**
  AgentCore short-term has no built-in summarization. Workaround: in the current thread, ask the agent *"summarize this conversation in 10 bullet points covering decisions and open questions."* Copy that summary. Click **Start a new conversation**. Paste the summary as your first message. You now have a short fresh thread that preserves the key state.

- **"I want to do this from the CLI."**
  `uv run python app/cli.py list` → grab the session id → `uv run python app/cli.py chat --thread-id <id> --stream`.

- **"My remote and local sessions look out of sync."**
  They aren't. Local and Remote share the same AgentCore Memory store, so a thread you started in local Streamlit is resumable from the deployed runtime and vice versa. If the sidebar list looks different across modes, it's the per-mode preview cache — switch modes once and the list reloads.

## When short-term memory is NOT enough

- **Cross-session recall** ("remember my preferences across every future chat") — short-term only persists *within* a thread. You need PR #2 AgentCore Memory long-term strategies (different skill).
- **Cross-user sharing** — each `actor_id` is isolated; you cannot hand a session to a teammate by giving them the id.
- **Automatic summarization of a long thread** — not built in; use the manual recipe above.

## Gotcha

On a brand-new user with zero sessions, `list_sessions` logs:

```
ERROR: ResourceNotFoundException: Actor <id> not found
```

This is **expected** and harmless. The AgentCore SDK raises before the actor's first write. The returned list is correctly empty. Ignore the log line and start a conversation — the actor will be created on the first turn and future `list_sessions` calls will succeed silently.

## Pitfalls

- **Do not paste the *thread id* into the chat input** expecting it to switch sessions. Session switching happens via the sidebar button or `--thread-id` flag, never via chat content.
- **Do not edit `thread_id` in code** to "load history" — the right path is `agent.get_history(thread_id)` then resume via the UI; raw thread_id swaps without going through `_switch_session` leave the Streamlit message panel stale.
- **Do not assume a missing sidebar entry means the session is gone.** Only the 25 most-recent are rendered. Use `app/cli.py list` to see all of them.
