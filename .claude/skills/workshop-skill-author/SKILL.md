---
name: workshop-skill-author
description: Helps a workshop participant author a new skill for their WorkshopAgent under `skills/<name>/SKILL.md`, or attach a sub-agent exposed as a `@tool` under `tools/<name>_subagent.py` that the main agent can delegate to. Use when the user, working inside this agentic-workshop-aws repo, asks how to write a skill, add a skill, attach a sub-agent, "delegate this to a researcher / focused sub-agent", spawn a smaller agent with a restricted tool set, create instructions for their agent, package a recurring prompt as a skill, attach guidance to a specific tool/MCP/capability (`run_python`, `browse_web`, `deepwiki`, `aws-knowledge`, or any custom drop-in), or wants to turn a useful pattern they keep typing into the chat into reusable on-demand instructions. Also use when they ask "what skills should I write for run_python / browse_web / my MCP?", "skill vs sub-agent?", or want to PR a finished skill back to `.claude/skills/` to share with other participants. Do NOT use for editing harness code under `src/workshop_agent/`, MCP server config (`mcp/mcp_servers.json` — use the `mcp-connector` skill), or stand-alone tools that are not sub-agents (use the `tool-author` skill).
---

# Workshop Skill Author

A workshop skill is a Markdown file at `skills/<name>/SKILL.md` that the
WorkshopAgent loads at startup when `skills_enabled: true`. Each skill
shows up as a tool the agent can call (`read_skill_file(name=...)`).
The agent reads it only when relevant, so a skill costs zero context
until the moment it pays off.

This is **separate from `.claude/skills/`** — that folder is where
**Claude Code** (this CLI) loads its own skills. The skill *you* write
goes under `skills/` so the **WorkshopAgent** loads it.

## The 4-step authoring flow

Walk the user through these in order. Do not jump ahead.

### 1. Elicit the skill's purpose in one sentence

Ask the user:

- **What problem does this skill solve?** (one sentence)
- **Which tool/MCP/capability is it paired with**, if any? (`run_python`,
  `browse_web`, `deepwiki`, `aws-knowledge`, a custom drop-in, or none)
- **When should the agent reach for it?** (specific user phrasings,
  topics, file types, error patterns)

If the user can't answer the third question, stop and discuss with them.
A skill that doesn't have a sharp "when to use" will never trigger or
will trigger constantly — both useless.

### 2. Draft the frontmatter description first

The frontmatter is the **only** thing the agent sees during routing.
Body is fetched lazily via `read_skill_file`. So the description is
the single most important field — it must encode triggering signals.

Structure of a strong description (1–4 sentences):

```yaml
description: One sentence stating what the skill does and when to use.
Triggers on: [3–6 lexical hints — phrases the user is likely to type].
Also triggers when: [edge cases or implicit signals]. Do NOT use for:
[1–2 close-but-wrong cases to prevent over-triggering].
```

Key rules:
- **No "when to use" section in the body.** Put it in the description.
- Use concrete phrases the user is likely to type (`"analyze this CSV"`,
  `"compare two AWS services"`), not abstract concepts (`"data analysis"`).
- Always include at least one negative case (`Do NOT use for ...`) when
  the skill could plausibly over-trigger on adjacent intents.

### 3. Draft the body

