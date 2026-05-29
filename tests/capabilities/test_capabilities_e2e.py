"""Live e2e checks for AgentCore capability tools (Code Interpreter + Browser).

These hit real AWS AgentCore services, so they are SKIPPED by default. Enable
with valid AWS credentials:

    RUN_AWS_E2E=1 uv run python -m pytest tests/capabilities/test_capabilities_e2e.py -v

Or run this file directly for a quick manual smoke test:

    RUN_AWS_E2E=1 uv run python tests/capabilities/test_capabilities_e2e.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

_REGION = os.environ.get("AWS_REGION", "us-east-1")
_E2E_ENABLED = os.environ.get("RUN_AWS_E2E") == "1"
_skip = pytest.mark.skipif(not _E2E_ENABLED, reason="set RUN_AWS_E2E=1 to run live AWS e2e")


@_skip
def test_run_python_executes_real_code() -> None:
    """run_python returns sandbox stdout for a trivial program."""
    from workshop_agent.capabilities.code_interpreter import build_code_interpreter_tool

    tool = build_code_interpreter_tool(_REGION)
    assert tool is not None, "Code Interpreter SDK missing"
    result = tool.invoke({"code": "print(6 * 7)", "description": "smoke test"})
    assert "42" in result, f"unexpected run_python output: {result!r}"


@_skip
def test_run_python_reports_errors() -> None:
    """A failing program surfaces the error rather than silent success."""
    from workshop_agent.capabilities.code_interpreter import build_code_interpreter_tool

    tool = build_code_interpreter_tool(_REGION)
    assert tool is not None
    result = tool.invoke({"code": "raise ValueError('boom')", "description": "error path"})
    assert "boom" in result or "[error]" in result, f"error not surfaced: {result!r}"


@_skip
def test_browse_web_extracts_page() -> None:
    """browse_web returns the title and text of a stable page."""
    from workshop_agent.capabilities.browser import build_browser_tool

    tool = build_browser_tool(_REGION)
    assert tool is not None, "Browser SDK or Playwright missing"
    result = tool.invoke({"url": "https://example.com", "task": "find the heading"})
    assert "Example Domain" in result, f"unexpected browse_web output: {result!r}"


def _run_manual() -> int:
    """Manual smoke runner with human-readable output. Returns process exit code."""
    if not _E2E_ENABLED:
        print("RUN_AWS_E2E != 1 — set it (and authenticate to AWS) to run the live smoke test.")
        return 1
    from workshop_agent.capabilities.browser import build_browser_tool
    from workshop_agent.capabilities.code_interpreter import build_code_interpreter_tool

    print("== run_python ==")
    ci = build_code_interpreter_tool(_REGION)
    print(
        ci.invoke({"code": "print(6 * 7)", "description": "smoke"}) if ci else "CI tool unavailable"
    )

    print("\n== browse_web ==")
    br = build_browser_tool(_REGION)
    print(
        br.invoke({"url": "https://example.com", "task": "heading"})
        if br
        else "Browser tool unavailable"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(_run_manual())
