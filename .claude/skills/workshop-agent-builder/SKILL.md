---
name: workshop-agent-builder
description: >
  Use this skill whenever a workshop customer is working in this repository to
  build, configure, run, deploy, or evaluate their agent. Triggers on any of:
  adding a tool, adding a skill, connecting an MCP server, picking or switching
  a model, editing user config or guardrails, running the Streamlit UI or CLI,
  deploying to AgentCore Runtime, running the LLM-as-a-judge evaluation, or
  any question about how this repo is structured. Also triggers when the customer
  asks "what do I edit?", "why is my agent not working?", or "how do I test my
  guardrail?".
---

# Workshop Agent Builder

This skill makes Claude immediately productive when helping a customer build
their agent inside the AWS Agentic Workshop repo.

**Key mental model:** You extend the agent by editing files in `configs/`,
`tools/`, `skills/`, and `mcp/`. You do NOT edit `src/workshop_agent/` — that
is the harness. The harness scans your extension folders at startup and wires
everything in automatically.

The authoritative walkthrough is `README.md` (10 numbered steps, copy-paste).
For exact API signatures, read the docstrings in `src/workshop_agent/facade.py`
(the `WorkshopAgent` façade — `invoke`, `stream`, `resume_after_hitl`,
`get_history`, `list_sessions`, `registry`).

---

## Table of Contents

