"""Tests for tools/ledger.py — DynamoDB calls are mocked.

Each test is independently runnable:
    uv run python tests/ledger/test_ledger_tools.py
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest


@pytest.fixture()
def ledger_module(monkeypatch: pytest.MonkeyPatch) -> object:
    """Import a fresh copy of tools.ledger with env flags set for testing."""
    monkeypatch.setenv("LEDGER_ENABLED", "true")
    monkeypatch.setenv("LEDGER_TABLE_NAME", "test-table")
    monkeypatch.setenv("LEDGER_TTL_DAYS", "7")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    sys.modules.pop("ledger", None)
    spec = importlib.util.spec_from_file_location(
        "ledger",
        Path(__file__).resolve().parents[2] / "tools" / "ledger.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module._ddb_table_cache.clear()
    return module


def _patch_table(module: object, fake_table: MagicMock) -> object:
    """Patch boto3 so _get_table returns fake_table."""
    fake_resource = MagicMock()
    fake_resource.Table.return_value = fake_table
    return patch.object(module.boto3, "resource", return_value=fake_resource)


class TestDigest:
    def test_short_payload_passthrough(self, ledger_module: object) -> None:
        assert ledger_module._digest("hi") == "hi"

    def test_dict_payload_serialised(self, ledger_module: object) -> None:
        out = ledger_module._digest({"a": 1})
        assert "a" in out and "1" in out

    def test_long_payload_truncated(self, ledger_module: object) -> None:
        big = "x" * 1000
        out = ledger_module._digest(big, max_len=50)
        assert out.startswith("x" * 50)
        assert "...<+" in out


class TestBuildItem:
    def test_keys_have_expected_prefixes(self, ledger_module: object) -> None:
        item = ledger_module._build_item(
            "alice", "s1", "tool_called", "search", "{}", "{}", "trace-1", 7
        )
        assert item["pk"] == "USER#alice"
        assert item["sk"].startswith("SESSION#s1#TS#")
        assert item["action"] == "tool_called"
        assert item["expires_at"] > 0


class TestRecordEvent:
    def test_disabled_returns_clean_message(
        self, ledger_module: object, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("LEDGER_ENABLED", "false")
        out = ledger_module.record_event.invoke(
            {"session_id": "s1", "action": "tool_called"}
        )
        assert "disabled" in out.lower()

    def test_unknown_action_rejected(self, ledger_module: object) -> None:
        out = ledger_module.record_event.invoke(
            {"session_id": "s1", "action": "not_real"}
        )
        assert "Unknown action" in out

    def test_writes_item_to_table(self, ledger_module: object) -> None:
        fake_table = MagicMock()
        with _patch_table(ledger_module, fake_table):
            out = ledger_module.record_event.invoke({
                "session_id": "s1",
                "action": "tool_called",
                "tool_name": "search",
                "request": '{"q":"hi"}',
                "response": "ok",
                "trace_id": "t-1",
                "user_id": "alice",
            })
        assert "Recorded 'tool_called'" in out
        fake_table.put_item.assert_called_once()
        item = fake_table.put_item.call_args.kwargs["Item"]
        assert item["pk"] == "USER#alice"
        assert item["tool_name"] == "search"

    def test_aws_failure_returns_error_string(self, ledger_module: object) -> None:
        fake_table = MagicMock()
        fake_table.put_item.side_effect = RuntimeError("boom")
        with _patch_table(ledger_module, fake_table):
            out = ledger_module.record_event.invoke({
                "session_id": "s1",
                "action": "tool_called",
                "user_id": "alice",
            })
        assert "record_event failed" in out


class TestQueryLedger:
    def test_disabled_returns_clean_message(
        self, ledger_module: object, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("LEDGER_ENABLED", "false")
        out = ledger_module.query_ledger.invoke({})
        assert "disabled" in out.lower()

    def test_returns_json_when_items_found(self, ledger_module: object) -> None:
        fake_table = MagicMock()
        fake_table.query.return_value = {
            "Items": [{"pk": "USER#alice", "action": "tool_called", "tool_name": "search"}]
        }
        with _patch_table(ledger_module, fake_table):
            out = ledger_module.query_ledger.invoke({"user_id": "alice", "session_id": "s1"})
        parsed = json.loads(out)
        assert parsed[0]["action"] == "tool_called"

    def test_empty_results_returns_status_string(self, ledger_module: object) -> None:
        fake_table = MagicMock()
        fake_table.query.return_value = {"Items": []}
        with _patch_table(ledger_module, fake_table):
            out = ledger_module.query_ledger.invoke({"user_id": "alice"})
        assert "No ledger entries" in out

    def test_action_filter_added_when_provided(self, ledger_module: object) -> None:
        fake_table = MagicMock()
        fake_table.query.return_value = {"Items": []}
        with _patch_table(ledger_module, fake_table):
            ledger_module.query_ledger.invoke({"user_id": "alice", "action": "tool_called"})
        kwargs = fake_table.query.call_args.kwargs
        assert "FilterExpression" in kwargs


class TestToolSurface:
    def test_both_tools_are_langchain_tools(self, ledger_module: object) -> None:
        assert hasattr(ledger_module.record_event, "invoke")
        assert hasattr(ledger_module.query_ledger, "invoke")
        assert ledger_module.record_event.name == "record_event"
        assert ledger_module.query_ledger.name == "query_ledger"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
