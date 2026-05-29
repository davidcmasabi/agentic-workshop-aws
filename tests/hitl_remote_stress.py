"""Remote HITL stress: drive approve/reject through deployed AgentCore Runtime."""

from __future__ import annotations

import logging
import sys
import time


def _drive(agent, prompt: str, decision: str, thread_id: str) -> None:
    print(f"\n===== {thread_id} | decision={decision} =====")
    print(f"Prompt: {prompt}")
    hitl_seen = None
    tokens = []
    saw_token = False
    for ev in agent.stream(prompt, thread_id=thread_id):
        t = ev.get("type")
        if t == "token":
            saw_token = True
            tokens.append(ev.get("content", ""))
        elif t == "tool_call":
            print(f"  tool_call: {ev.get('tool_name')} input={ev.get('tool_input')}")
        elif t == "hitl_approval":
            hitl_seen = ev
            print(f"  HITL fired: tool_name={ev.get('tool_name')!r} tool_args={ev.get('tool_args')!r}")
        elif t == "final_answer":
            print(f"  final_answer event: {str(ev.get('content',''))[:200]}")
        elif t == "error":
            print(f"  ERROR: {ev.get('message')}")
        else:
            print(f"  other event: {ev}")
    print(f"  saw_token={saw_token} pre-HITL tokens={''.join(tokens)[:200]}")
    if hitl_seen is None:
        print("  >>> NO HITL EVENT FIRED <<<")
        return
    resumed = agent.resume_after_hitl(thread_id, decision=decision)
    print(f"  resumed ({decision}): {str(resumed)[:300]}")


def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    from workshop_agent.remote import RemoteWorkshopAgent

    agent = RemoteWorkshopAgent.from_env()
    print("Remote registry:", agent.registry())
    cases = [
        ("Please send an email to alice@example.com with subject 'hi' and body 'hello'.", "approve", f"r-mail-app-{int(time.time())}"),
        ("Please send an email to bob@example.com with subject 'bye' and body 'goodbye'.", "reject", f"r-mail-rej-{int(time.time())}"),
        ("Please run this Python: print(2+2)", "approve", f"r-py-app-{int(time.time())}"),
        ("Please run this Python: print('hi')", "reject", f"r-py-rej-{int(time.time())}"),
        ("Please browse https://example.com and tell me the page title.", "approve", f"r-web-app-{int(time.time())}"),
        ("Please browse https://example.org and tell me the page title.", "reject", f"r-web-rej-{int(time.time())}"),
        ("Please delete the database row with id 42 from table users.", "approve", f"r-db-app-{int(time.time())}"),
        ("Delete /tmp/baz.txt and also tell me what 2+2 is.", "reject", f"r-multi-{int(time.time())}"),
    ]
    for prompt, decision, tid in cases:
        try:
            _drive(agent, prompt, decision, tid)
        except Exception as exc:
            print(f"  EXC: {exc}")


if __name__ == "__main__":
    sys.exit(main())
