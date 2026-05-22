"""main.py — local flow runner for the workshop agent.

Usage:
    uv run python main.py
    uv run python main.py --message "What is Amazon Bedrock?"
    uv run python main.py --message "Hello" --thread-id my-session --stream
"""

from __future__ import annotations

import argparse
import logging
import sys


def _parse_args() -> argparse.Namespace:
    """Parse command-line arguments.

    Returns:
        Parsed argument namespace.
    """
    parser = argparse.ArgumentParser(
        description="Workshop Agent — local runner",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--message",
        "-m",
        default="Hello! What can you help me with today?",
        help="Message to send to the agent.",
    )
    parser.add_argument(
        "--thread-id",
        "-t",
        default="local-test",
        help="Session / conversation identifier.",
    )
    parser.add_argument(
        "--stream",
        "-s",
        action="store_true",
        default=False,
        help="Stream events instead of waiting for final answer.",
    )
    parser.add_argument(
        "--model",
        choices=["haiku", "nova-lite", "sonnet-4.6"],
        default=None,
        help="Model override (haiku | nova-lite | sonnet-4.6).",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging level.",
    )
    return parser.parse_args()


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


def _run_invoke(agent: object, message: str, thread_id: str) -> None:
    """Run a single invoke and print the result.

    Args:
        agent: WorkshopAgent instance.
        message: User message.
        thread_id: Session identifier.
    """
    from workshop_agent import WorkshopAgent

    assert isinstance(agent, WorkshopAgent)
    answer = agent.invoke(message, thread_id=thread_id)
    print(answer)


def _run_stream(agent: object, message: str, thread_id: str) -> None:
    """Run in streaming mode, printing each event.

    Args:
        agent: WorkshopAgent instance.
        message: User message.
        thread_id: Session identifier.
    """
    from workshop_agent import WorkshopAgent

    assert isinstance(agent, WorkshopAgent)
    for event in agent.stream(message, thread_id=thread_id):
        event_type = event.get("type", "")
        if event_type == "token":
            print(event.get("content", ""), end="", flush=True)
        elif event_type == "tool_call":
            print(
                f"\n[tool_call] {event.get('tool_name')} <- {event.get('tool_input')}",
                flush=True,
            )
        elif event_type == "tool_result":
            print(f"[tool_result] {event.get('tool_name')}: {event.get('result')}", flush=True)
        elif event_type == "hitl_approval":
            print(
                f"\n[HITL] Approval needed for tool '{event.get('tool_name')}'. "
                f"Args: {event.get('tool_args')}",
                flush=True,
            )
        elif event_type == "final_answer":
            print(f"\n[final] {event.get('content', '')}", flush=True)
        elif event_type == "error":
            print(f"\n[error] {event.get('message', '')}", file=sys.stderr, flush=True)


def main() -> None:
    """Entry point for the local runner."""
    args = _parse_args()
    _configure_logging(args.log_level)

    logger = logging.getLogger(__name__)
    logger.info("Starting local agent run: thread_id=%s", args.thread_id)

    from workshop_agent import WorkshopAgent

    agent = WorkshopAgent.from_env(model_override=args.model)

    if args.stream:
        _run_stream(agent, args.message, args.thread_id)
    else:
        _run_invoke(agent, args.message, args.thread_id)


if __name__ == "__main__":
    main()
