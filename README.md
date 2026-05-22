# Agentic Workshop — AWS Bedrock AgentCore

A self-service **playground / demo workshop** for building, running, and
evaluating agentic AI on AWS. Each participant provisions their own isolated
environment with a single `terraform apply` and then builds their agent by
editing config files — no harness code required.

> **Status:** scaffolding. The full implementation is described in
> [`claude_docs/plans/2026-05-22_agentic-workshop-aws_plan.md`](claude_docs/plans/2026-05-22_agentic-workshop-aws_plan.md).
> This README will become the step-by-step walkthrough guide as features land.

## What you will be able to do

- **Provision** your own AWS environment (`terraform apply`), isolated by your
  user name and reachable at your own DNS name.
- **Build an agent** runtime loop (deep agents) by editing config — add tools,
  connect MCP servers, and write skills.
- **Configure guardrails** and **human-in-the-loop** approval tools.
- **Chat** with your agent in a Streamlit UI: pick a model
  (Haiku / Nova Lite / Sonnet 4.6) and manage sessions from the sidebar.
- **Test** guardrails in the Bedrock console playground and your agent in the
  AgentCore playground.
- **Evaluate** your agent with an LLM-as-a-judge by editing one YAML file.
- **Observe** runs with AgentCore observability (optionally Langfuse).

## Workshop walkthrough (coming next)

1. Prerequisites & AWS access
2. `terraform apply` — provision your environment
3. Configure your agent (`configs/users/<you>.yaml`)
4. Add tools, MCPs, and skills
5. Configure guardrails — and test them in the Bedrock playground
6. Configure human-in-the-loop tools
7. Run the Streamlit UI
8. Deploy to AgentCore Runtime — and test in the AgentCore playground
9. Run an evaluation (LLM-as-a-judge)
10. View observability / traces

## Repository layout

| Path | Purpose |
|------|---------|
| `src/workshop_agent/` | Agent runtime, tools, memory, guardrails, observability |
| `app/streamlit.py` | Workshop UI |
| `configs/` | User, guardrail, and eval configs (the main editing surface) |
| `tools/`, `skills/`, `mcp/` | Drop-in extension points |
| `infra/terraform/` | Per-user infrastructure |
| `evals/` | LLM-as-a-judge evaluation |
| `claude_docs/` | Plans, ADRs, session summaries |
