---
name: workshop-skill-author
description: Helps a workshop participant author a new skill for their WorkshopAgent under `skills/<name>/SKILL.md`, or a sub-agent under `.claude/agents/<name>.md`. Use when the user, working inside this agentic-workshop-aws repo, asks how to write a skill, add a skill, attach a sub-agent, spawn a researcher/tool-author/deploy-doctor sub-agent, create instructions for their agent, package a recurring prompt as a skill, attach guidance to a specific tool/MCP/capability (`run_python`, `browse_web`, `deepwiki`, `aws-knowledge`, or any custom drop-in), or wants to turn a useful pattern they keep typing into the chat into reusable on-demand instructions. Also use when they ask "what skills should I write for run_python / browse_web / my MCP?", "skill vs sub-agent?", or want to PR a finished skill back to `.claude/skills/` to share with other participants. Do NOT use for editing tools (`tools/*.py`), MCP servers (`mcp/mcp_servers.json`), or harness code (`src/workshop_agent/`).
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

## Attaching sub-agents (`.claude/agents/<name>.md`)

A skill is *prompted instructions the agent reads*. A sub-agent is *a
separate agent process spawned with its own tools and context*. They
solve different problems — reach for a sub-agent when the user's task:

- needs to chew through a lot of intermediate output (research,
  scraping, bulk lookups) and you don't want it polluting the main
  conversation;
- needs a different tool restriction than the main agent has (e.g. a
  read-only researcher with `browse_web` + `deepwiki` but no
  `delete_file`);
- runs independently in parallel — multiple sub-agents fan out, the
  main agent synthesizes.

Sub-agents live at `.claude/agents/<name>.md` (same `.claude/` parent
as skills, sibling folder). Their frontmatter is the routing surface:

```yaml
---
name: workshop-researcher
description: Spawn this sub-agent to perform web/MCP research on a topic
  too noisy for the main conversation. Use when the user asks to
  "research X across multiple sources", "find what the AWS docs +
  GitHub + a few blog posts say about Y", or any task where the
  expected output is a synthesized summary backed by 3+ sources. Do
  NOT use for single-page lookups (use `browse_web` directly) or
  for tasks involving destructive tools.
tools: [browse_web, ask_question, aws___search_documentation, aws___read_documentation]
---

# Workshop Researcher

You are a focused research sub-agent. Your job is to answer the
caller's research question in one round-trip, returning a
~300-word synthesis with inline citations.

[…body: procedure, citation rules, refusal cases…]
```

Same description rules as skills: include WHEN to use, list lexical
triggers, include at least one negative case. `tools:` restricts the
sub-agent to a whitelist — leave it off to inherit the parent's full
toolset.

### Sub-agent ideas worth shipping in this workshop

| Sub-agent | What it does | Tool whitelist |
|---|---|---|
| `workshop-researcher` | Multi-source web/MCP research, returns synthesis with citations. | `browse_web`, `aws___*`, `deepwiki` tools |
| `eval-case-author` | Walks through authoring a new judge eval case for `evals/datasets/<file>.yaml`, ensures it tests one specific behavior. | (no tools needed — pure prompting) |
| `tool-author` | Walks through authoring a new `@tool` under `tools/`, with a Pydantic-typed signature and a Google-style docstring. | (no tools needed) |
| `deploy-doctor` | Diagnoses a failed `scripts/deploy.sh` by reading CodeBuild logs and ECR state, suggests the fix. | `aws___*` MCP + shell |
| `teardown-doctor` | Walks through the manual CloudWatch Logs delivery-chain cleanup that the current `teardown.sh` doesn't handle. | (no tools needed) |

### Authoring flow for a sub-agent (mirrors the skill flow)

1. **Purpose in one sentence** — and the parent agent should be able to
   say "I'll dispatch this to X" naturally.
2. **Tool whitelist** — pick the minimum. A sub-agent with `tools: []`
   plus prompted reasoning is often enough; only widen when the task
   actually needs the tool.
3. **Description with WHEN** — same rules. The router decides whether
   to dispatch based on this string alone.
4. **Body as operator's manual** — what the sub-agent does on every
   call. Be explicit about output shape — the main agent has to parse it.

### Skill vs. sub-agent decision rule (when in doubt)

- If the task is *"please do X this one time with these instructions"* →
  **skill**. Cheap, no context isolation, lives in `skills/`.
- If the task is *"go do a chunk of work and come back with a result;
  I don't want to see the intermediate steps"* → **sub-agent**. Lives
  in `.claude/agents/`.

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
