---
name: dynamodb-ledger-tool
description: Use when the workshop agent needs an auditable, queryable record of what it did — tool calls it ran, HITL approvals, guardrail blocks, key user messages — backed by a per-user DynamoDB table. Triggers when the participant says "log my agent's actions", "give me an audit trail", "show me what tools ran last session", or asks how to persist event history beyond AgentCore Memory.
---

# DynamoDB Ledger Tool

The ledger gives your agent a small, opinionated audit log. It is two
drop-in tools (`record_event`, `query_ledger`) writing to one per-user
DynamoDB table. Provisioned by Terraform, gated by a single config flag,
and capped at workshop-friendly cost by TTL and on-demand billing.

This is intentionally separate from AgentCore Memory: memory is for the
agent's *working context*, the ledger is for the *operator's audit trail*.

## When you reach for this

- You want to answer "what did the agent do for me last Tuesday?" weeks later.
- You need a paper trail for HITL: who approved which tool call, when.
- You need to verify a guardrail actually fired during a problem session.
- You want a structured, queryable feed of events without standing up
  CloudWatch Logs Insights queries.

## When NOT to reach for this

- Conversation state for the next turn — that is AgentCore Memory's job.
- High-volume per-token telemetry — use OTEL / X-Ray traces; the ledger
  is meant for ~tens-to-hundreds of entries per session, not thousands.
- Cross-user analytics — each user has their own table; this is on
  purpose for blast-radius reasons in the workshop.

## How it is wired in

| Piece            | File                                       |
|------------------|--------------------------------------------|
| Tools            | `tools/ledger.py`                          |
| Infrastructure   | `infra/terraform/ledger.tf`                |
| Runtime IAM      | inline policy attached in `ledger.tf`      |
| Container env    | merged into `runtime.tf` when enabled      |
| User config      | `ledger:` block in `configs/users/<you>.yaml` |
| Bootstrap patch  | `scripts/bootstrap_user.py` fills `table_name` |

## Table schema

One DynamoDB table per workshop user, named `awsworkshop-<user>-ledger`.

| Attribute        | Type | Purpose                                                              |
|------------------|------|----------------------------------------------------------------------|
| `pk` (HASH)      | S    | `USER#<user_name>` — partitions by user, never hot-key across users  |
| `sk` (RANGE)     | S    | `SESSION#<session>#TS#<iso_ts>#<rand>` — time-sorted, dedupe-safe    |
| `user_id`        | S    | Convenience copy of the user                                         |
| `session_id`     | S    | Convenience copy of the session id                                   |
| `action`         | S    | One of: `tool_called`, `tool_approved`, `tool_rejected`, `guardrail_tripped`, `message_sent`, `custom` |
| `tool_name`      | S    | Tool involved, when relevant                                         |
| `request_digest` | S    | Truncated request payload (500 char cap, suffix marks the trim)      |
| `response_digest`| S    | Truncated response payload (same rules)                              |
| `trace_id`       | S    | Optional correlation id you can plug into traces                     |
| `timestamp`      | S    | ISO-8601 UTC, millisecond precision                                  |
| `expires_at`     | N    | Epoch seconds — DynamoDB TTL deletes the row automatically           |

Why this shape:

- `pk = USER#…` keeps every workshop participant on their own logical
  partition. Two participants writing at the same moment never contend.
- `sk` interleaves session + ISO timestamp + 8-char uuid suffix. The ISO
  timestamp makes `ScanIndexForward=False` give you newest-first results
  with zero post-processing; the suffix makes sub-millisecond writes safe.
- A `begins_with(sk, "SESSION#<session>#")` query reads a whole session
  in one Query — no GSI required, single-table stays single-table.
- TTL on `expires_at` is the simplest cost guard there is. No background
  cleanup job, no cron, no Lambda.

## Terraform diff (what `ledger.tf` adds)

```hcl
variable "enable_ledger" {
  type    = bool
  default = false
}

resource "aws_dynamodb_table" "ledger" {
  count        = var.enable_ledger ? 1 : 0
  name         = "${local.name_prefix}-ledger"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"
  attribute { name = "pk" type = "S" }
  attribute { name = "sk" type = "S" }
  ttl { attribute_name = "expires_at"  enabled = true }
}

resource "aws_iam_role_policy" "ledger_access" {
  count = var.enable_ledger ? 1 : 0
  role  = aws_iam_role.runtime.id   # the existing runtime role
  policy = data.aws_iam_policy_document.ledger_access[0].json
}
```

And the IAM grants attached to the runtime role:

```hcl
actions = [
  "dynamodb:PutItem",
  "dynamodb:GetItem",
  "dynamodb:Query",
  "dynamodb:UpdateItem",
  "dynamodb:DescribeTable",
]
resources = [aws_dynamodb_table.ledger[0].arn]   # this user only
```

`runtime.tf` is extended with three env vars so the deployed container
does not need to re-read YAML:

```hcl
LEDGER_ENABLED    = "true"
LEDGER_TABLE_NAME = local.ledger_table_name
LEDGER_TTL_DAYS   = "30"
```

Apply it:

```bash
terraform -chdir=infra/terraform apply \
  -var user_name=<you> \
  -var enable_ledger=true
```

## Tool surface

Both tools live in `tools/ledger.py` and are auto-registered by the
harness on startup. Confirm with `uv run python app/cli.py list`.

### `record_event` — append one entry

```python
record_event(
    session_id="thread-abc",
    action="tool_called",       # see allowed list above
    tool_name="word_count",
    request='{"text":"hello world"}',
    response="The text contains 2 word(s).",
    trace_id="trace-xyz",       # optional
)
# -> "Recorded 'tool_called' (tool=word_count, session=thread-abc) in ledger."
```

### `query_ledger` — read recent entries back

```python
query_ledger(session_id="thread-abc", action="tool_called", limit=20)
# -> JSON array of items, newest first, or
#    "No ledger entries matched." when empty.
```

Both tools fail soft: an AWS error becomes a short status string the
agent can react to, never an uncaught exception.

## IAM gotchas

- **The runtime role is the only principal granted access.** If you want
  to read the table from your laptop with `aws dynamodb scan`, you are
  using your SSO/CLI identity, not the runtime role. Either add a
  separate read grant to your dev role or accept that "operator reads"
  go through the agent (i.e., `query_ledger`).
- **The grant is scoped to *this user's* table ARN.** No wildcard. Do
  not refactor it to `arn:aws:dynamodb:*:*:table/awsworkshop-*` just to
  share — that would let one workshop user write to another's table.
- **TTL deletion is eventually consistent and does not emit a stream by
  default.** If you ever want a hook on expiry, enable DynamoDB Streams
  on the table — it is not on in this skill.
- **PutItem is idempotent only by `(pk, sk)`** and our `sk` includes a
  random suffix, so two `record_event` calls with the exact same args
  are *not* deduped. That is by design — they are different events at
  different instants — but be aware if you wrap this in a retry loop.

## Smoke test

After `terraform apply` succeeds:

```bash
# 1. Confirm both tools are registered
uv run python app/cli.py list | grep -E "record_event|query_ledger"

# 2. Write something from a chat
uv run python app/cli.py chat
> Please record an event with action=message_sent and session=smoke-1.
> Now query the ledger for session smoke-1.

# 3. Cross-check in DynamoDB directly
aws dynamodb scan \
  --table-name awsworkshop-<you>-ledger \
  --max-items 5 \
  --region us-east-1
```

You should see one item with `pk = USER#<you>`, an `sk` starting with
`SESSION#smoke-1#TS#`, and `expires_at` ~30 days in the future.

## Cost and TTL guidance

- **On-demand billing** means idle is free. A workshop user who never
  writes a row pays $0 storage and $0 RU for the table itself.
- **Per-write cost** at the time of writing is ~$1.25 per million write
  units. A workshop session producing ~50 events costs fractions of a cent.
- **TTL = 30 days** is plenty for a workshop; the typical participant
  destroys their account a week later. Bump to 90+ for a real
  observability use case, drop to 7 for a short-lived demo.
- **Watch the digest cap**. The 500-char truncation in `_digest()` keeps
  large LLM responses from inflating storage. If you bump it, watch
  DynamoDB's 400 KB per-item limit — the item is small without big
  request/response blobs.

## Followups that did not make this PR

- Auto-instrument the harness so every tool call is recorded without
  the agent having to choose to call `record_event`. The clean
  implementation is a middleware that wraps `ToolNode` and emits an
  event on enter/exit + a `tool_approved` / `tool_rejected` on the HITL
  branch. Worth doing once a second use case proves out; not worth the
  harness churn for a single feature.
- A `purge_session` tool for compliance-driven deletion. Today the only
  delete path is the 30-day TTL.
- A second GSI (`USER#…` partition, `TS#…` sort) for fast cross-session
  "show me the last 50 events for this user". Skipped because the
  dominant query in workshop is per-session — adding the index doubles
  write cost for a marginal read.