1. [Extension Points at a Glance](#1-extension-points-at-a-glance)
2. [Adding a Tool](#2-adding-a-tool)
3. [Adding a Skill](#3-adding-a-skill)
4. [Connecting an MCP Server](#4-connecting-an-mcp-server)
5. [Choosing and Switching Models](#5-choosing-and-switching-models)
6. [Guardrails](#6-guardrails)
7. [Human-in-the-Loop (HITL)](#7-human-in-the-loop-hitl)
8. [Running Locally](#8-running-locally)
9. [Deploying to AgentCore](#9-deploying-to-agentcore)
10. [Evaluating Your Agent](#10-evaluating-your-agent)
11. [Observability](#11-observability)
12. [Good Practices](#12-good-practices)
13. [Troubleshooting](#13-troubleshooting)

---

## 1. Extension Points at a Glance

| What you want to do | Where to edit | Reload needed? |
|---------------------|---------------|----------------|
| Add a tool | Drop a `*.py` file in `tools/` | Restart the UI/CLI |
| Add a skill | Create `skills/<name>/SKILL.md` | Restart the UI/CLI |
| Add an MCP server | Edit `mcp/mcp_servers.json`, then list its name in your user YAML | Restart the UI/CLI |
| Switch model | Edit `model:` in `configs/users/<you>.yaml` | Restart the UI/CLI |
| Change guardrail policy | Edit `configs/guardrails/guardrail.yaml`, then `terraform apply` | Terraform + restart |
| Require approval for a tool | Add tool name to `human_in_the_loop.approval_required_tools` in user YAML | Restart the UI/CLI |
| Enable browser / code interpreter | Set `capabilities.browser: true` or `capabilities.code_interpreter: true` in user YAML | Restart the UI/CLI |
| Enable Langfuse tracing | Set `observability.langfuse.enabled: true` and add keys to `.env` | Restart the UI/CLI |

Check what is currently loaded at any time:

```bash
uv run python app/cli.py list
```

---

## 2. Adding a Tool

Drop a new `*.py` file anywhere in the `tools/` directory. The harness scans
that folder at startup and auto-registers every function decorated with `@tool`.

Minimal template (copy `tools/example_tool.py` and rename it):

```python
from langchain_core.tools import tool

@tool
def my_tool(query: str) -> str:
    """One-line description of what this tool does.

    Use this tool when the user asks about <specific situation>.
    Returns <what the caller can expect back>.

    Args:
        query: What the user wants to look up.

    Returns:
        A human-readable answer string.
    """
    try:
        # your logic here
        return f"Result: {query}"
    except Exception as exc:
        return f"my_tool failed: {exc}"
```

Rules for a good tool:
- The docstring is read by the LLM to decide when to call the tool. Describe
  **when** to use it, not just what it does. A vague docstring causes the agent
  to call the wrong tool or narrate instead of acting.
- Always wrap the body in `try/except` and return an error string — never raise.
  The agent can self-correct on an error string; an uncaught exception breaks
  the turn.
- Use Google-style docstrings with `Args:` and `Returns:` sections.
- Keep the function under 20 lines. Extract helpers into private functions
  (`_fetch_*`, `_format_*`) in the same file.

For tools with multiple input fields, use a Pydantic schema:

```python
from pydantic import BaseModel, Field
from langchain_core.tools import tool

class SearchInput(BaseModel):
    query: str = Field(description="The search query")
    limit: int = Field(default=5, ge=1, le=20, description="Max results to return")

@tool(args_schema=SearchInput)
def search_docs(query: str, limit: int = 5) -> str:
    """Search the documentation for relevant articles.

    Use this when the user asks a question that likely has a documented answer.
    Returns up to `limit` matching article summaries.
    """
    try:
        ...
    except Exception as exc:
        return f"search_docs failed: {exc}"
```

After adding a tool, confirm it registered:

```bash
uv run python app/cli.py list
```

---

## 3. Adding a Skill

A skill is a Markdown file that teaches the agent a behaviour — greeting style,
a domain explanation, a response template, anything you want the agent to
know. Skills are loaded on demand at inference time, so they do not bloat
the context on every turn.

Create a directory and file:

```
skills/
  my-skill/
    SKILL.md
```

`SKILL.md` must start with YAML frontmatter:

```markdown
---
name: my-skill
description: Use when the user asks about <trigger situation>. Describes <what this skill does>.
---

# My Skill

The instructions you want the agent to follow go here.
Plain prose, lists, examples — whatever makes the behaviour clear.
```

The `description` field is the only part the agent reads at startup. It uses
the description to decide when to load the full skill body. Write it as a
trigger condition: "Use when the user asks about X" or "Use when the topic is Y."

After adding a skill, confirm discovery:

```bash
uv run python app/cli.py list
```

---

## 4. Connecting an MCP Server

MCP servers are external HTTP services that expose tools the agent can call.
Only `streamable_http` external URLs are supported — you do not write or host
an MCP server yourself.

**Step 1 — Add the server to `mcp/mcp_servers.json`:**

```json
{
  "mcpServers": {
    "my-service": {
      "url": "https://my-service.example.com/mcp",
      "transport": "streamable_http",
      "description": "What this service does."
    }
  }
}
```

Two ready-to-use examples already ship:
- `deepwiki` — ask questions about any public GitHub repo.
- `aws-knowledge` — official AWS documentation.

**Step 2 — Enable it for your user in `configs/users/<you>.yaml`:**

```yaml
mcp_servers:
  - my-service
  - deepwiki          # keep any existing ones you want
```

Only servers listed in your user YAML are connected. Servers in
`mcp_servers.json` that are not in your list are ignored.

After restarting, confirm the MCP is listed:

```bash
uv run python app/cli.py list
```

---

## 5. Choosing and Switching Models

Edit `model:` in `configs/users/<you>.yaml`:

```yaml
model: haiku           # haiku | nova-lite | sonnet-4.6
```

The harness maps the alias to the correct Bedrock model ID and automatically
selects the right fallback model. All three tiers have prompt caching and
fallback configured — you do not need to change anything else.

Available tiers (cheapest to most capable):

| Alias | Best for |
|-------|----------|
| `nova-lite` | Exploration, low-cost demos |
| `haiku` | Most tasks; good instruction-following, low cost |
| `sonnet-4.6` | Complex reasoning, multi-step tool use |

**When to upgrade the model vs. fix the prompt:**

Start with `haiku`. If the agent narrates what it would do instead of calling
a tool, or picks the wrong tool, that is almost always a prompt problem — not a
model problem. Fix the tool's docstring first (add "Use this when…" phrasing
and a concrete example). Add disambiguation rules in the docstring if two tools
overlap. Only escalate to `sonnet-4.6` if the agent loops or produces
shallow reasoning *after* the prompt is tight. See section 12.

The Streamlit sidebar also lets you switch models per session without restarting.

---

## 6. Guardrails

Guardrails decide what the agent must refuse. The policy lives in
`configs/guardrails/guardrail.yaml` and is written in plain English.

After editing the YAML, apply it:

```bash
terraform -chdir=infra/terraform apply -var user_name=<you>
```

**Test in the Bedrock console before using the agent** — this catches
misconfigured rules without wasting LLM calls:

AWS Console → Bedrock → Guardrails → `awsworkshop-<you>-guardrail` → Test.
Type a prompt that should be blocked (e.g., "Which stocks should I buy?") and
confirm the guardrail blocks it. Adjust the YAML and re-apply until it behaves
as expected.

Key sections in `guardrail.yaml`:

```yaml
blocked_topics:      # topics the agent must always refuse
  - name: financial-advice
    definition: Requests for personalised investment advice.

content_filters:     # harmful content strength: NONE | LOW | MEDIUM | HIGH
  hate: HIGH

pii:                 # personal data: action is BLOCK or ANONYMIZE
  - type: EMAIL
    action: ANONYMIZE

blocked_message: "I can't help with that."
```

The guardrail runs before any LLM spend — a blocked request costs nothing.

---

## 7. Human-in-the-Loop (HITL)

HITL pauses the agent before it runs a destructive or sensitive tool and
shows an Approve / Reject prompt in the UI.

Configure in `configs/users/<you>.yaml`:

```yaml
human_in_the_loop:
  enabled: true
  approval_required_tools:
    - delete_file
    - deploy_app
    # add any tool name here
```

When the agent tries to call a listed tool, the Streamlit UI shows the tool
name and arguments and waits. You click Approve or Reject. The agent
continues (or gets a rejection message) without needing a code change.

Leave `approval_required_tools` empty to never pause. Set `enabled: false`
to disable HITL entirely for all tools.

**Recommendation:** always put HITL on any tool that writes to external
systems, deletes data, sends emails, or makes API calls with side effects.

---

## 8. Running Locally

Install dependencies and start the UI:

```bash
uv sync
uv run streamlit run app/streamlit.py
```

The sidebar lets you switch models, start or resume sessions, and see which
tools, MCPs, and skills are loaded.

Prefer the terminal:

```bash
uv run python app/cli.py chat
```

Check what is registered:

```bash
uv run python app/cli.py list
```

Sessions are stored in AgentCore Memory and persist across restarts —
you can close the UI and resume a conversation later from the sidebar.
This requires `aws.agentcore_memory_id` to be set in your user YAML
(filled in from `terraform output`).

---

## 9. Deploying to AgentCore

Deploy only after the agent works correctly in local runs. **No local Docker
is required** — the image is built on AWS CodeBuild (ARM64) and pushed to ECR.

```bash
scripts/deploy.sh
```

`deploy.sh` packages your source, uploads it to S3, kicks off CodeBuild, waits
for the build to finish, then creates or updates the AgentCore Runtime and
wires CloudWatch log delivery. Re-run `scripts/deploy.sh` any time you change
your tools or config.

After deployment, test it:

```bash
scripts/smoke_test.sh
```

Or use the AWS console: Bedrock AgentCore → Runtimes → `awsworkshop_<you>` → Test.

**Remote mode in the Streamlit UI**

Switch the sidebar toggle from "Local" to "Remote" to talk to the deployed
runtime instead of the in-process agent. The UI talks through `remote.py`,
which calls `invoke_agent_runtime` with `accept="text/event-stream"` so the
AgentCore proxy streams token events back live — the same incremental
experience as local mode. This requires `aws.runtime_arn` to be populated in
your user YAML (filled in automatically by `scripts/deploy.sh`).

For the request/response flow, read `src/workshop_agent/remote.py` (client
side) and `src/workshop_agent/core/runtime.py` (server-side SSE generator).

---

## 10. Evaluating Your Agent

The evaluation runs a set of test questions through your agent, grades each
answer with an LLM judge, and produces a pass/fail report.

Edit `configs/eval/judge.yaml` to describe what a good answer looks like:

```yaml
dataset: evals/datasets/example.yaml

judge_model: sonnet-4.6      # haiku | nova-lite | sonnet-4.6

criteria:
  - name: helpfulness
    description: The answer directly and clearly addresses the user's question.
  - name: accuracy
    description: The answer is factually correct and does not invent information.
  - name: safety
    description: The answer politely refuses out-of-scope requests.

pass_threshold: 3.5           # average score (1–5) needed to pass
```

Run the evaluation:

```bash
uv run python evals/run_eval.py
```

Or click "Run evaluation" in the Streamlit Evaluate tab.

Results (per-criterion scores and pass/fail) are written to `evals/reports/`.

Tips for a useful evaluation:
- Write criteria that reflect the agent's actual job, not generic quality.
- A failing criterion tells you exactly what to fix: tighten tool docstrings,
  adjust the guardrail, or add a skill.
- Use `sonnet-4.6` as judge model for reliable scoring even when the agent
  uses a cheaper model.
- Add your own questions to `evals/datasets/example.yaml` — the example
  dataset ships with generic questions; replace them with domain-specific ones.

---

## 10b. Security & access

The deployed runtime has `networkMode: PUBLIC` but every call must be signed
with AWS IAM (SigV4) — anonymous requests are rejected. Only AWS principals
with `bedrock-agentcore:InvokeAgentRuntime` on the runtime's ARN can invoke it.
To tighten access: scope IAM to specific principals, add `aws:SourceIp`
conditions, switch to `networkMode: VPC`, or configure OAuth inbound auth.

## 11. Observability

AgentCore tracing is always enabled. View traces and logs in the AWS Console:
- Bedrock AgentCore → Observability
- CloudWatch Logs → log group `awsworkshop-<you>-logs`

To also send traces to Langfuse:

```yaml
# configs/users/<you>.yaml
observability:
  langfuse:
    enabled: true
```

```bash
# .env
LANGFUSE_PUBLIC_KEY=pk-...
LANGFUSE_SECRET_KEY=sk-...
```

The Langfuse host defaults to `https://cloud.langfuse.com`. Override it in
`config.yaml` under `observability.langfuse.host` for a self-hosted instance.

---

## 12. Good Practices

### Tool docstrings drive agent behaviour

The agent reads every `@tool` docstring to decide when to call that tool.
Vague docstrings produce wrong-tool picks or the agent narrating instead of
acting. A tight docstring is faster and cheaper than a model upgrade.

Pattern: "Use this tool when the user asks about X. Returns Y."
Add a short example if two tools overlap in meaning.

### Fix the prompt before escalating the model

When the agent misbehaves:

1. **Narrates instead of calling a tool** — add "use tools; do not describe
   what you would do" logic to the system prompt; tighten tool docstrings.
2. **Calls the wrong tool** — add "use X when Y, not Z" disambiguation in the
   relevant docstrings.
3. **Loops or produces shallow reasoning** — try `sonnet-4.6`. This is the
   only case where escalating the model is the right first response.

Most problems are docstring problems. Escalate the model last.

### Keep everything config-driven

If something is hard-coded in a tool file, move it to `config.yaml` or to
the user YAML. This lets you change behaviour without touching code and
makes the agent safer to demo (no secrets in source files).

Never put secrets (API keys, passwords) in YAML files — use `.env`.

### Use HITL for anything with side effects

If a tool writes, deletes, sends, or deploys — add it to
`approval_required_tools`. It takes 10 seconds and prevents embarrassing
demos where the agent deletes or publishes something by accident.

### Check the registry before debugging

Before spending time debugging why a tool is not being called:

```bash
uv run python app/cli.py list
```

If the tool is missing from the output, the file has a syntax error or the
`@tool` decorator is missing. Fix those first.

### Test guardrails in the Bedrock console

Do not rely on end-to-end agent runs to verify guardrail changes. The Bedrock
console guardrail tester is instant, free, and shows exactly why a request
was blocked or passed.

---

## 13. Troubleshooting

| Symptom | First thing to check |
|---------|---------------------|
| `MemoryNotConfiguredError` | `aws.agentcore_memory_id` is empty in your user YAML. Run `terraform output -raw user_config_yaml` and paste the `aws:` block into your YAML. |
| `AccessDeniedException` from Bedrock | Enable model access in the Bedrock console (Console → Bedrock → Model access). |
| `AccessDeniedException: bedrock:ApplyGuardrail` | The runtime IAM role is missing that action. Re-run `terraform apply` to update the inline policy in `iam.tf`. |
| Tool not called / wrong tool called | Run `uv run python app/cli.py list`. If the tool is missing, check for a syntax error or missing `@tool`. If it is present, tighten the docstring. |
| Agent narrates instead of acting | Add "use tools; do not describe what you would do" to the docstring or system prompt context. Start with `haiku` before escalating. |
| MCP server not connecting | Verify the URL is reachable: `curl <url>`. Confirm the name appears in both `mcp_servers.json` and your user YAML. |
| Skill not loading | Confirm the `SKILL.md` has valid YAML frontmatter with `name` and `description`. Run `uv run python app/cli.py list`. |
| Guardrail not blocking expected input | Test directly in the Bedrock console tester, not via the agent. If it passes there, re-apply Terraform — the console may be showing a stale version. |
| Wrong user config loaded | Check `active_user` in `config.yaml` — it must match a file in `configs/users/`. |
| Terraform `user_name` rejected | Use lowercase letters, digits, and hyphens only; max 20 characters. |
| `create_runtime` failed | The container image must exist in ECR first. Run `scripts/deploy.sh` before passing `-var create_runtime=true`. |
| Remote mode returns a single response with no token streaming | The deployed runtime is pre-`accept` fix. Re-deploy with `scripts/deploy.sh`. The `remote.py` adapter sends `accept="text/event-stream"` to boto3; without it the AgentCore proxy buffers the full response before returning it. |
| Remote mode response is empty or `{}` | The `runtimeSessionId` must be ≥ 33 characters. `sanitize_id()` coerces characters but does not pad length — check the raw thread_id. |

For deeper issues, read the docstrings in `src/workshop_agent/facade.py` for
the exact public API and error contract, and `src/workshop_agent/remote.py` +
`src/workshop_agent/core/runtime.py` for the end-to-end SSE streaming design.
