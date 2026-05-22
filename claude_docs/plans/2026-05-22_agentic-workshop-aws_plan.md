# Plan: Agentic Workshop on AWS Bedrock AgentCore

- **Date:** 2026-05-22
- **Author:** Claude Code (with `agent-building` skill)
- **Status:** Draft — awaiting review

## Context

OpsFleet needs a **playground / demo workshop** for a client. Participants —
some non-technical — should be able to build, run, evaluate, and deploy their
own agentic AI on AWS with minimal friction. The repo must:

- Provide the **harness** (agent runtime loop, middleware, deployment) so
  participants only add tools, MCP servers, skills, and config.
- Be **multi-tenant by config**: one codebase deploys an isolated environment
  per participant, keyed to their **user name / id**, each on its own DNS.
- Be **guided**: a walkthrough guide tells participants exactly where to edit,
  how to test guardrails in the Bedrock console playground, and how to test
  the agent in the AgentCore playground.

Engineering standards: Python 3.11+, `uv`, Ruff, mypy, pytest, Google-style
docstrings, functions ≤20 lines. Agent patterns follow the `agent-building`
skill — `references/*.md` files are **mandatory reading before implementing
each feature** and are cited per phase below.

## Goals

1. **Agent harness** — a deep-agent runtime loop (`create_agent` + middleware)
   that participants extend without touching harness code.
2. **Extensibility** — drop-in `tools/`, `skills/`, `mcp/` folders with a
   `list` command to enumerate what is registered.
3. **Guardrails + HITL** — managed Bedrock Guardrails configured via YAML,
   plus human-in-the-loop approval tools for destructive actions.
4. **AgentCore integration** — Runtime, short-term Memory, and flag-gated
   Browser and Code Interpreter.
5. **Observability** — AgentCore observability by default, optional Langfuse
   via a flag.
6. **Streamlit UI** — sidebar session management, model picker (Haiku /
   Nova Lite / Sonnet 4.6).
7. **Evaluation** — LLM-as-a-judge run by editing one YAML file, written for
   non-technical users.
8. **Per-user infra** — a single `terraform apply` provisions a participant's
   isolated environment, including their own DNS name.
9. **Walkthrough guide** — `README.md` becomes a numbered, copy-paste guide.

**Success criteria:** a participant clones the repo, runs `terraform apply`
with their user id, edits config, runs the Streamlit UI locally, deploys to
AgentCore, and runs an eval — without editing harness Python.

## Non-goals

- Production hardening for external end users (this is a workshop/demo).
- A shared multi-tenant *runtime* — isolation is achieved by deploying a
  **separate stack per user**, not by tenant-routing inside one runtime.
- Building a custom model gateway; models are called directly via Bedrock.

## Architecture

### High-level

```
Participant ── Streamlit UI ──┐
                              │  (local dev: localhost; deployed: per-user DNS)
                              ▼
                    AgentCore Runtime  ◄── deploy.sh / Terraform
                              │
                    workshop_agent (deep agent)
        ┌─────────────────────┼─────────────────────┐
   create_agent          middleware stack        config.yaml
   + tools/MCP/skills    (caching, fallback,     + per-user config
                          token-track, HITL,
                          guardrails)
                              │
        ┌──────────┬──────────┼───────────┬──────────────┐
   AgentCore   Bedrock     Optional:    Observability   Eval
   Memory      Guardrails  Browser +    AgentCore obs    LLM-as-judge
   (short-term)            Code Interp. + Langfuse flag  (judge.yaml)
```

### Key technology choices

| Concern | Choice | Rationale |
|---------|--------|-----------|
| Agent loop | `create_agent` (deep agent) + middleware | Skill standard; middleware gives caching/HITL/guardrails for free |
| Models | `init_chat_model(..., model_provider="bedrock_converse")` | Haiku, Nova Lite, Sonnet 4.6 selectable by config |
| Runtime | AgentCore Runtime | Managed; pairs with AgentCore Memory/Browser/Code Interpreter |
| Memory | AgentCore short-term Memory (checkpointer) | Per-session continuity; `MemorySaver` for local dev |
| Guardrails | Bedrock Guardrails (managed), YAML-driven | Testable in Bedrock console playground; no custom regex |
| HITL | `@wrap_tool_call` middleware, YAML-listed tools | Approval gates for destructive actions |
| Observability | AgentCore observability + optional Langfuse | Flag `observability.langfuse.enabled` |
| Browser / Code Interp. | AgentCore Browser / Code Interpreter, flag-gated | `capabilities.browser` / `capabilities.code_interpreter` |
| UI | Streamlit | Sidebar sessions + model picker |
| Eval | LLM-as-a-judge, `configs/eval/judge.yaml` | One file, plain-language criteria |
| Infra | Terraform, per-user workspace/stack | `user_name` variable drives all resource names + DNS |

### Multi-tenant / per-user isolation

