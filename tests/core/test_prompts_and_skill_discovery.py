"""Tests for core/prompts.py and agent._compose_system_prompt skill catalogue injection.

No AWS credentials required — discover_skills is mocked.
"""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.config.schemas import HarnessConfig, UserConfig
from workshop_agent.core.prompts import (
    BASE_SYSTEM_PROMPT,
    SKILL_CATALOGUE_HEADER,
    compose_system_prompt,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_user_config(skills_enabled: bool = True) -> UserConfig:
    return UserConfig(user_name="test-user", skills_enabled=skills_enabled)


def _make_harness_config() -> HarnessConfig:
    return HarnessConfig()


def _fake_skills() -> list[dict]:
    return [
        {
            "name": "greeting-style",
            "description": "Greeting skill for workshop participants.",
            "path": "agentic-ws/skills/example-skill/SKILL.md",
        },
        {
            "name": "code-interpreter",
            "description": "Python execution skill.",
            "path": "agentic-ws/skills/code-interpreter/SKILL.md",
        },
    ]


# ---------------------------------------------------------------------------
# compose_system_prompt
# ---------------------------------------------------------------------------


class TestComposeSystemPrompt:
    def test_returns_base_when_no_skill_lines(self) -> None:
        result = compose_system_prompt(BASE_SYSTEM_PROMPT, [])
        assert result == BASE_SYSTEM_PROMPT.rstrip()

    def test_catalogue_header_present_when_skills_given(self) -> None:
        lines = ["- my-skill: desc — load with read_skill_file(skill_path='my-skill/SKILL.md')"]
        result = compose_system_prompt(BASE_SYSTEM_PROMPT, lines)
        assert SKILL_CATALOGUE_HEADER in result

    def test_skill_lines_appear_after_header(self) -> None:
        line = "- my-skill: desc — load with read_skill_file(skill_path='my-skill/SKILL.md')"
        result = compose_system_prompt(BASE_SYSTEM_PROMPT, [line])
        header_pos = result.index(SKILL_CATALOGUE_HEADER)
        line_pos = result.index("my-skill")
        assert line_pos > header_pos

    def test_no_double_trailing_newline(self) -> None:
        result = compose_system_prompt(BASE_SYSTEM_PROMPT, [])
        assert not result.endswith("\n\n")

    def test_all_skill_lines_present(self) -> None:
        lines = [
            "- skill-a: desc — load with read_skill_file(skill_path='skill-a/SKILL.md')",
            "- skill-b: desc — load with read_skill_file(skill_path='skill-b/SKILL.md')",
        ]
        result = compose_system_prompt(BASE_SYSTEM_PROMPT, lines)
        assert "skill-a/SKILL.md" in result
        assert "skill-b/SKILL.md" in result


# ---------------------------------------------------------------------------
# _compose_system_prompt (agent-level)
# ---------------------------------------------------------------------------


class TestAgentComposeSystemPrompt:
    def test_includes_skill_paths_when_enabled(self) -> None:
        from workshop_agent.core.agent import _compose_system_prompt

        user_config = _make_user_config(skills_enabled=True)
        harness_config = _make_harness_config()

        with patch(
            "workshop_agent.core.agent._skill_catalogue_lines",
            return_value=[
                "- greeting-style: Greeting skill. — load with read_skill_file(skill_path='example-skill/SKILL.md')",
                "- code-interpreter: Python skill. — load with read_skill_file(skill_path='code-interpreter/SKILL.md')",
            ],
        ):
            prompt = _compose_system_prompt(user_config, harness_config)

        assert "example-skill/SKILL.md" in prompt
        assert "code-interpreter/SKILL.md" in prompt

    def test_omits_catalogue_when_skills_disabled(self) -> None:
        from workshop_agent.core.agent import _compose_system_prompt

        user_config = _make_user_config(skills_enabled=False)
        harness_config = _make_harness_config()

        with patch(
            "workshop_agent.core.agent._skill_catalogue_lines",
        ) as mock_discover:
            prompt = _compose_system_prompt(user_config, harness_config)
            mock_discover.assert_not_called()

        assert "skill_path=" not in prompt
        assert SKILL_CATALOGUE_HEADER not in prompt

    def test_omits_catalogue_when_no_skills_on_disk(self) -> None:
        from workshop_agent.core.agent import _compose_system_prompt

        user_config = _make_user_config(skills_enabled=True)
        harness_config = _make_harness_config()

        with patch(
            "workshop_agent.core.agent._skill_catalogue_lines",
            return_value=[],
        ):
            prompt = _compose_system_prompt(user_config, harness_config)

        assert SKILL_CATALOGUE_HEADER not in prompt

    def test_does_not_call_discover_when_disabled(self) -> None:
        from workshop_agent.core.agent import _compose_system_prompt

        user_config = _make_user_config(skills_enabled=False)
        harness_config = _make_harness_config()

        with patch("workshop_agent.extensions.skills.discover_skills") as mock_discover:
            _compose_system_prompt(user_config, harness_config)
            mock_discover.assert_not_called()

    def test_each_skill_has_read_skill_file_call(self) -> None:
        from workshop_agent.core.agent import _compose_system_prompt

        user_config = _make_user_config(skills_enabled=True)
        harness_config = _make_harness_config()

        with patch(
            "workshop_agent.core.agent._skill_catalogue_lines",
            return_value=[
                "- greeting-style: desc — load with read_skill_file(skill_path='example-skill/SKILL.md')",
            ],
        ):
            prompt = _compose_system_prompt(user_config, harness_config)

        assert "read_skill_file" in prompt
        assert "skill_path=" in prompt


# ---------------------------------------------------------------------------
# _skill_catalogue_lines + _skill_path_from_metadata
# ---------------------------------------------------------------------------


class TestSkillCatalogueLines:
    def test_formats_skill_line_correctly(self, tmp_path: Path) -> None:
        from workshop_agent.core.agent import _skill_catalogue_lines

        skill_dir = tmp_path / "my-skill"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text(
            textwrap.dedent("""\
                ---
                name: my-skill
                description: A test skill.
                ---
                # My Skill
            """)
        )

        lines = _skill_catalogue_lines(tmp_path)
        assert len(lines) == 1
        assert "my-skill" in lines[0]
        assert "read_skill_file" in lines[0]
        assert "my-skill/SKILL.md" in lines[0]

    def test_empty_skills_dir_returns_empty(self, tmp_path: Path) -> None:
        from workshop_agent.core.agent import _skill_catalogue_lines

        lines = _skill_catalogue_lines(tmp_path)
        assert lines == []

    def test_nonexistent_dir_returns_empty(self, tmp_path: Path) -> None:
        from workshop_agent.core.agent import _skill_catalogue_lines

        lines = _skill_catalogue_lines(tmp_path / "no-such-dir")
        assert lines == []


class TestSkillPathFromMetadata:
    def test_extracts_relative_path_when_under_skills(self, tmp_path: Path) -> None:
        from workshop_agent.core.agent import _skill_path_from_metadata

        skills_dir = tmp_path / "skills"
        skills_dir.mkdir()
        skill = {"name": "foo", "path": str(skills_dir / "foo" / "SKILL.md")}
        result = _skill_path_from_metadata(skill, skills_dir)
        assert result == "foo/SKILL.md"

    def test_falls_back_to_skills_marker_in_path(self, tmp_path: Path) -> None:
        from workshop_agent.core.agent import _skill_path_from_metadata

        skills_dir = tmp_path / "agentic-ws" / "skills"
        skill = {
            "name": "bar",
            "path": "agentic-ws/skills/bar/SKILL.md",
        }
        result = _skill_path_from_metadata(skill, skills_dir)
        assert result == "bar/SKILL.md"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
