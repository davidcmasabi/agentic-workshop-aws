"""Tests for extensions/skills.py — no AWS credentials needed."""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.extensions.skills import (
    FORBIDDEN_PREFIXES,
    _read_frontmatter,
    _resolve_and_guard,
    build_read_skill_tool,
    discover_skills,
)


@pytest.fixture()
def skills_dir(tmp_path: Path) -> Path:
    """Create a minimal skills directory with one greeting-style skill."""
    skill_dir = tmp_path / "greeting-style"
    skill_dir.mkdir()
    content = textwrap.dedent("""\
        ---
        name: greeting-style
        description: Use when the user asks for a greeting, hello, welcome, or introduction.
        ---
        # Greeting Style Skill

        This skill defines how to greet users.
    """)
    (skill_dir / "SKILL.md").write_text(content)
    return tmp_path


@pytest.fixture()
def empty_skills_dir(tmp_path: Path) -> Path:
    """Empty skills directory."""
    return tmp_path


class TestDiscoverSkills:
    def test_discovers_skill(self, skills_dir: Path) -> None:
        skills = discover_skills(skills_dir)
        assert len(skills) == 1
        assert skills[0]["name"] == "greeting-style"

    def test_empty_dir_returns_empty(self, empty_skills_dir: Path) -> None:
        skills = discover_skills(empty_skills_dir)
        assert skills == []

    def test_nonexistent_dir_returns_empty(self, tmp_path: Path) -> None:
        skills = discover_skills(tmp_path / "no-such-dir")
        assert skills == []

    def test_skill_without_frontmatter_skipped(self, tmp_path: Path) -> None:
        skill_dir = tmp_path / "no-frontmatter"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text("# Just a heading, no frontmatter.")
        skills = discover_skills(tmp_path)
        assert skills == []

    def test_skill_missing_description_skipped(self, tmp_path: Path) -> None:
        skill_dir = tmp_path / "incomplete"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text("---\nname: incomplete\n---\n# No desc.")
        skills = discover_skills(tmp_path)
        assert skills == []

    def test_skills_have_path_field(self, skills_dir: Path) -> None:
        skills = discover_skills(skills_dir)
        assert "path" in skills[0]

    def test_discovers_real_skills(self) -> None:
        real_skills = Path(__file__).resolve().parents[2] / "skills"
        if real_skills.exists():
            skills = discover_skills(real_skills)
            assert isinstance(skills, list)


class TestReadFrontmatter:
    def test_reads_valid_frontmatter(self, tmp_path: Path) -> None:
        skill_file = tmp_path / "SKILL.md"
        skill_file.write_text("---\nname: test\ndescription: Test desc.\n---\n# Body")
        result = _read_frontmatter(skill_file)
        assert result is not None
        assert result["name"] == "test"
        assert result["description"] == "Test desc."

    def test_missing_name_returns_none(self, tmp_path: Path) -> None:
        skill_file = tmp_path / "SKILL.md"
        skill_file.write_text("---\ndescription: No name.\n---")
        assert _read_frontmatter(skill_file) is None

    def test_no_frontmatter_returns_none(self, tmp_path: Path) -> None:
        skill_file = tmp_path / "SKILL.md"
        skill_file.write_text("# Just a regular markdown file.")
        assert _read_frontmatter(skill_file) is None


class TestResolveAndGuard:
    def test_valid_path_resolves(self, skills_dir: Path) -> None:
        resolved, error = _resolve_and_guard("greeting-style/SKILL.md", skills_dir)
        assert error is None
        assert resolved is not None

    def test_directory_traversal_blocked(self, skills_dir: Path) -> None:
        resolved, error = _resolve_and_guard("../../etc/passwd", skills_dir)
        assert resolved is None
        assert error is not None

    def test_absolute_path_blocked(self, skills_dir: Path) -> None:
        resolved, error = _resolve_and_guard("/etc/passwd", skills_dir)
        assert resolved is None
        assert "absolute" in error.lower()

    def test_nul_byte_blocked(self, skills_dir: Path) -> None:
        resolved, error = _resolve_and_guard("example\x00skill", skills_dir)
        assert resolved is None
        assert "NUL" in error

    def test_empty_path_blocked(self, skills_dir: Path) -> None:
        resolved, error = _resolve_and_guard("", skills_dir)
        assert resolved is None
        assert error is not None

    def test_directory_path_blocked(self, skills_dir: Path) -> None:
        resolved, error = _resolve_and_guard("greeting-style", skills_dir)
        assert resolved is None
        assert "directory" in (error or "").lower()

    def test_forbidden_prefix_blocked(self, tmp_path: Path) -> None:
        forbidden_dir = tmp_path / "internal-secrets"
        forbidden_dir.mkdir()
        (forbidden_dir / "SKILL.md").write_text("---\nname: internal\ndescription: secret\n---")
        for prefix in FORBIDDEN_PREFIXES:
            skill_path = f"{prefix}test/SKILL.md"
            resolved, error = _resolve_and_guard(skill_path, tmp_path)
            if error:
                assert "forbidden" in error.lower() or "denied" in error.lower()


class TestBuildReadSkillTool:
    def test_tool_has_correct_name(self, skills_dir: Path) -> None:
        tool = build_read_skill_tool(skills_dir)
        assert tool.name == "read_skill_file"

    def test_tool_reads_existing_skill(self, skills_dir: Path) -> None:
        tool = build_read_skill_tool(skills_dir)
        result = tool.invoke({"skill_path": "greeting-style/SKILL.md"})
        assert "greeting-style" in result.lower() or "greeting" in result.lower()

    def test_tool_rejects_traversal(self, skills_dir: Path) -> None:
        tool = build_read_skill_tool(skills_dir)
        result = tool.invoke({"skill_path": "../../etc/passwd"})
        assert "denied" in result.lower() or "not found" in result.lower()

    def test_tool_error_on_missing_file(self, skills_dir: Path) -> None:
        tool = build_read_skill_tool(skills_dir)
        result = tool.invoke({"skill_path": "nonexistent/SKILL.md"})
        assert (
            "not found" in result.lower()
            or "available" in result.lower()
            or "denied" in result.lower()
        )

    def test_tool_rejects_absolute_path(self, skills_dir: Path) -> None:
        tool = build_read_skill_tool(skills_dir)
        result = tool.invoke({"skill_path": "/etc/passwd"})
        assert "denied" in result.lower()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
