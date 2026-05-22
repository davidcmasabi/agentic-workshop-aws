"""Tests for extensions/tools.py — no AWS credentials needed."""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.extensions.tools import (
    _is_langchain_tool,
    load_all_tools,
    load_drop_in_tools,
)


@pytest.fixture()
def tools_dir(tmp_path: Path) -> Path:
    """Temporary tools directory with a sample @tool file."""
    tool_code = textwrap.dedent("""\
        from langchain_core.tools import tool

        @tool
        def sample_tool(text: str) -> str:
            \"\"\"A sample tool for testing.\"\"\"
            return f"processed: {text}"
    """)
    (tmp_path / "sample.py").write_text(tool_code)
    return tmp_path


@pytest.fixture()
def empty_tools_dir(tmp_path: Path) -> Path:
    """Empty temporary tools directory."""
    return tmp_path


class TestIsLangchainTool:
    def test_plain_function_is_not_tool(self) -> None:
        def plain_func(x: str) -> str:
            return x

        assert _is_langchain_tool(plain_func) is False

    def test_none_is_not_tool(self) -> None:
        assert _is_langchain_tool(None) is False

    def test_class_is_not_tool(self) -> None:
        class FakeClass:
            name = "fake"

            def invoke(self, x: str) -> str:
                return x

        assert _is_langchain_tool(FakeClass) is False

    def test_real_tool_is_detected(self) -> None:
        from langchain_core.tools import tool

        @tool
        def example_tool(text: str) -> str:
            """Example tool."""
            return text

        assert _is_langchain_tool(example_tool) is True

    def test_object_without_name_is_not_tool(self) -> None:
        obj = object()
        assert _is_langchain_tool(obj) is False


class TestLoadDropInTools:
    def test_loads_tools_from_directory(self, tools_dir: Path) -> None:
        tools = load_drop_in_tools(tools_dir)
        assert len(tools) >= 1
        names = [t.name for t in tools]
        assert "sample_tool" in names

    def test_empty_dir_returns_empty_list(self, empty_tools_dir: Path) -> None:
        tools = load_drop_in_tools(empty_tools_dir)
        assert tools == []

    def test_nonexistent_dir_returns_empty(self, tmp_path: Path) -> None:
        result = load_drop_in_tools(tmp_path / "does_not_exist")
        assert result == []

    def test_skips_underscore_files(self, tmp_path: Path) -> None:
        private_code = textwrap.dedent("""\
            from langchain_core.tools import tool

            @tool
            def private_tool(x: str) -> str:
                \"\"\"Private tool.\"\"\"
                return x
        """)
        (tmp_path / "_private.py").write_text(private_code)
        tools = load_drop_in_tools(tmp_path)
        names = [t.name for t in tools]
        assert "private_tool" not in names

    def test_loads_real_tools_dir(self) -> None:
        real_tools_dir = Path(__file__).resolve().parents[2] / "tools"
        if real_tools_dir.exists():
            tools = load_drop_in_tools(real_tools_dir)
            assert isinstance(tools, list)

    def test_broken_file_skipped_gracefully(self, tmp_path: Path) -> None:
        (tmp_path / "broken.py").write_text("this is not valid python !!!##")
        tools = load_drop_in_tools(tmp_path)
        assert isinstance(tools, list)


class TestLoadAllTools:
    def test_returns_list(self, tools_dir: Path) -> None:
        tools = load_all_tools(tools_dir)
        assert isinstance(tools, list)

    def test_includes_drop_in_tools(self, tools_dir: Path) -> None:
        tools = load_all_tools(tools_dir)
        names = [t.name for t in tools]
        assert "sample_tool" in names


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
