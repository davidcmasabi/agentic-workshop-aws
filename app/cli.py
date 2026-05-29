"""app/cli.py — CLI over the WorkshopAgent façade.

Subcommands:
  chat   Interactive chat loop (default when no subcommand given).
  list   List all sessions for the current user.

Usage:
    uv run python app/cli.py
    uv run python app/cli.py chat --thread-id my-session
    uv run python app/cli.py list
"""

from __future__ import annotations

import argparse
import logging
import sys


def _build_parser() -> argparse.ArgumentParser:
    """Build the top-level argument parser.

    Returns:
        Configured argument parser.
    """
    parser = argparse.ArgumentParser(
        prog="workshop-cli",
        description="Workshop Agent CLI",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--model",
        choices=["haiku", "nova-lite", "sonnet-4.6"],
        default=None,
        help="Model override.",
    )
    parser.add_argument(
        "--log-level",
        default="WARNING",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity.",
    )

    subparsers = parser.add_subparsers(dest="command")

    chat_parser = subparsers.add_parser("chat", help="Interactive chat loop.")
    chat_parser.add_argument(
        "--thread-id",
        "-t",
        default="cli-session",
        help="Session identifier.",
    )
    chat_parser.add_argument(
        "--stream",
        "-s",
        action="store_true",
        default=False,
        help="Stream tokens as they arrive.",
    )

    subparsers.add_parser(
        "list",
        help="Show everything loaded: tools, MCP servers, skills, and sessions.",
    )

    return parser


def _configure_logging(level: str) -> None:
    """Configure root logger.

    Args:
        level: Log level string.
    """
    logging.basicConfig(
        level=getattr(logging, level),
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )


def _run_chat(agent: object, thread_id: str, stream: bool) -> None:
    """Run an interactive chat loop until the user exits.

    Type 'exit', 'quit', or press Ctrl-C / Ctrl-D to stop.

    Args:
        agent: WorkshopAgent instance.
        thread_id: Session identifier.
        stream: When True, stream tokens as they arrive.
    """
    from workshop_agent import WorkshopAgent

    assert isinstance(agent, WorkshopAgent)
    print(f"Workshop Agent ready (thread={thread_id}). Type 'exit' to quit.\n")

    while True:
        try:
            user_input = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye!")
            break

        if user_input.lower() in {"exit", "quit", "q"}:
            print("Goodbye!")
            break

        if not user_input:
            continue

        if stream:
            _handle_stream(agent, user_input, thread_id)
        else:
            _handle_invoke(agent, user_input, thread_id)


def _handle_invoke(agent: object, message: str, thread_id: str) -> None:
    """Invoke and print the final answer.

    Args:
        agent: WorkshopAgent instance.
        message: User message.
        thread_id: Session identifier.
    """
    from workshop_agent import WorkshopAgent

    assert isinstance(agent, WorkshopAgent)
    try:
        answer = agent.invoke(message, thread_id=thread_id)
        print(f"Agent: {answer}\n")
    except Exception as exc:
        print(f"[error] {exc}\n", file=sys.stderr)


def _handle_stream(agent: object, message: str, thread_id: str) -> None:
    """Stream events and print them incrementally.

    Args:
        agent: WorkshopAgent instance.
        message: User message.
        thread_id: Session identifier.
    """
    from workshop_agent import WorkshopAgent

    assert isinstance(agent, WorkshopAgent)
    print("Agent: ", end="", flush=True)
    try:
        for event in agent.stream(message, thread_id=thread_id):
            event_type = event.get("type", "")
            if event_type == "token":
                print(event.get("content", ""), end="", flush=True)
            elif event_type == "tool_call":
                print(
                    f"\n  [calling {event.get('tool_name')}]",
                    end="",
                    flush=True,
                )
            elif event_type == "hitl_approval":
                _handle_hitl_event(agent, event, thread_id)
            elif event_type == "error":
                print(f"\n[error] {event.get('message', '')}", file=sys.stderr)
        print("\n")
    except Exception as exc:
        print(f"\n[error] {exc}\n", file=sys.stderr)


def _handle_hitl_event(agent: object, event: dict, thread_id: str) -> None:
    """Prompt user to approve or reject a HITL interruption.

    Args:
        agent: WorkshopAgent instance.
        event: hitl_approval event dict.
        thread_id: Session identifier.
    """
    from workshop_agent import WorkshopAgent

    assert isinstance(agent, WorkshopAgent)
    tool_name = event.get("tool_name", "unknown")
    tool_args = event.get("tool_args", {})
    print(f"\n[HITL] Tool '{tool_name}' requires approval.")
    print(f"       Args: {tool_args}")
    try:
        choice = input("       Approve? [y/N]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        choice = "n"

    decision = "approve" if choice in {"y", "yes"} else "reject"
    answer = agent.resume_after_hitl(thread_id, decision=decision)
    print(f"\nAgent (resumed): {answer}\n")


def _run_list(agent: object) -> None:
    """Print everything loaded for this user: tools, MCPs, skills, sessions.

    This mirrors the "What this agent can do" sidebar in the Streamlit UI so
    workshop participants can verify their config from the terminal.

    Args:
        agent: WorkshopAgent instance.
    """
    from workshop_agent import WorkshopAgent

    assert isinstance(agent, WorkshopAgent)

    _print_registry(agent)
    _print_sessions(agent)


def _print_registry(agent: object) -> None:
    """Print the tools / MCPs / skills currently wired into the agent."""
    try:
        registry = agent.registry()
    except Exception as exc:
        print(f"Registry unavailable: {exc}\n")
        return

    tools = registry.get("tools", [])
    mcps = registry.get("mcps", [])
    skills = registry.get("skills", [])

    print("Built-in tools:")
    if tools:
        for t in tools:
            print(f"  - {t}")
    else:
        print("  (none)")

    print("\nConnected services (MCP):")
    if mcps:
        for m in mcps:
            print(f"  - {m}")
    else:
        print("  (none)")

    print("\nSkills:")
    if skills:
        for s in skills:
            name = s.get("name", "?") if isinstance(s, dict) else str(s)
            desc = s.get("description", "") if isinstance(s, dict) else ""
            print(f"  - {name}" + (f" — {desc}" if desc else ""))
    else:
        print("  (none)")
    print()


def _print_sessions(agent: object) -> None:
    """Print all saved sessions for the current user."""
    sessions = agent.list_sessions()
    if not sessions:
        print("No sessions found (or AgentCore memory not configured).")
        return

    print(f"Found {len(sessions)} session(s):")
    for session in sessions:
        if isinstance(session, str):
            session_id = session
        elif isinstance(session, dict):
            session_id = (
                session.get("session_id")
                or session.get("sessionId")
                or session.get("id")
                or str(session)
            )
        else:
            session_id = str(session)
        print(f"  - {session_id}")


def main() -> None:
    """CLI entry point."""
    parser = _build_parser()
    args = parser.parse_args()

    _configure_logging(args.log_level)

    from workshop_agent import WorkshopAgent

    agent = WorkshopAgent.from_env(model_override=args.model)

    command = args.command or "chat"

    if command == "list":
        _run_list(agent)
    else:
        thread_id = getattr(args, "thread_id", "cli-session")
        stream = getattr(args, "stream", False)
        _run_chat(agent, thread_id=thread_id, stream=stream)


if __name__ == "__main__":
    main()
