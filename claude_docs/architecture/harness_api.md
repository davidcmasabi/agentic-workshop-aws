# WorkshopAgent Harness API

Public API reference for the `WorkshopAgent` façade. Intended audience: UI agent, eval agent, integration tests.

Import path:
```python
from workshop_agent import WorkshopAgent
```

---

## Construction

### `WorkshopAgent.from_env(model_override=None)`

Factory classmethod. Reads `active_user` from `config.yaml`, loads `configs/users/<user>.yaml`, assembles the agent with all configured middleware, memory, tools, MCPs, and skills.

**Parameters**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `model_override` | `str \| None` | No | Override the per-user config model. One of `haiku`, `nova-lite`, `sonnet-4.6`. |

**Returns** `WorkshopAgent`

**Example**
```python
agent = WorkshopAgent.from_env()
agent_sonnet = WorkshopAgent.from_env(model_override="sonnet-4.6")
```

**Notes**
- AgentCore short-term Memory is the only checkpointer — used everywhere, local and deployed. There is NO `MemorySaver` fallback, so sessions always persist and resume in the UI. `aws.agentcore_memory_id` in the per-user YAML must be set; if it is empty, `from_env()` raises `MemoryNotConfiguredError` with instructions to run `terraform apply`.
- Live AWS calls are deferred until the first invocation — importing and constructing the agent does not call AWS, it only requires `aws.agentcore_memory_id` to be present in the user YAML.

---

## Invocation

### `.invoke(message, thread_id="default")`

Synchronous invocation. Blocks until the agent produces a final answer.

**Parameters**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `message` | `str` | Yes | User message text. |
| `thread_id` | `str` | No | Session / conversation identifier. Sanitized to `[a-zA-Z0-9_-]`. Default: `"default"`. |

**Returns** `str` — Final assistant response.

**Example**
```python
answer = agent.invoke("What is Amazon Bedrock?", thread_id="session-1")
print(answer)
```

---

### `.stream(message, thread_id="default")`

Streaming invocation. Returns a generator of typed event dicts. Use this for real-time UI updates.

**Parameters**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `message` | `str` | Yes | User message text. |
| `thread_id` | `str` | No | Session identifier. Default: `"default"`. |

**Returns** `Generator[dict, None, None]`

**Event shapes**

| `type` | Additional keys | Description |
|--------|-----------------|-------------|
| `token` | `content: str` | Assistant token chunk as it streams. |
| `tool_call` | `tool_name: str`, `tool_input: dict` | A tool invocation is starting. |
| `tool_result` | `tool_name: str`, `result: str` | A tool returned a result. |
| `hitl_approval` | `tool_name: str`, `tool_args: dict`, `thread_id: str` | Human approval required. |
| `final_answer` | `content: str` | Complete response text (concatenation of all `token` events). |
| `error` | `message: str` | An unrecoverable error occurred. |

**Example**
```python
for event in agent.stream("Explain EC2 instance types", thread_id="session-1"):
    if event["type"] == "token":
        print(event["content"], end="", flush=True)
    elif event["type"] == "tool_call":
        print(f"\n[calling {event['tool_name']}]")
    elif event["type"] == "final_answer":
        print()  # newline after last token
    elif event["type"] == "error":
        print(f"Error: {event['message']}")
```

---

## Human-in-the-Loop (HITL)

When a `hitl_approval` event is received, the agent is paused. The caller must decide to approve or reject, then resume via `resume_after_hitl`.

### `.resume_after_hitl(thread_id, decision="approve", edited_args=None)`

Resume an agent that was interrupted by a HITL approval request.

**Parameters**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `thread_id` | `str` | Yes | Thread that was interrupted (from `hitl_approval` event). |
| `decision` | `str` | No | `"approve"` or `"reject"`. Default: `"approve"`. |
| `edited_args` | `dict \| None` | No | Modified tool arguments for approve-with-edit decisions. |

**Returns** `str` — Final answer string after resuming.

**Example**
```python
for event in agent.stream("Deploy the app", thread_id="t1"):
    if event["type"] == "hitl_approval":
        # Pause and ask the human
        answer = agent.resume_after_hitl(
            event["thread_id"],
            decision="approve",
        )
        print(answer)
```

**Low-level resume** (for frameworks that control the LangGraph graph directly):
```python
from langgraph.types import Command
agent._agent.invoke(
    Command(resume={"decisions": [{"type": "approve"}]}),
    config={"configurable": {"thread_id": thread_id}},
)
```

---

## Session Management

### `.list_sessions()`

Return all sessions from AgentCore Memory for the current user.

**Returns** `list[dict]` — List of session dicts. Each dict has at minimum a `session_id` key. Returns `[]` when `aws.agentcore_memory_id` is not configured in the user YAML.

**Example**
```python
sessions = agent.list_sessions()
for s in sessions:
    print(s["session_id"])
```

---

### `.get_history(thread_id)`

Return the event history for a specific session.

**Parameters**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `thread_id` | `str` | Yes | Session identifier. |

**Returns** `list[dict]` — Ordered list of event dicts. Returns `[]` when `aws.agentcore_memory_id` is not set in the user YAML.

**Example**
```python
events = agent.get_history("session-1")
for ev in events:
    print(ev)
```

---

## Registry Introspection

### `.registry()`

Return a snapshot of registered tools, MCP servers, and skills.

**Returns** `dict` with keys:

| Key | Type | Description |
|-----|------|-------------|
| `tools` | `list[str]` | Names of all drop-in tools loaded from `tools/`. |
| `mcps` | `list[str]` | Names of MCP servers enabled for this user. |
| `skills` | `list[dict]` | Skill catalogue entries (frontmatter only): `name`, `description`, `path`. |

**Example**
```python
info = agent.registry()
print("Tools:", info["tools"])
print("MCPs:", info["mcps"])
for skill in info["skills"]:
    print(f"  Skill: {skill['name']} — {skill['description']}")
```

---

## Configuration

### Secrets (`.env`)

`.env` holds **only** the two Langfuse secret keys. All other settings live in YAML.

| Variable | Required | Description |
|----------|----------|-------------|
| `LANGFUSE_PUBLIC_KEY` | No | Enables Langfuse tracing when set together with the secret key. |
| `LANGFUSE_SECRET_KEY` | No | Enables Langfuse tracing when set together with the public key. |

### Harness Config (`config.yaml`)

| Key | Default | Description |
|-----|---------|-------------|
| `active_user` | `example-user` | Selects which `configs/users/<name>.yaml` to load. |
| `aws.region` | `us-east-1` | AWS region for all resources. |
| `aws.profile` | `""` | AWS profile; empty = default credential chain / container role. |
| `observability.langfuse.host` | `https://cloud.langfuse.com` | Langfuse server URL (non-secret). |
| `agent.compaction_trigger_messages` | `50` | Summarise conversation when this many messages accumulate. `0` disables compaction. |
| `agent.compaction_keep_messages` | `20` | Number of most-recent messages to retain after compaction. |

### Per-User Config (`configs/users/<user>.yaml`)

```yaml
user_name: example-user
model: haiku            # haiku | nova-lite | sonnet-4.6
aws:                    # fill from: terraform output -raw user_config_yaml
  agentcore_memory_id: ""
  guardrail_id: ""
  guardrail_version: DRAFT
  runtime_arn: ""
capabilities:
  browser: false
  code_interpreter: false
human_in_the_loop:
  enabled: true
  approval_required_tools:
    - deploy_app
    - delete_resource
mcp_servers:
  - deepwiki
skills_enabled: true
observability:
  langfuse:
    enabled: false
```

---

## Model Aliases

| Alias | Bedrock Model ID | Fallback |
|-------|-----------------|---------|
| `haiku` | `us.anthropic.claude-haiku-4-5-20251001-v1:0` | nova-lite |
| `nova-lite` | `us.amazon.nova-lite-v1:0` | haiku |
| `sonnet-4.6` | `us.anthropic.claude-sonnet-4-6-v1:0` | haiku |

---

## Middleware Stack

Middleware is applied in this order on every invocation:

1. **Bedrock Guardrails** (`before_agent`) — blocks harmful input before any LLM spend. Skipped when `aws.guardrail_id` in the user YAML is empty.
2. **Context Compaction** (`before_model`) — summarises old messages when the conversation exceeds `agent.compaction_trigger_messages` (default 50), retaining the most recent `agent.compaction_keep_messages` (default 20). Uses a dedicated haiku summariser to avoid recursive middleware. Disabled when `compaction_trigger_messages: 0`.
3. **Prompt Caching** (`wrap_model_call`) — caches the system prompt + tool definitions via `BedrockPromptCachingMiddleware`.
4. **Model Fallback** (`wrap_model_call`) — automatically retries with the fallback model on provider errors.
5. **Token Tracking** (`after_model`) — logs `input_tokens`, `output_tokens`, `cache_read_input_tokens`, and reasoning block counts.
6. **HITL** (`wrap_tool_call`) — gates destructive tool calls on human approval. Skipped when `enabled: false` or `approval_required_tools` is empty.

---

## Thread ID & Actor ID Sanitization

AgentCore rejects identifiers containing colons, slashes, or dots.

Use `sanitize_id` from `workshop_agent.core.runtime`:
```python
from workshop_agent.core.runtime import sanitize_id
clean = sanitize_id("user@example.com:session/1")
# -> "user_example_com_session_1"
```

Valid pattern: `[a-zA-Z0-9][a-zA-Z0-9_-]*`

Both `thread_id` and `actor_id` are dual-written to `configurable` (visible to tools) and `metadata` (persisted in the checkpointer).

---

## Skill Discovery

Skills are discovered in two phases:

1. **Startup** — `discover_skills()` reads only YAML frontmatter from `skills/*/SKILL.md`. Returns `[{name, description, path}, ...]`.
2. **Inference** — the agent calls `read_skill_file(skill_path)` to load a skill's full body on demand.

The `read_skill_file` tool is path-jailed: it can only read files inside the configured `skills/` directory. Absolute paths, directory traversal (`../`), NUL bytes, and names matching `internal-*` / `admin-*` prefixes are rejected.

---

## MCP Servers

MCP server definitions live in `mcp/mcp_servers.json`. Only servers listed in `user_config.mcp_servers` are connected.

Connection uses `langchain-mcp-adapters` `MultiServerMCPClient.get_tools()` with `transport: streamable_http`. External HTTP(S) URLs only — no local stdio servers.

---

## Error Handling

- All methods return gracefully on missing AWS credentials (errors are lazy — raised only at invocation time).
- `stream()` yields an `error` event on unrecoverable errors rather than raising.
- `list_sessions()` and `get_history()` return `[]` on network/auth failures.
- `build_*` functions return `None` when optional dependencies (langfuse, Bedrock Guardrails SDK) are unavailable.
