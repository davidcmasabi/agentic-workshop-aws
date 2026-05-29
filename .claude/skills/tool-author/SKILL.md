---
name: tool-author
description: Helps a workshop participant author a new custom tool for their WorkshopAgent as a `@tool`-decorated function under `tools/<name>.py`. Use when the user, working inside this agentic-workshop-aws repo, asks to "add a tool", "write a custom tool", "write an @tool function", wants help with their tool's signature, types, or Google-style docstring, asks "why isn't my tool being called?", "my tool isn't firing", "format my tool's signature", or wants to gate a tool behind HITL approval. Also triggers when the user pastes a function they want to turn into a workshop tool. Do NOT use for editing MCP servers (`mcp/mcp_servers.json` — separate concern), authoring skills (`skills/<name>/SKILL.md` — use workshop-skill-author), or modifying the harness under `src/workshop_agent/`.
---

# Tool Author

A workshop tool is a Python function decorated with LangChain's
`@tool` from `langchain_core.tools`, dropped under `tools/<name>.py`.
The harness scans every `*.py` file in `tools/` at startup and
registers every `@tool`-decorated function — no harness code edits
needed. Read `tools/example_tool.py` first as the canonical template
before authoring anything new.

## Anatomy of a workshop tool

```python
# tools/word_count.py
from langchain_core.tools import tool


@tool
def word_count(text: str) -> str:
    """Count how many words are in a piece of text.

    Use this whenever the user asks how many words something contains.

    Args:
        text: The text whose words should be counted.

    Returns:
        A short sentence stating the number of words.
    """
    try:
        count = len(text.split())
        return f"The text contains {count} word(s)."
    except Exception as exc:  # noqa: BLE001
        return f"word_count failed: {exc}"
```

Required pieces, in order:
1. File at `tools/<snake_case_name>.py`. One tool per file is the norm.
2. `from langchain_core.tools import tool`.
3. `@tool` decorator directly above the function.
4. Function name in `snake_case` — **this is the exact string the agent
   sees and matches against the user's intent**.
5. Typed signature: every argument annotated (stdlib types or Pydantic
   models for structured input).
6. Google-style docstring with `Args:` and `Returns:` sections (omit
   `Args:` for zero-argument tools — keep `Returns:`).
7. `try/except` wrapping the body; return an error string, never raise.

## The 5-rule authoring procedure

Walk these in order on every tool. Skip none.

1. **Name the function in `snake_case` and make it match the file
   name.** The LLM picks tools by name; `flip_coin` reads as a verb
   the model knows. Avoid `myFunc`, `Tool1`, `doStuff`.
2. **Write the docstring before the body.** The first sentence is the
   tool's elevator pitch — the model uses it to decide whether to
   call. Include a *"Use this when …"* line aimed at the agent, then
   `Args:` and `Returns:` blocks. No docstring → the agent has nothing
   to route on and the tool will silently never fire.
3. **Type every argument.** Use stdlib (`str`, `int`, `list[str]`)
   or define a `pydantic.BaseModel` for anything structured. Untyped
   args degrade tool-calling accuracy because the model can't generate
   a valid JSON schema for the args.
4. **Fail soft.** Wrap the body in `try/except Exception as exc` and
   `return f"<tool_name> failed: {exc}"`. A raised exception
   bubbles into the agent loop and can crash the turn; a returned
   error string lets the agent recover, retry, or apologize.
5. **Keep the function under 20 lines.** Extract helpers into
   module-level private functions (`_helper(...)`) if needed. Long
   tools are hard to test and usually doing two things — split them.

## HITL gating

A tool will be paused for human approval before each call if its name
appears in the user's config:

```yaml
# configs/users/<your-user>.yaml
human_in_the_loop:
  approval_required_tools:
    - delete_file
    - flip_coin
```

The name in the list must **exactly match the decorated function name**
(e.g. `delete_file`, not `delete-file` or `deleteFile`). See
`tools/delete_file.py` for the canonical HITL-gated example.

## Verification

After dropping the file, restart the agent and confirm registration:

```bash
uv run python app/cli.py list
```

The new tool should appear in the Tools section. Then drive a chat
(Streamlit or CLI) with a prompt that should trigger it — for
`flip_coin`, try *"flip a coin for me"*. Watch the stream for a
`tool_use` block naming your tool. If the model never reaches for it,
the docstring is too vague — sharpen the first sentence and the
*"Use this when …"* line and reload.

## Common pitfalls

- **Shadowing built-in tool names.** Don't name a custom tool
  `browse_web`, `run_python`, or `read_skill_file` — the harness's
  built-ins take precedence and your tool gets silently ignored.
- **No docstring (or a one-liner without `Args:`/`Returns:`).** The
  agent routes on the docstring; without it your tool is dead weight.
- **Heavy imports at module top.** `import torch` or
  `import boto3.session` at the top of every tool file slows startup
  because the harness imports every file in `tools/` eagerly. Import
  inside the function instead.
- **Mutating module-level state between calls.** Tools must be
  stateless from the agent's perspective. If you need state, pass it
  through args or store it under a session-scoped path.
- **Raising into the agent loop.** A bare `raise` will break the
  conversation turn. Always return a status string.
- **Mismatched HITL name.** `approval_required_tools: [DeleteFile]`
  won't gate a tool decorated as `def delete_file(...)`. Names are
  case- and underscore-sensitive.

## Output shape

When delivering a tool to the user, hand them:

1. The file path (`tools/<name>.py`).
2. The full file contents — decorator, signature, docstring, body.
3. One line on whether HITL gating is recommended, and if so the
   exact YAML snippet to paste into their user config.
4. One example user prompt that should trigger the tool.
