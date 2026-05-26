# AgentCore Runtime — SSE Streaming Guide

How the workshop agent delivers token-by-token streaming through AWS Bedrock
AgentCore Runtime, from container to UI.

---

## How it works end-to-end

```
Streamlit UI / remote.py
  │
  │  POST /runtimes/{ARN}/invocations
  │  Accept: text/event-stream          ← opts the proxy into streaming mode
  │  Content-Type: application/json
  │
  ▼
AgentCore Proxy
  │  (passes SSE frames through as they arrive)
  ▼
Container (runtime.py)
  │  returns Starlette StreamingResponse(media_type="text/event-stream")
  │  yields data: {...}\n\n frames from _sse_generator()
  ▼
back to caller as incremental SSE events
```

The `Accept: text/event-stream` header on the **POST request** is the critical
switch. Without it the AgentCore proxy buffers the entire container response
and returns a single JSON blob. With it, each `data:` frame passes through as
it is written.

---

## Container side — `src/workshop_agent/core/runtime.py`

The `BedrockAgentCoreApp` entrypoint returns a Starlette `StreamingResponse`
directly. This bypasses SDK generator-detection logic that breaks under
Python 3.13 + OTEL wrapping:

```python
@app.entrypoint
def agentcore_handler(event: dict, context: Any = None) -> Any:
    from starlette.responses import StreamingResponse

    query = event.get("prompt", "")
    thread_id = sanitize_id(
        event.get("thread_id") or event.get("session_id")
        or getattr(context, "session_id", None) or "default"
    )
    facade = _get_facade()
    return StreamingResponse(
        _sse_generator(facade, query, thread_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
```

`_sse_generator` bridges the sync `WorkshopAgent.stream()` generator into
`data: {...}\n\n` SSE frames:

```python
def _sse_generator(facade, query, thread_id):
    final = ""
    for ev in facade.stream(query, thread_id=thread_id):
        yield f"data: {json.dumps(ev)}\n\n"
        if ev.get("type") == "final_answer":
            final = ev.get("content", "")
    yield f"data: {json.dumps({'statusCode': 200, 'response': final, 'thread_id': thread_id})}\n\n"
```

### Why `StreamingResponse` instead of an async generator

The `BedrockAgentCoreApp` SDK uses `inspect.isgenerator()` /
`inspect.isasyncgenfunction()` to decide whether to stream. Both checks fail
when the function is wrapped by OTEL instrumentation at import time.
`isinstance(result, Response)` is checked first and short-circuits cleanly —
so returning a `StreamingResponse` is the reliable bypass.

---

## Client side — `src/workshop_agent/remote.py`

Both `invoke()` and `stream()` pass the two required parameters to boto3:

```python
resp = client.invoke_agent_runtime(
    agentRuntimeArn=self._user.aws.runtime_arn,
    runtimeSessionId=sanitize_id(thread_id),  # min 33 characters
    payload=payload,
    contentType="application/json",
    accept="text/event-stream",               # ← enables SSE pass-through
)
```

`stream()` then iterates the `StreamingBody` line-by-line via
`_stream_sse_events()`, so token events reach the UI as they arrive:

```python
body = resp.get("response") or resp.get("body")
yield from _stream_sse_events(body)
```

`invoke()` still reads the full body but parses SSE lines via
`_extract_from_sse()` to recover the final answer text.

---

## SSE event schema

Every `data:` line contains a JSON object with a `type` field:

| type | fields | description |
|---|---|---|
| `token` | `content: str` | Incremental assistant token |
| `tool_call` | `tool_name`, `tool_input` | Tool invocation starting |
| `tool_result` | `tool_name`, `result` | Tool result returned |
| `hitl_approval` | `tool_name`, `tool_args`, `thread_id` | Human approval needed |
| `final_answer` | `content: str` | Complete response text |
| `error` | `message: str` | An error occurred |

The final frame is always an envelope:
```json
{"statusCode": 200, "response": "<full answer>", "thread_id": "<id>"}
```

---

## Session ID requirements

AgentCore enforces `runtimeSessionId` format:

- **Minimum 33 characters**, maximum 256
- Pattern: `[a-zA-Z0-9-_]+`
- Dots, colons, and slashes are rejected

`sanitize_id()` in `runtime.py` coerces arbitrary strings to a safe format
but does **not** pad to 33 characters — callers must ensure the raw value is
long enough before sanitization.

---

## IAM permissions required

The runtime execution role (`iam.tf`) must include:

```hcl
"bedrock:InvokeModel",
"bedrock:InvokeModelWithResponseStream",
"bedrock:GetInferenceProfile",
"bedrock:ApplyGuardrail",            # required for guardrail checks
"bedrock-agentcore:InvokeAgentRuntime",
"bedrock-agentcore:GetMemory",
"bedrock-agentcore:CreateEvent",
"bedrock-agentcore:ListEvents",
"bedrock-agentcore:ListSessions",
"bedrock-agentcore:RetrieveMemoryRecords",
```

Missing `bedrock:ApplyGuardrail` produces an `AccessDeniedException` in the
agent logs but does **not** crash the runtime — it logs and continues.

---

## Testing SSE locally (boto3)

```python
import boto3, json, urllib.parse

REGION = "us-east-1"
RUNTIME_ARN = "arn:aws:bedrock-agentcore:us-east-1:<ACCOUNT>:runtime/<NAME>"
SESSION_ID  = "test-session-xxxxxxxxxxxxxxxxxxxxxxxxxxx"  # must be ≥33 chars

client = boto3.Session(profile_name="sb").client("bedrock-agentcore", region_name=REGION)

resp = client.invoke_agent_runtime(
    agentRuntimeArn=RUNTIME_ARN,
    runtimeSessionId=SESSION_ID,
    payload=json.dumps({"prompt": "Hello"}).encode(),
    contentType="application/json",
    accept="text/event-stream",
)

print("Content-Type:", resp.get("contentType"))
for line in resp["response"].iter_lines(chunk_size=32):
    if isinstance(line, bytes):
        line = line.decode()
    if line.startswith("data: "):
        print(json.loads(line[6:]))
```

Expected output:
```
Content-Type: text/event-stream; charset=utf-8
{'type': 'token', 'content': 'Hello'}
{'type': 'token', 'content': '!'}
{'type': 'final_answer', 'content': 'Hello!'}
{'statusCode': 200, 'response': 'Hello!', 'thread_id': 'test-session-...'}
```

---

## Reference

- [AWS docs — Invoke AgentCore Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-invoke-agent.html)
- [AWS docs — Response streaming](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/response-streaming.html)
- [awslabs/agentcore-samples — streaming example](https://github.com/awslabs/agentcore-samples/tree/main/01-features/02-host-your-agent/01-runtime/03-advanced/01-streaming-responses)
