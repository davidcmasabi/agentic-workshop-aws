---
name: agentcore-long-term-memory
description: Use when the workshop participant wants the agent to remember information about them across sessions, asks how to turn on cross-session memory, mentions remembering preferences or facts, configures the memory.long_term block in their user YAML, or hits an issue with the recall_memory / remember tools.
---

# AgentCore Long-Term Memory

This skill explains the **`memory.long_term`** extension in this workshop
harness. Short-term session memory is wired by default — every conversation
is checkpointed to AgentCore Memory and the participant can resume it from
the sidebar. Long-term memory is the next layer up: durable facts and
preferences that survive across sessions and across users-of-the-same-user.

When this skill applies, walk the participant through the three things
below, in order: the **flag**, the **tools**, the **smoke test**.

---

## 1. What it does

When `memory.long_term.enabled: true`, the harness does two extra things at
start-up:

1. Provisions built-in extraction strategies on the participant's existing
   AgentCore Memory resource (idempotent — re-runs are no-ops). Supported
   built-ins: `user_preference`, `semantic`, `summary`.
2. Auto-registers two tools the agent can call:
   - `remember(fact)` — appends an event to a dedicated long-term session,
     which AgentCore extracts into the configured namespaces.
   - `recall_memory(query)` — semantic-searches the user's durable
     namespaces (`user_preference` + `semantic`) for the top-k matches.

Everything is scoped by the sanitised `user_name` (= `actor_id`), so two
workshop participants never see each other's memories.

The Terraform `aws_bedrockagentcore_memory` resource intentionally does
**not** model strategies, so they are attached at harness start-up via the
AgentCore SDK. The participant does not run any extra Terraform.

## 2. When to use it

Use this skill whenever the participant:

- Says "I want my agent to remember X across sessions."
- Edits or asks about the `memory.long_term` block in
  `configs/users/<name>.yaml`.
- Wants the agent to greet them by name on a fresh session.
- Hits a `recall_memory failed` or `remember failed` tool result, or
  wonders why a recall returns "No long-term memories matched."
- Asks whether session memory and long-term memory are the same thing
  (they are not — session memory is per-thread; long-term spans threads).

Do **not** use this skill for plain short-term session resume — that is
handled automatically by AgentCoreMemorySaver and is already wired in.

## 3. The one config flag

Open `configs/users/<your-name>.yaml` and set:

```yaml
memory:
  long_term:
    enabled: true                # the master switch
    strategies:                  # any subset of these three built-ins
      - user_preference
      - semantic
      - summary
    namespace_prefix: ""         # leave empty to default to user_name
    top_k: 3                     # max records returned per recall_memory
```

Then restart the UI / CLI. On the first invocation after enabling, the
harness will attach the requested strategies. You will see log lines like:

```
long_term: attached 'user_preference' strategy (namespace=ws-memory/user_preference/{actorId}).
long_term: attached 'semantic' strategy (namespace=ws-memory/semantic/{actorId}).
long_term: strategy 'summary' already present, skipping.
```

## 4. The tool surface the agent gets

| Tool | Args | What it does |
|------|------|--------------|
| `remember` | `fact: str` | Save a short factual statement about the user. Use for stable preferences ("vegetarian", "prefers Rust"), not chit-chat. |
| `recall_memory` | `query: str` | Search the user's durable memory. Returns up to `top_k` formatted snippets, or `"No long-term memories matched."` |

Both tools wrap their bodies in `try / except` and return error strings, so
the agent can self-correct on failure. Add them to
`human_in_the_loop.approval_required_tools` if you want approval gates.

## 5. Terraform changes

None required. IAM already grants the runtime role
`bedrock-agentcore:CreateEvent`, `RetrieveMemoryRecords`, `ListEvents`, and
`GetMemory` — those four are everything `remember` and `recall_memory`
need. The memory execution role already has `bedrock:InvokeModel`, which
is what the async extractors use.

If a participant ever needs to wipe long-term records, they can delete the
strategies in the AWS console (Bedrock AgentCore → Memory → Strategies) or
destroy and recreate the memory resource via `terraform apply`.

## 6. Smoke test recipe (3 minutes)

Run this end-to-end after flipping the flag.

```bash
# Session 1 — teach the agent something.
uv run python app/cli.py chat --thread sess-1
> Please remember that my favorite programming language is Rust.

# Wait ~60s for async extraction (the extractor is not synchronous).

# Session 2 — fresh thread, ask the agent to recall.
uv run python app/cli.py chat --thread sess-2
> Could you check your long-term memory and remind me what my favorite
  programming language is?
```

Expected: the agent calls `recall_memory`, gets a hit, and answers "Rust".
A first run inside a brand-new memory may need a second nudge — extraction
runs asynchronously and the first record only appears after the first
`create_event`.

If the recall returns nothing:

1. Check the logs — was the `remember` tool actually called in session 1?
2. Did you wait long enough? Extraction is usually under a minute but is
   not guaranteed synchronous.
3. Are the strategies live? `aws bedrock-agentcore-control list-memory-strategies --memory-id <id>` should list `ws_user_preference` and `ws_semantic`.

## 7. Common gotchas

- `summary` strategy requires `{sessionId}` in its namespace, so summary
  records are scoped per-thread. `recall_memory` therefore only queries
  the `user_preference` and `semantic` namespaces.
- AgentCore Memory names cannot contain hyphens. The harness already
  converts `ws-memory` → `ws_memory` for the resource name; namespaces use
  the raw `user_name` unchanged.
- The first agent boot after enabling the flag is slower (~5–10 s) while
  the strategies attach. Subsequent boots short-circuit on
  `get_memory_strategies`.
- AgentCore's `retrieve_memories` does not support `*` wildcards in
  namespaces. The harness expands `{actorId}` for you, so do not paste
  literal `{actorId}` into a config field.
