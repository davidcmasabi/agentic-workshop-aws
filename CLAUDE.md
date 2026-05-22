# CLAUDE.md — Agentic Workshop AWS

> Project-scoped instructions for Claude Code working in this repository.
> This repo is a **playground / demo workshop** that lets workshop participants
> build, run, and evaluate their own agentic AI on AWS Bedrock AgentCore.

## What this repo is

A self-service workshop environment. Each participant gets an isolated AWS
environment (provisioned by a single `terraform apply`) keyed to their
**user name / id**, and a guided path to:

- Run an agent runtime loop built on **deep agents**.
- Add their own **tools**, connect **MCP servers**, and write **skills**.
- Configure **guardrails** and **human-in-the-loop (HITL)** approval tools.
- Use a **Streamlit UI** with session management and a model picker
  (Haiku, Nova Lite, Sonnet 4.6).
- Run a simple **LLM-as-a-judge** eval by editing one YAML file.
- Deploy to **AgentCore Runtime** with **observability** (optional Langfuse).

## Principles for working here

- **Ease of use and guidance first.** Workshop participants are not all
  technical. Every feature must be reachable through config files and the
  walkthrough guide, not code edits.
- Follow the global engineering standards: Python 3.11+, `uv`, Ruff, mypy,
  pytest, Google-style docstrings, functions under 20 lines.
- Keep extension points obvious: drop-in `tools/`, `skills/`, and `mcp/`
  folders with examples.
- Never hardcode secrets or AWS account ids. Everything user-specific flows
  from a per-user config file and Terraform variables.
- Keep `README.md` (the walkthrough guide) in sync with every feature change.

## Layout (target)

See `claude_docs/plans/` for the active implementation plan. Skills for
"how to build agents with Claude" will be added under `.claude/` and `skills/`
later in the project.
