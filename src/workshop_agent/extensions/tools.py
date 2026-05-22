"""Built-in tools and dynamic loading of @tool-decorated functions from tools/.

Drop-in pattern: any *.py file in the tools/ directory that contains a
@tool-decorated function is discovered and registered automatically.
"""

from __future__ import annotations

import importlib.util
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[4]


def _load_tools_from_file(path: Path) -> list[Any]:
    """Import a module from path and collect all @tool-decorated callables.

    Args:
        path: Path to a Python source file.

    Returns:
        List of LangChain tool objects found in the module.
    """
    try:
        spec = importlib.util.spec_from_file_location(path.stem, path)
        if spec is None or spec.loader is None:
            return []
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)  # type: ignore[union-attr]
        tools = []
        for attr_name in dir(module):
            obj = getattr(module, attr_name, None)
            if _is_langchain_tool(obj):
                tools.append(obj)
                logger.debug("Registered tool '%s' from %s", obj.name, path.name)
        return tools
    except Exception as exc:
        logger.error("Failed to load tools from %s: %s", path, exc)
        return []


def _is_langchain_tool(obj: Any) -> bool:
    """Check whether an object is a LangChain @tool.

    Args:
        obj: Any Python object.

    Returns:
        True if the object has a 'name' and 'invoke' attribute (duck-typed tool check).
    """
    return (
        obj is not None
        and hasattr(obj, "name")
        and hasattr(obj, "invoke")
        and callable(getattr(obj, "invoke", None))
        and not isinstance(obj, type)
    )


def load_drop_in_tools(tools_dir: Path | None = None) -> list[Any]:
    """Scan the tools/ directory and load all @tool functions.

    Args:
        tools_dir: Override path to the tools directory.

    Returns:
        List of discovered LangChain tool objects.
    """
    directory = tools_dir or (_REPO_ROOT / "tools")
    if not directory.exists():
        logger.warning("Tools directory not found: %s", directory)
        return []
    tools: list[Any] = []
    for py_file in sorted(directory.glob("*.py")):
        if py_file.name.startswith("_"):
            continue
        tools.extend(_load_tools_from_file(py_file))
    logger.info("Loaded %d drop-in tool(s) from %s", len(tools), directory)
    return tools


def load_all_tools(tools_dir: Path | None = None) -> list[Any]:
    """Return all tools: built-in + drop-in.

    Args:
        tools_dir: Override path to the drop-in tools directory.

    Returns:
        Combined list of tool objects.
    """
    return load_drop_in_tools(tools_dir)
