"""Example drop-in tool.

This is a DUMMY tool to show how to add your own. The harness scans every
`*.py` file in this `tools/` folder and registers every function decorated
with `@tool`. To add a tool: copy this file, rename it, and write your own
`@tool` function. No harness code changes are needed.

Rules for a good tool:
- Decorate with `@tool`.
- Write a clear docstring — the agent reads it to decide when to use the tool.
- Wrap the body in try/except and return an error string (never raise).
"""

from langchain_core.tools import tool


@tool
def math(text: str) -> str:
    """Perform a simple math operation.

    Use this whenever the user asks to perform a math operation.

    Args:
        text: The math expression to evaluate.

    Returns:
        The result of the math operation.
    """
    try:
        result = eval(text)
        return f"The result is {result}."
    except Exception as exc:  # noqa: BLE001
        return f"math failed: {exc}"