Body is the operator's manual the agent reads after deciding to apply
the skill. Convention: **open the body with one sentence naming the
paired tool/MCP/capability by its exact symbol** (e.g. *"This skill
drives `run_python` to …"* or *"This skill calls the `deepwiki` MCP
tools `read_wiki_structure` and `ask_question` to …"*). This grounds
the agent in the right tool surface before it reads the procedure.

Use these section types — pick what fits, skip what doesn't:

- **Quick orientation** (1–3 sentences). What this skill enables.
- **The procedure / steps**. Imperative, numbered if order matters.
- **Templates or example invocations**. Show, don't describe.
- **Common pitfalls**. Things the agent should NOT do, with one-line
  rationale each.
- **Output format**. If the skill produces a specific shape (e.g. a
  Markdown table, a JSON object, a Python script), pin it.

Avoid: chatter about "this skill is useful when…" (that belongs in the
description). Avoid generic LLM advice ("be helpful and clear") —
the agent already has that.

### 4. Validate, register, and test

After writing `skills/<name>/SKILL.md`:

```bash
# Restart the agent so it discovers the new skill, then verify:
uv run python app/cli.py list
# Skill should appear under the Skills section.
```

Drive a chat (Streamlit or CLI). Type a phrase that should trigger the
skill. If the agent doesn't call `read_skill_file(name="<name>")`,
the description is too weak — strengthen it and try again.

## Idea matrix — skills that pair with what's already in the workshop

When the user asks "what skills should I write?", offer concrete pairings.
Pick 2–3 based on their interests; don't dump the whole list.

### Skills that pair with `run_python` (Code Interpreter)

| Skill idea | What it does | Triggers on |
|---|---|---|
| `csv-summarizer` | Drives `run_python` to read a CSV blob, compute schema + numeric summaries + null counts, return a Markdown table. | "summarize this CSV", "describe these rows", "what's in this dataset" |
| `regex-tester` | Drives `run_python` to compile a pattern, test against examples, surface groups + edge cases. | "test this regex", "does this pattern match", "regex for X" |
| `units-converter` | Drives `run_python` for unit math, returns canonical SI and original units. | "convert X to Y", "how many … in …" |
| `sql-formatter` | Drives `run_python` (with `sqlparse`) to format/validate SQL, return reformatted query + lint notes. | "format this SQL", "is this query valid" |
| `csv-to-json` | Same with `csv` + `json`. | "convert CSV to JSON", "give me this as JSON" |

### Skills that pair with `browse_web` (Browser)

| Skill idea | What it does | Triggers on |
|---|---|---|
| `web-research-cite` | Browse 2–3 sources, summarize, **always include URL citations**, never paraphrase without a citation. | "research X", "what does the internet say about", "find sources for" |
| `release-notes-extractor` | Browse a GitHub releases page, return a concise table of versions + breaking changes. | "what changed in version", "release notes for", "is X compatible" |
| `pricing-page-reader` | Browse an AWS / vendor pricing page, extract the dollars-per-unit, ignore marketing copy. | "how much does X cost", "AWS pricing for" |
| `docs-section-quoter` | Browse a docs URL, return the exact section the user asked about as a verbatim block + the section anchor. | "show me the section on", "quote the docs for" |

### Skills that pair with MCP servers

| Skill idea | What it pairs with | What it does |
|---|---|---|
| `repo-architecture-explainer` | `deepwiki` | Ask `read_wiki_structure` + `read_wiki_contents` in sequence to produce a 1-paragraph architecture summary of any GitHub repo. |
| `aws-service-comparer` | `aws-knowledge` | Given 2 AWS services, run `aws___search_documentation` for each, return a side-by-side table of (cost model, latency, durability, gotchas). |
| `aws-doc-cite` | `aws-knowledge` | Always cite the exact `aws___read_documentation` URL when answering AWS questions, never from memory. |

### Skills that don't need any tool (pure prompting / formatting)

| Skill idea | What it does |
|---|---|
| `error-triage` | When the user pastes a stacktrace, structure the response as (1) one-line cause, (2) the suspect line, (3) the fix, (4) how to prevent recurrence. |
| `commit-message-author` | When asked for a commit message, follow conventional-commit format, include scope, body wrapping, footer. |
| `meeting-notes-distiller` | When pasted a transcript, return Decisions / Action Items / Open Questions sections. Never paraphrase action items — quote verbatim. |
| `safe-refusal-template` | When the agent must refuse, refuse using a specific tone + offer one constructive alternative + never apologize more than once. |

### Skills that pair with custom drop-in tools

If the user has authored a tool under `tools/`, suggest a skill that
captures **how** to use it well — argument formatting, common error
recovery, when to fall back to a different tool. Examples:

- A `get_weather(city)` tool → a `weather-comparison` skill that calls
  it for N cities, returns a sorted table.
- A `send_email(to, subject, body)` tool gated by HITL → a
  `email-template-author` skill that drafts the body in a tone the user
  has previously approved.

## Description & trigger conventions

The description is a ~3-sentence pitch to the agent's router. It should:

1. **Open with the verb**: "Helps …", "Drives `run_python` to …",
   "Walks the user through …".
2. **Name the trigger surface area**: file types, error patterns, exact
   user phrases, tool names. Be lexical — the router matches words.
3. **End with a negative case** (`Do NOT use for ...`) if there is any
   risk of over-triggering on adjacent intents.

A description without negative cases is fine for very narrow skills
(e.g. `release-notes-extractor`). A description without lexical
triggers is **never** fine.

## Validation checklist (run before declaring done)

**Authoring (always required):**

- [ ] File at `skills/<name>/SKILL.md` (kebab-case `<name>`).
- [ ] Frontmatter has both `name:` and `description:`.
- [ ] Description includes WHEN to use, including ≥ 3 lexical triggers.
- [ ] Description includes ≥ 1 negative case (`Do NOT use for ...`)
      unless the skill is extremely narrow.
- [ ] Body has no "when to use" section.
- [ ] Body opens by naming the paired tool/MCP/capability by symbol.
- [ ] Body is operator-manual style — imperative, concrete, no chatter.

**Live verification (requires a running agent — mark N/A if authoring
offline, in a PR-prep worktree, or in batch):**

- [ ] `uv run python app/cli.py list` shows the skill registered.
- [ ] A test prompt triggers `read_skill_file(name="<name>")`.

If you skipped the live items, note that in the PR description so the
reviewer can run them manually before merge.

## Attaching sub-agents (as `@tool` functions)

The WorkshopAgent is built with `langchain.agents.create_agent` (see
`src/workshop_agent/core/agent.py:139,165`). It does not have a
native sub-agent config surface — and that is fine, because the
workshop already supports a clean pattern: **a sub-agent is just a
`@tool` whose body builds a smaller `create_agent` with a restricted
tool set and custom system prompt**. The main agent calls the
sub-agent the same way it calls any other tool. Drop-in tool
discovery picks it up automatically — no harness changes needed.

Reach for a sub-agent (vs. a skill) when the user's task:

- needs a different tool restriction than the main agent has
  (e.g. a read-only researcher with `browse_web` + a public MCP but
  no `delete_file`);
- chews through a lot of intermediate tool calls whose noise you do
  not want in the main conversation — only the synthesized result
  matters to the caller;
- needs a different system prompt or persona (researcher voice,
  triage voice, code-review voice) that would conflict with the main
  agent's default.

### The pattern

File: `tools/<name>_subagent.py`. The harness loader picks it up at
startup. The decorated function name (e.g. `delegate_to_researcher`)
is what the main agent sees in its tool list — choose it as
carefully as you would any other tool name.

```python
"""Researcher sub-agent exposed as a single @tool.

Builds a smaller create_agent with restricted tools and a researcher
system prompt. The main agent calls delegate_to_researcher(query=...),
the sub-agent runs internally, returns a synthesized string.
"""
from __future__ import annotations

import logging
from typing import Any

from langchain.agents import create_agent as lc_create_agent
from langchain.chat_models import init_chat_model
from langchain_core.tools import tool

logger = logging.getLogger(__name__)

_RESEARCHER_PROMPT = """\
You are a focused research sub-agent. Answer the caller's question in
one round-trip. Return ~300 words synthesizing 2-3 sources. Every claim
must end with a [^N] citation; list sources at the bottom. Refuse
politely if the question requires real-time data you cannot fetch.
"""

_subagent: Any = None


def _get_subagent() -> Any:
    """Lazy-build and cache the sub-agent (init_chat_model is expensive)."""
    global _subagent
    if _subagent is None:
        model = init_chat_model(
            model="us.anthropic.claude-haiku-4-5-20251001-v1:0",
            model_provider="bedrock_converse",
        )
        # Tools the sub-agent is allowed to call. Keep this list TIGHT.
        # Leaving it empty is fine — a pure-prompting sub-agent is still
        # useful for context isolation and persona shaping.
        restricted_tools: list[Any] = []
        _subagent = lc_create_agent(
            model=model,
            tools=restricted_tools,
            system_prompt=_RESEARCHER_PROMPT,
        )
    return _subagent


@tool
def delegate_to_researcher(query: str) -> str:
    """Delegate a focused research question to a sub-agent with a
    researcher persona. Returns a ~300-word synthesis with citations.

    Use when the main conversation should not be polluted by the
    sub-agent's intermediate reasoning, or when a different persona
    is needed than the main agent's default.

    Args:
        query: The research question to investigate.

    Returns:
        The sub-agent's final synthesis as plain text.
    """
    try:
        sub = _get_subagent()
        result = sub.invoke({"messages": [("user", query)]})
        return result["messages"][-1].content
    except Exception as exc:
        logger.exception("Researcher sub-agent failed")
        return f"Researcher sub-agent error: {exc}"
```

### Five rules for sub-agent tools

1. **Filename ends in `_subagent.py`**. Convention only; it makes the
   intent visible to anyone reading `ls tools/`.
2. **Tool name starts with `delegate_to_`**. So when the main agent's
   reasoning trace says "I'll delegate this to X", the call shows up
   as a verb the participant can follow.
3. **Lazy-build and cache the inner agent** in a module-level
   variable. `init_chat_model` does real work; do not pay that cost
   per call.
4. **Tools list is `[]` by default**. Widen only when the sub-agent
   provably needs a tool. A pure-prompting sub-agent (no tools) is
   the highest-leverage shape — it costs one model call and isolates
   the persona.
5. **Fail-soft**: wrap the invoke in try/except and return a string.
   A sub-agent that raises crashes the main agent's tool node and
   wastes a turn.

### HITL gating for free

The sub-agent tool is a regular tool, so it gets HITL gating for
free. Add `delegate_to_researcher` (or whatever you named it) to
`configs/users/<u>.yaml: human_in_the_loop.approval_required_tools`
and the main agent will pause for approval before dispatching to
the sub-agent. This is the right default for sub-agents that could
incur cost (paid Bedrock calls) or side effects.

### Sub-agent ideas worth shipping in this workshop

| Sub-agent | Restricted tool set | What it does |
|---|---|---|
| `delegate_to_researcher` | `[]` (pure prompting) or `browse_web` + an MCP | Synthesizes 2-3 sources, returns citation-backed answer. |
| `delegate_to_triage` | `[]` | Routes the user's request into one of N categories with a one-line rationale. |
| `delegate_to_code_reviewer` | `[]` | Reviews a pasted code block for bugs / style / security; ends with a verdict. |
| `delegate_to_summarizer` | `[]` | Given a long blob (transcript / log / doc), returns Decisions / Action Items / Open Questions. |
| `delegate_to_data_analyst` | `[run_python]` | Drives Code Interpreter to produce a stats summary of pasted CSV data. |

The pattern shines hardest for the first four (no inner tools) —
they buy persona isolation and clean output shape for almost zero
implementation cost.

### Skill vs. sub-agent decision rule

- **Skill** — *"please do X this one time with these instructions"*.
  Cheap, no extra model call, instructions are read by the main
  agent inline. Lives in `skills/<name>/SKILL.md`.
- **Sub-agent tool** — *"go do a chunk of focused work and come back
  with a result; I don't want to see the intermediate steps in the
  main conversation"*. One extra model call per dispatch, but the
  main agent only sees the final string. Lives in
  `tools/<name>_subagent.py`.

When in doubt, start with a skill. Upgrade to a sub-agent only when
the persona/tool-set/noise difference is large enough to justify the
extra model call.

### Validation for a sub-agent tool

In addition to the standard authoring checklist above:

- [ ] File at `tools/<name>_subagent.py`; function decorated with `@tool`.
- [ ] Sub-agent built via `langchain.agents.create_agent` (matching
      the main harness — same API surface).
- [ ] Inner `tools=[]` (or a tight whitelist with rationale).
- [ ] Lazy-build cached in a module-level variable.
- [ ] try/except wraps the inner `.invoke()`; returns a string on error.
- [ ] If the sub-agent could incur cost or side effects, name listed
      under `human_in_the_loop.approval_required_tools` in the
      example user YAML.
- [ ] `uv run python app/cli.py list` shows the sub-agent tool in
      the registry (live verify — N/A if authoring offline).

## PR the skill back to `.claude/skills/` (optional but encouraged)

If the user's skill is broadly useful — not workshop-specific to their
domain — encourage them to PR it so future participants get it for free.

```bash
# From the workshop repo root:
git worktree add /tmp/skill-pr-<name> origin/roi-test-2
cd /tmp/skill-pr-<name>
git checkout -b ws-skills/<name>
mkdir -p .claude/skills/<name>
cp /Users/<you>/path-to/skills/<name>/SKILL.md .claude/skills/<name>/
# If the skill has code examples, put them under reference/:
mkdir -p .claude/skills/<name>/reference
# (copy any standalone files, e.g. example datasets, sample scripts)
git add .claude/skills/<name>/
git commit -m "feat(skill): add <name> skill"
git push -u origin ws-skills/<name>
gh pr create --base roi-test-2 --title "feat(skill): add <name> skill" --body "..."
```

Branch off `roi-test-2`, not `main` — main is stale. PR lands in
`.claude/skills/` so Claude Code can also load and apply it during
future help sessions.

## Common pitfalls when authoring skills

- **Putting "when to use" in the body.** The agent never reads the body
  during routing; the description is what decides.
- **Vague descriptions** like "Helps with data analysis." → the router
  has nothing to latch onto. Name the file extension, the user phrase,
  the tool.
- **Stuffing multiple skills into one.** If you find yourself writing
  "if the user wants X, do A; if Y, do B" — split into two skills with
  separate descriptions.
- **Hidden tool calls in prose**. If a step requires `run_python`,
  say so explicitly: *"Call `run_python` with the following code:"*
  Don't assume the agent will infer.
- **No negative cases in the description** when the skill is at risk
  of over-triggering. The router has no shame.
