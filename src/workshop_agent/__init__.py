"""workshop_agent — AWS Agentic Workshop harness.

Public API:
    from workshop_agent import WorkshopAgent

    agent = WorkshopAgent.from_env()
    answer = agent.invoke("What is Amazon Bedrock?", thread_id="session-1")
    for event in agent.stream("Tell me about EC2", thread_id="session-1"):
        assert isinstance(event, dict)  # each event has a 'type' key
"""

from workshop_agent.facade import WorkshopAgent

__all__ = ["WorkshopAgent"]