Isolation is **deploy-time**, not request-time. Every AWS resource name is
prefixed `awsworkshop-{user_name}-` and Terraform is run per user
(`-var user_name=...` or per-user workspace). This gives each participant a
fully separate Runtime, Memory store, Guardrail, IAM role, and DNS record.
Within the agent, `actor_id` / `thread_id` are still written to **both**
`configurable` and `metadata` on every invoke (skill rule) so session history
is correctly owned. See `references/multi-tenant.md` and
`references/agent-design.md` ("Multi-tenant session isolation").

### Repository layout (target)

```
agentic-workshop-aws/
├── README.md                       # Walkthrough guide (living doc)
├── CLAUDE.md / .claude/             # Project Claude config (+ future skills)
├── pyproject.toml / uv.lock         # uv, pinned direct deps
├── .python-version / .env.example
├── .dockerignore
├── config.yaml                      # Harness defaults
├── configs/
│   ├── users/<user>.yaml            # Per-user: id, model, capability flags
│   ├── guardrails/guardrail.yaml    # Guardrail policy (plain language)
│   └── eval/judge.yaml              # LLM-as-judge criteria (non-technical)
├── src/workshop_agent/
│   ├── agent.py                     # create_agent assembly + invocation
│   ├── runtime.py                   # AgentCore Runtime entrypoint
│   ├── config.py                    # Pydantic Settings + YAML loader
│   ├── schemas.py                   # All Pydantic models
│   ├── prompts.py                   # System prompts
│   ├── middleware.py                # caching, fallback, token-track, guardrail, HITL
│   ├── tools.py                     # Built-in tools + tool registry
│   ├── mcp_loader.py                # Load MCP servers from mcp/
│   ├── skills.py                    # Skill discovery (frontmatter)
│   ├── memory.py                    # AgentCore Memory / MemorySaver selection
│   ├── guardrails.py                # Bedrock Guardrails wiring
│   ├── hitl.py                      # HITL approval tools
│   ├── observability.py             # AgentCore obs + Langfuse flag
│   ├── capabilities.py              # Browser + Code Interpreter (flag-gated)
│   └── registry.py                  # `list` command: tools / MCPs / skills
├── tools/example_tool.py            # Drop-in user tools
├── skills/example-skill/SKILL.md    # Drop-in user skills
├── mcp/mcp_servers.json             # MCP server definitions
├── app/
│   ├── streamlit.py                 # Workshop UI
│   └── cli.py                       # Local CLI / debug runner
├── evals/
│   ├── datasets/example.jsonl
│   ├── judges/judge.py              # LLM-as-judge implementation
│   ├── run_eval.py
│   └── reports/.gitkeep
├── infra/terraform/
│   ├── main.tf / variables.tf / outputs.tf
│   ├── agentcore.tf                 # Runtime + Memory
│   ├── guardrails.tf                # Bedrock Guardrail
│   ├── dns.tf                       # Route53 per-user record
│   └── terraform.tfvars.example
├── scripts/
│   ├── deploy.sh / teardown.sh / smoke_test.sh
└── tests/
    ├── run_all_tests.py
    └── {concept}/test_*.py
```

## Implementation Steps

Each phase ends with tests and a doc/README update. Reference files in **bold**
must be read before implementing that phase.

### Phase 0 — Repo scaffolding ✅ (this commit)
`.gitignore`, `CLAUDE.md`, `.claude/settings.json`, `README.md` skeleton,
`claude_docs/` (templates, this plan). Repo created private under `Opsfleet`.

### Phase 1 — Project skeleton & config
- `pyproject.toml` (pinned direct deps: `langchain`, `langchain-aws`,
  `langgraph`, `langgraph-checkpoint-aws`, `bedrock-agentcore`, `boto3`,
  `streamlit`, `pydantic`), `.python-version`, `.env.example`, `.dockerignore`.
- `config.py`: `AgentConfig(BaseSettings)` + YAML loader; `config.yaml`.
- `configs/users/example-user.yaml`: `user_name`, `model`, capability flags.
- **Read:** `references/production-agent-template.md`, `references/maturity-matrix.md`.

### Phase 2 — Agent runtime loop (deep agent)
- `agent.py`: `create_agent` with model from `init_chat_model`
  (`bedrock_converse`), system prompt from `prompts.py`, middleware list.
- `tools.py` + `registry.py`: built-in tools + dynamic loading of `tools/`.
- `runtime.py`: AgentCore Runtime entrypoint; `app/cli.py` for local runs.
- Model picker maps `haiku | nova-lite | sonnet-4.6` to Bedrock model IDs.
- **Read:** `references/agent-design.md`, `references/tools-and-runtime.md`,
  `references/production-agent-template.md`.

### Phase 3 — Middleware stack
Order: input guardrail → `BedrockPromptCachingMiddleware` → `ModelFallbackMiddleware`
→ token tracking (`@after_model`) → HITL → output guardrail.
- **Read:** `references/prompt-caching.md`, `references/resilience.md`,
  `references/guardrails.md`, `references/hitl.md`.

