---
name: hitl-design
description: Helps a workshop participant decide which of their WorkshopAgent's tools should pause for human approval, and configure the `human_in_the_loop.approval_required_tools` list in their per-user config. Triggers on phrases like "which tools should require approval", "design HITL for my agent", "gate this tool", "approval flow for X", "should I gate send_email / delete_file / run_python", "safe defaults for HITL", "is my HITL working in remote". Also triggers when the user is adding a destructive, expensive, or externally-visible tool (delete_*, send_*, post_*, publish_*, pay_*, charge_*, deploy_*) and asks "do I need a guardrail on this". Do NOT use for editing the HITL middleware code under `src/workshop_agent/middleware/hitl.py` — that is harness work, not config. Do NOT use for Streamlit approve/reject UI bugs at `app/streamlit.py:314` — that is UI work.
---

# HITL Design

This skill drives the `human_in_the_loop.approval_required_tools` list in
`configs/users/<your-name>.yaml`. Nothing else. The list of tool names you
put there is the only knob — the WorkshopAgent middleware pauses on a
matching tool call and surfaces an approve/reject prompt.

## The decision rule

Gate a tool when **any** of these is true:

- **Destructive**: it deletes, overwrites, or permanently mutates state
  the user cares about (`delete_file`, `drop_table`, `rm_object`).
- **Externally visible**: it leaves the sandbox and is seen by other
  humans (`send_email`, `post_to_slack`, `publish_tweet`, `open_pr`).
- **Expensive**: it costs real money per call, is rate-limited, or runs
  long (paid LLM / vendor API, web scrape across many pages).
- **Trust-sensitive**: it touches credentials, secrets, billing, or
  produces output the agent could be socially-engineered into emitting
  (`get_secret`, `assume_role`, `charge_card`).

Do **not** gate read-only tools (`get_weather`, `read_file`,
`aws___search_documentation`, MCP `read_*` calls). Gating reads is pure
friction — the participant will start blind-approving and miss the real
events.

## Default workshop set

Start every participant here:

```yaml
human_in_the_loop:
  enabled: true
  approval_required_tools:
    - delete_file
```

Add when the participant turns on the matching capability or tool:

| Tool name              | Add when                                                   |
|------------------------|------------------------------------------------------------|
| `run_python`           | `capabilities.code_interpreter: true` and demo > trivial.  |
| `browse_web`           | `capabilities.browser: true` and demo > trivial.           |
| `send_email`-shaped    | Any custom tool that sends a message to a real recipient.  |
| `delete_database_row`  | Any custom tool that mutates a shared store.               |
| `post_to_<channel>`    | Any custom tool that publishes externally.                 |

## Tool name must match the `@tool` function name

The string in `approval_required_tools` is matched against the **Python
function name** decorated with `@tool`, not the filename, not the
docstring title, not the class. Example:

```python
# tools/messaging.py
@tool
def send_slack_message(channel: str, body: str) -> str: ...
```

```yaml
approval_required_tools:
  - send_slack_message   # YES — function name
  # - messaging          # NO  — filename
  # - SlackMessenger     # NO  — class
```

A typo here silently disables the gate. The agent will not warn you.

## Local vs Remote parity status (as of `15cf519`)

- Approve/reject round-trip works in both Local and Remote runners.
- `WorkshopAgent.invoke()` (non-streaming) returns
  `"No response generated."` when an interrupt fires. Every non-streaming
  caller — CLI `invoke`, the LLM-as-a-judge eval, the AgentCore handler —
  therefore reports gated tools as successfully completed. Your eval
  cases for HITL will under-score until this is fixed. **Until then,
  demo and test HITL through the streaming Streamlit UI**, not the CLI
  or the eval harness.
- Multi-tool batch in a single turn crashes on resume with:
  `ValueError: Number of human decisions (1) does not match number of
  hanging tool calls (2)`. Design your system prompt and demo questions
  to discourage parallel tool calls when HITL is enabled — phrase asks
  one action at a time.
- Remote registry is stubbed: `RemoteWorkshopAgent.registry()` returns
  hardcoded empty `tools` and `skills`. The Streamlit sidebar in remote
  mode therefore cannot show "tools available to gate". Configure HITL
  by looking at the local registry or the tool source files directly.

## Haiku self-gates `delete_*` tools

The Haiku model frequently refuses to issue a `delete_file` tool call at
all — it replies "are you sure you want to delete that?" in chat
instead. A participant demoing HITL with `delete_file` on Haiku will see
**zero** approval events and conclude HITL is broken. For reliable
Haiku demos, gate `send_email`, `run_python`, or `browse_web` instead,
or switch the model to `sonnet-4.6` for the demo.

## Output guardrail PII-Anonymize overrides HITL

If `guardrails.apply_to` is `output` or `both` and the Bedrock guardrail
includes PII anonymization, a successful HITL approval on a tool that
echoes PII (e.g. `send_email` returning the recipient address) will
still be overwritten by the guardrail before the user sees it. The
approval looks ignored; it was actually honored, then post-processed.
Note this in the demo or scope guardrails to `input` only while
showcasing HITL.

## Testing recipe (Streamlit only — see parity note above)

1. Set `human_in_the_loop.enabled: true` and put exactly one tool in
   `approval_required_tools` (e.g. `delete_file`).
2. `uv run streamlit run app/streamlit.py`.
3. Send a message that forces that tool. For `delete_file`:
   `"delete the file /tmp/foo.txt"`. Create the file first if needed.
4. Expect a yellow approve/reject prompt. Click **Approve**. The next
   assistant turn should confirm the deletion.
5. Repeat the prompt, click **Reject**. The next turn should
   acknowledge the rejection and not call the tool.
6. If you see no prompt: check the tool name spelling, check the model
   (Haiku may self-gate), check that `enabled: true`.
7. For custom externally-visible tools (`send_email`, `post_to_slack`,
   etc.), point the tool at a **sandbox recipient or channel** before
   the first reject test — a misfire still sends. Phrase the trigger by
   the tool's **effect**, not its name: say *"post 'hi' to #demo"*, not
   *"call post_to_slack"* — the latter often gets refused as meta.

## Common pitfalls

- Listing a tool that is not loaded (capability off, file not under
  `tools/`) — gate is silently inactive.
- Gating every tool "to be safe" — participants approve-spam and the
  demo loses signal.
- Demoing HITL through `app/cli.py invoke` or the eval harness — both
  are non-streaming and report success even on interrupt (see parity
  note).
- Asking the agent for two destructive actions at once with HITL on —
  hits the multi-tool resume crash.
