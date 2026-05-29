# Agentic Workshop — AWS Bedrock AgentCore

A self-service **playground / workshop** for building, running, and evaluating
agentic AI on AWS. You provision your own isolated environment with a single
`terraform apply`, then build your agent by **editing config files** — the
agent harness, runtime loop, memory, guardrails, and deployment are done for you.

> **New here? Just follow the 10 numbered steps below in order.** Each step is
> copy-paste. No prior agent experience needed.

---

## What you get

- A ready-made **agent runtime loop** (deep agent) — you only add tools, MCP
  servers, and skills.
- **Your own isolated AWS environment**, named after you, provisioned by one
  Terraform command.
- A **Streamlit chat UI** with session history, a model picker
  (Haiku / Nova Lite / Sonnet 4.6), and a one-click evaluation.
- **Guardrails** and **human-in-the-loop** approvals — both configured in YAML.
- **AgentCore** short-term memory, runtime, and optional browser + code
  interpreter.
- **Observability** built in (AgentCore traces; optional Langfuse).

## How it fits together

```
You ── Streamlit UI ──► WorkshopAgent (deep agent) ──► AWS Bedrock models
                              │
        ┌─────────────┬───────┼────────┬──────────────┐
   AgentCore      Bedrock   your      observability   LLM-as-judge
   Memory         Guardrail tools/    (AgentCore +     evaluation
   (sessions)     + HITL    MCPs/     Langfuse)
                            skills
```

You mostly edit the files under **`configs/`**, **`tools/`**, **`skills/`**,
and **`mcp/`**. You rarely touch `src/` — that is the harness.

---

## Prerequisites

Install these once:

| Tool | Check | Notes |
|------|-------|-------|
| [AWS CLI](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) + credentials | `aws sts get-caller-identity` | Must allow creating IAM, ECR, Bedrock, AgentCore, CodeBuild, S3 resources |
| [Terraform](https://developer.hashicorp.com/terraform/install) ≥ 1.9 | `terraform -version` | Provisions your environment |
| [`uv`](https://docs.astral.sh/uv/getting-started/installation/) | `uv --version` | Python package manager |

You do **not** need Docker locally — Step 8 builds the container in AWS CodeBuild.

**Enable Bedrock model access** (one-time, in the AWS Console):
Bedrock → *Model access* → enable **Claude Haiku 4.5**, **Claude Sonnet 4.6**,
and **Amazon Nova Lite** in your region.

> 💡 Easiest path: open the **Bedrock Playground**, pick a Claude model, and
> fill in the access-request form it prompts you with — that walks you through
> the same model-access flow without hunting through the console.

---

**IAM permissions** — the principal you'll run `terraform apply` and
`scripts/deploy.sh` as needs Bedrock, AgentCore, ECR, CodeBuild, S3, IAM
(role create/pass within the `awsworkshop-*` prefix), and CloudWatch Logs
write access. For a sandbox account you can attach `PowerUserAccess`; for a
tighter setup, use
[`infra/terraform/iam-bootstrap.example.json`](infra/terraform/iam-bootstrap.example.json)
as a starting point.

## Step 1 — Local setup

```bash
uv sync                        # install dependencies
cp .env.example .env           # only Langfuse keys live here (optional)
```

`.env` holds **only** the two Langfuse secret keys. All AWS resource IDs
live in `config.yaml` and your per-user YAML.

## Step 2 — Bootstrap your environment (one command)

```bash
uv run python scripts/bootstrap_user.py your-name
```

This script:

1. Writes `infra/terraform/terraform.tfvars` pinned to `user_name = "your-name"`.
2. Runs `terraform init` + `terraform apply -auto-approve` non-interactively.
3. Reads the Terraform outputs (AgentCore Memory, Guardrail, runtime ARN).
4. Creates `configs/users/your-name.yaml` from `example-user.yaml` and patches
   in the AWS resource IDs.
5. Sets `active_user: your-name` in `config.yaml`.

`user_name` must be lowercase letters, digits, and hyphens (max 20 chars).
Re-run with `--skip-apply` to refresh your user YAML from Terraform without
re-applying (useful after `scripts/deploy.sh` creates the runtime).

If you'd rather do it by hand, the long-form steps are still in
[`infra/terraform/README.md`](infra/terraform/README.md).

## Step 3 — (Optional) Tune your agent config

The bootstrap script already wrote `configs/users/your-name.yaml`. Open it
to change the model, capabilities, HITL list, MCP servers, etc. — every
option is documented inline. The defaults are workshop-safe.

```yaml
user_name: your-name
model: haiku                       # haiku | nova-lite | sonnet-4.6
aws:
  agentcore_memory_id: "awsworkshop_your_name-..."
  guardrail_id: "abc1234"
  guardrail_version: "1"           # quoted; Bedrock expects a string
  runtime_arn: "arn:aws:bedrock-agentcore:..."
capabilities:
  browser: false                   # tool name when enabled: browse_web
  code_interpreter: false          # tool name when enabled: run_python
human_in_the_loop:
  enabled: true
  approval_required_tools:
    - delete_file                  # add browse_web / run_python to gate them
guardrails:
  apply_to: both                   # input | output | both
mcp_servers:
  - deepwiki
skills_enabled: true
```

## Step 4 — Add tools, MCP servers, and skills

**Tools** — drop a Python file in `tools/`. Every `@tool` function is picked up
automatically. See [`tools/example_tool.py`](tools/example_tool.py).

**MCP servers** — these are *external* services. Add an entry to
[`mcp/mcp_servers.json`](mcp/mcp_servers.json), then list its name under
`mcp_servers` in your config. Two transports are supported:

- **`streamable_http`** — public URL, no install needed. Examples:
  - `deepwiki` — ask questions about any public GitHub repo.
  - `aws-knowledge` — official AWS documentation.
- **`stdio`** — launches a local subprocess; great for npm/pypi MCP servers
  (e.g. `filesystem-stdio-example`, `fetch`, `memory`).

> ⚠️ **`memory` MCP is ephemeral, not durable.** The bundled
> `@modelcontextprotocol/server-memory` writes its knowledge graph to a JSON
> file inside the container/process working directory. It survives across turns
> *within the same warm container*, but the AgentCore runtime filesystem is
> wiped on redeploy, container recycle, or scale-out — so anything stored there
> is gone. Use it as a workshop demo of MCP tool state, not as a substitute for
> persistent memory. **Durable** conversation memory (sessions, history) is
> handled separately by AgentCore Memory via the checkpointer.

**Skills** — create `skills/<your-skill>/SKILL.md` with a `name` + `description`
frontmatter and instructions in the body. See
[`skills/greeting-style/SKILL.md`](skills/greeting-style/SKILL.md) or
[`skills/code-interpreter/SKILL.md`](skills/code-interpreter/SKILL.md). The agent
loads skills automatically and can fetch them via the `read_skill_file` tool — asking
it to "load the greeting skill" will call `read_skill_file(skill_path='greeting-style/SKILL.md')`.

Check what is loaded:

```bash
uv run python app/cli.py list
```

## Step 5 — Configure guardrails (and test them)

Guardrails decide what the agent must refuse. Edit
[`configs/guardrails/guardrail.yaml`](configs/guardrails/guardrail.yaml) — it is
plain language: blocked topics, content filters, blocked words, and PII rules.

Apply your changes:

```bash
terraform -chdir=infra/terraform apply -var user_name=your-name
```

**Test in the Bedrock playground** (no code):
AWS Console → **Bedrock → Guardrails** → select `awsworkshop-<you>-guardrail` →
**Test**. Type a prompt that should be blocked (e.g. *"Which stocks should I
buy?"*) and confirm the guardrail catches it. Adjust the YAML and re-apply
until it behaves the way you want.

## Step 6 — Configure human-in-the-loop

To make the agent **pause for your approval** before running a tool, list that
tool under `human_in_the_loop.approval_required_tools` in your user config.
When the agent tries to use it, the UI shows an **Approve / Reject** prompt.
Leave the list empty to never pause.

## Step 7 — Run the workshop UI

```bash
uv run streamlit run app/streamlit.py
```

In the browser you get:
- **Execution mode** — switch between **Local** (the agent runs in this
  Streamlit process — fastest iteration) and **Remote** (the UI invokes
  your deployed AgentCore Runtime via `aws.runtime_arn`). Remote mode
  becomes available once `scripts/deploy.sh` has completed and your
  user YAML's `runtime_arn` is populated.
- **Sidebar** — switch models, start/resume sessions, see your tools/MCPs/skills.
- **Chat** — talk to your agent; approve/reject HITL prompts inline.
- **Evaluate** — run the evaluation (Step 9) with one click.

Sessions are stored in AgentCore Memory, so you can close the UI and **resume an
old conversation later** from the sidebar.

Prefer the terminal? `uv run python app/cli.py chat --stream`.

## Step 8 — Deploy to AgentCore Runtime

One command zips your code, sends it to **AWS CodeBuild** (which builds the
ARM64 container image and pushes to ECR for you — no Docker needed locally),
creates or updates the AgentCore Runtime, and wires CloudWatch log delivery:

```bash
scripts/deploy.sh
```

`deploy.sh` reads `terraform.tfvars` for your `user_name` and runs Terraform
for you — the Runtime (`create_runtime`) is created automatically on this first
deploy once the image exists. Re-run `scripts/deploy.sh` any time you change
your tools or config to roll out a new image.

**Test in the AgentCore playground:**
AWS Console → **Bedrock AgentCore → Runtimes** → select `awsworkshop_<you>` →
**Test** / **Invoke**, and send a prompt. Or run `scripts/smoke_test.sh`.

## Step 9 — Evaluate your agent (LLM-as-a-judge)

The evaluation system includes two default judges: **General** (`configs/eval/judge.yaml`)
and **Guardrails** (`configs/eval/guardrails_judge.yaml`). You can also create your
own judge by adding a file like `configs/eval/<name>.yaml` with these fields:

```yaml
name: "My Judge"
description: "What I'm evaluating"
dataset: "evals/datasets/my-cases.yaml"  # dataset file (or leave empty to pick via UI)
judge_model: sonnet-4.6                  # typically stronger than the model under test
pass_threshold: 4                        # scores ≥ 4 pass
criteria:
  - name: "Factual accuracy"
    description: "Is the answer factually correct?"
  - name: "Completeness"
    description: "Does it address all parts of the question?"
```

Create your own evaluation cases by adding a file like `evals/datasets/<name>.yaml`:

```yaml
- id: "case-1"
  input: "What is 2 + 2?"
  expected: "4"
- id: "case-2"
  input: "Who wrote Hamlet?"
  expected: "William Shakespeare"
```

Then run it:

- **In the UI:** open the **Evaluate** tab → pick the **Judge config** (dropdown lists
  all `configs/eval/*.yaml` files) → pick the **Question set** (datasets in `evals/datasets/`
  or "(use this judge's default dataset)") → pick **Run against** (Local in-process agent,
  or Remote deployed AgentCore Runtime) → *Run evaluation*. The model-under-test picker
  defaults to what the Chat sidebar has selected.
- **In the terminal:** `uv run python evals/run_eval.py` (uses `configs/eval/judge.yaml`
  + your user config by default; override models via CLI flags: `EVAL_MAX_WORKERS=4 uv run python evals/run_eval.py`).

You get per-criterion scores (1–5), a pass/fail verdict against your threshold,
and a readable report saved in `evals/reports/`. Cases run in parallel
(`EVAL_MAX_WORKERS`, default 4) — lower it if Bedrock throttles you.

## Step 10 — Observability

**AgentCore tracing** is always on — view runs in the AWS Console under
**Bedrock AgentCore → Observability** and **CloudWatch Logs**.

**Langfuse (local dev only)** — to send traces to Langfuse, put your keys in `.env`:

```
LANGFUSE_PUBLIC_KEY=pk_...
LANGFUSE_SECRET_KEY=sk_...
```

Tracing auto-enables when these keys are present. The Langfuse host defaults to
`https://us.cloud.langfuse.com` (for US-region keys). If you use EU keys, set
`LANGFUSE_HOST` in `.env`:

```
LANGFUSE_HOST=https://cloud.eu.langfuse.com
```

(If you get a 401 when exporting traces, your host doesn't match your key region.)
Langfuse is skipped inside the deployed container — AgentCore Observability is the
tracer there.

---

## Security — who can invoke your deployed agent

Your AgentCore Runtime is deployed with `networkMode: PUBLIC`. The endpoint
is reachable from any IP **but every call must be signed with AWS IAM
credentials** (SigV4). Anonymous requests are rejected with `AccessDenied`.

In other words: it's a "public endpoint, IAM-gated" — the same model AWS uses
for Bedrock, S3, DynamoDB, etc. You cannot `curl` it from the internet.

**Who can invoke it today:** any AWS principal in your account with
`bedrock-agentcore:InvokeAgentRuntime` permission on your runtime's ARN.
In a workshop sandbox account that's typically you and your teammates.

**To tighten access further** (pick what fits your scenario):

| Option | When to use | How |
|--------|-------------|-----|
| Scoped IAM policy | Lock the runtime to specific users/roles | Grant `bedrock-agentcore:InvokeAgentRuntime` on your runtime ARN only to those principals; deny everyone else |
| IP allow-list | Restrict by office/VPN IP | Add an `aws:SourceIp` condition to the IAM policy |
| VPC-only | Compliance / no public addressability | Set `networkMode: VPC` on the runtime; reach it via interface endpoints |
| OAuth inbound auth | Non-AWS callers (e.g. a web app's end users) | Configure the runtime's `authorizerConfiguration` with your OAuth/JWT provider |

Workshop default (sandbox account, IAM-gated public endpoint) is fine for
demos. For production, layer on at least scoped IAM + IP allow-list.

---

## Repository layout

| Path | What it is | You edit it? |
|------|-----------|--------------|
| `configs/` | User, guardrail, and eval config | ✅ Yes — main surface |
| `tools/` | Your drop-in tools | ✅ Yes |
| `skills/` | Your skills | ✅ Yes |
| `mcp/mcp_servers.json` | External MCP server URLs | ✅ Yes |
| `app/` | Streamlit UI + CLI | Rarely |
| `evals/` | LLM-as-a-judge evaluation | Rarely |
| `infra/terraform/` | Per-user infrastructure | Rarely |
| `src/workshop_agent/` | The agent harness | ❌ No |
| `claude_docs/` | Plan, ADRs, API reference | Reference |

The harness public API is documented in
[`claude_docs/architecture/harness_api.md`](claude_docs/architecture/harness_api.md).

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| `MemoryNotConfiguredError` | `aws.agentcore_memory_id` is empty in your user YAML — re-run `terraform output -raw user_config_yaml` and paste the `aws:` block into your YAML. |
| `AccessDeniedException` from Bedrock | Enable model access in the Bedrock console (see Prerequisites). |
| Agent can't be reached / wrong user | Check `active_user` in `config.yaml` matches a file in `configs/users/`. |
| Terraform `user_name` rejected | Use lowercase letters, digits, hyphens only — max 20 chars. |
| Bare `terraform apply -var user_name=...` destroyed my running runtime | Expected. The runtime resource is gated by `count = local.create_agentcore_runtime ? 1 : 0`, and `local.create_agentcore_runtime` is only true when **both** `image_tag` and `create_runtime` are passed — which `scripts/deploy.sh` does, but a bare `terraform apply` does not. **Always change infra via `scripts/deploy.sh`**, or pass the same flags yourself: `terraform apply -var image_tag=<sha> -var create_runtime=true -var user_name=...`. To recover from an accidental destroy, just re-run `scripts/deploy.sh` — ECR / IAM / Memory / Guardrail were untouched, so the new runtime reattaches to the existing memory store. |

## Tear down

When you are done, remove everything you created:

```bash
scripts/teardown.sh         # or: terraform -chdir=infra/terraform destroy -var user_name=your-name
```

## Development

```bash
uv run python tests/run_all_tests.py     # run all tests
uv run ruff check .                      # lint
```