### Phase 4 — Memory
- `memory.py`: AgentCore short-term Memory checkpointer when
  `AGENTCORE_MEMORY_ID` is set, else `MemorySaver`. Dual-write `actor_id`.
- **Read:** `references/memory.md`, `references/agentcore-deployment.md`.

### Phase 5 — Extensibility: tools, MCPs, skills
- `mcp_loader.py`: load MCP servers from `mcp/mcp_servers.json`.
- `skills.py`: frontmatter-only skill discovery from `skills/`.
- `registry.py`: `list` command enumerating tools / MCPs / skills (CLI + UI).
- **Read:** `references/mcp.md`, `references/skills-composition.md`.

### Phase 6 — Guardrails & HITL
- `guardrails.py`: build/attach a Bedrock Guardrail from
  `configs/guardrails/guardrail.yaml` (plain-language policy).
- `hitl.py`: `@wrap_tool_call` approval gate; tools requiring approval listed
  in user config. UI surfaces approve/reject.
- **Read:** `references/guardrails.md`, `references/hitl.md`.

### Phase 7 — Optional capabilities (flag-gated)
- `capabilities.py`: AgentCore Browser session and Code Interpreter, enabled
  by `capabilities.browser` / `capabilities.code_interpreter` flags.
- **Read:** `references/tools-and-runtime.md`,
  `references/agentcore-deployment.md`.

### Phase 8 — Observability
- `observability.py`: AgentCore observability always on; Langfuse enabled by
  `observability.langfuse.enabled` flag (keys from `.env`).
- **Read:** `references/observability.md`.

### Phase 9 — Streamlit UI
- `app/streamlit.py`: chat view; sidebar = session list / new / switch +
  model picker (Haiku / Nova Lite / Sonnet 4.6) + capability/skill/MCP list.
- Streaming responses; HITL approve/reject inline.
- **Read:** `references/streaming.md`.

### Phase 10 — Evaluation (LLM-as-a-judge)
- `configs/eval/judge.yaml`: plain-language criteria + dataset path.
- `evals/judges/judge.py` + `evals/run_eval.py`: run dataset, score, write
  `evals/reports/`. CLI + UI trigger; results readable by non-technical users.
- **Read:** `references/evals.md`, `references/judge-production.md`.

### Phase 11 — Terraform per-user infra
- `infra/terraform/`: `user_name` variable prefixes all resources; provisions
  AgentCore Runtime + Memory, Bedrock Guardrail, IAM role, Route53 DNS record.
- `scripts/deploy.sh` / `teardown.sh` / `smoke_test.sh`.
- Goal: `terraform apply -var user_name=<you>` → full environment + DNS.
- **Read:** `references/agentcore-deployment.md`, `references/aws-deployment.md`,
  `references/resource-naming.md`; `terraform-skill`.

### Phase 12 — Walkthrough guide & tests
- `README.md`: numbered walkthrough — prerequisites, `terraform apply`,
  configure agent, add tools/MCPs/skills, configure guardrails + **test in the
  Bedrock console playground**, configure HITL, run Streamlit, deploy +
  **test in the AgentCore playground**, run an eval, view traces.
- `tests/run_all_tests.py` + per-concept tests (independently runnable).
- **Read:** `references/testing.md`, `references/validation-checklist.md`.

### Phase 13 — Validation & final review
- Run the 42-point `references/validation-checklist.md`.
- Spawn a fresh `code-reviewer` sub-agent for the Final Review Pass.

## Risks & Mitigations

| Risk | Impact | Mitigation |
|------|--------|------------|
| Non-technical users blocked by AWS setup | Workshop stalls | One `terraform apply`; prerequisites checklist; sensible defaults |
| Per-user resource name collisions | Deploy fails / cross-talk | `awsworkshop-{user_name}-` prefix everywhere; validate user_name regex |
| Bedrock model/region access not enabled | Agent calls fail | Guide includes model-access enablement step; preflight check in `deploy.sh` |
| Cost overrun from many user stacks | Budget | `teardown.sh`; required cost tags; document teardown in guide |
| AgentCore resource naming regex violations | Deploy fails | Follow `references/agentcore-deployment.md` naming rules |
| Langfuse keys leaking | Security | Flag-gated, keys only via `.env`, never committed |
| Guardrail too strict/loose for demos | Poor UX | YAML-driven; documented Bedrock playground test loop |
| Cheap model (Haiku/Nova) mis-uses tools | Poor demo | Prompt discipline per skill (docstrings, examples) before escalating |

## Open Questions

1. **AWS account model** — one shared Opsfleet account with per-user resource
   prefixes, or one account per participant? (Plan assumes shared account +
   prefixes.)
2. **DNS** — is there an existing Route53 hosted zone to create per-user
   records under? Need the zone name/id.
3. **Workshop scale** — expected number of concurrent participants? Affects
   Bedrock quota and cost planning.
4. **Eval datasets** — provide a generic example dataset, or domain-specific
   to the client's use case?
5. **Auth on deployed UIs** — should per-user Streamlit URLs be protected
   (Cognito / basic auth), or open within a trusted network?
