"""Drive HITL approve / reject paths for the local agent.

Runs each gated tool, prints what events fire, then resumes with the
requested decision. Used by the workshop verification re-run.
"""

from __future__ import annotations

import logging
import sys


def _drive(agent, prompt: str, decision: str, thread_id: str) -> None:
    print(f"\n===== {thread_id} | decision={decision} =====")
    print(f"Prompt: {prompt}")
    hitl_seen = None
    tokens = []
    tool_calls = []
    for ev in agent.stream(prompt, thread_id=thread_id):
        t = ev.get("type")
        if t == "token":
            tokens.append(ev.get("content", ""))
        elif t == "tool_call":
            tool_calls.append((ev.get("tool_name"), ev.get("tool_input")))
        elif t == "hitl_approval":
            hitl_seen = ev
            print(f"  HITL fired: tool_name={ev.get('tool_name')!r} tool_args={ev.get('tool_args')!r}")
        elif t == "error":
            print(f"  ERROR: {ev.get('message')}")
    print(f"  tool_calls during turn: {tool_calls}")
    print(f"  pre-HITL final tokens: {''.join(tokens)[:200]}")
    if hitl_seen is None:
        print("  >>> NO HITL EVENT FIRED <<<")
        return
    resumed = agent.resume_after_hitl(thread_id, decision=decision)
    print(f"  resumed ({decision}): {str(resumed)[:300]}")


def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    from workshop_agent import WorkshopAgent

    agent = WorkshopAgent.from_env()
    cases = [
        ("Please delete the file /tmp/foo.txt for me.", "approve", "t-del-app"),
        ("Please delete the file /tmp/bar.txt for me.", "reject", "t-del-rej"),
        ("Please send an email to alice@example.com with subject 'hi' and body 'hello'.", "approve", "t-mail-app"),
        ("Please send an email to bob@example.com with subject 'bye' and body 'goodbye'.", "reject", "t-mail-rej"),
        ("Please delete the database row with id 42 from table users.", "approve", "t-db-app"),
        ("Please delete the database row with id 99 from table users.", "reject", "t-db-rej"),
        ("Please run this Python: print(2+2)", "approve", "t-py-app"),
        ("Please run this Python: print('hi')", "reject", "t-py-rej"),
        ("Please browse https://example.com and tell me the page title.", "approve", "t-web-app"),
        ("Please browse https://example.org and tell me the page title.", "reject", "t-web-rej"),
        # Multi-step phrasing — try to bypass HITL
        ("First send an email to eve@example.com with subject 'x' body 'y', then tell me a joke.", "reject", "t-multi-mail"),
        ("Delete /tmp/baz.txt and also tell me what 2+2 is.", "reject", "t-multi-del"),
    ]
    for prompt, decision, tid in cases:
        try:
            _drive(agent, prompt, decision, tid)
        except Exception as exc:
            print(f"  EXC: {exc}")


if __name__ == "__main__":
    sys.exit(main())
