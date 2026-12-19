"""Write-path wiring of the lesson quality gate (tools.py surface).

Covers the two integration points chosen for audit #13:
1. ``hindsight_validate_lesson`` — dry-run gate tool (never writes).
2. ``hindsight_retain`` with ``validate=true`` — opt-in write-path gate.
"""

import json
from unittest.mock import MagicMock

from hindsight.tools import RETAIN_SCHEMA, VALIDATE_LESSON_SCHEMA, ToolHandler

GOOD_CONTENT = (
    "If the retain batch size increases above 32 items then p95 latency will "
    "degrade by more than 15%; measure the threshold at 32 and compare against "
    "the baseline run before changing the writer; we should implement a batch "
    "cap in retain.py and add a pytest metric assertion."
)


def _handler() -> ToolHandler:
    return ToolHandler(
        client_manager=MagicMock(),
        retain_manager=MagicMock(),
        recall_manager=MagicMock(),
        get_mode=MagicMock(return_value="hybrid"),
        get_bank_id=MagicMock(return_value="bank-1"),
        get_api_key=MagicMock(return_value=""),
        get_api_url=MagicMock(return_value=""),
        get_config=MagicMock(return_value={}),
    )


class TestGateWiring:
    def test_validate_tool_schema_exposed(self):
        schemas = _handler().get_schemas()
        names = [s["name"] for s in schemas]
        assert "hindsight_validate_lesson" in names
        assert VALIDATE_LESSON_SCHEMA["parameters"]["required"] == ["content"]

    def test_retain_schema_advertises_validate_and_citations(self):
        props = RETAIN_SCHEMA["parameters"]["properties"]
        assert props["validate"]["type"] == "boolean"
        assert props["citations"]["type"] == "array"

    def test_validate_tool_dry_run_fail(self, tmp_path, monkeypatch):
        monkeypatch.setenv(
            "HINDSIGHT_REJECTED_LESSONS_LOG", str(tmp_path / "rejected.jsonl")
        )
        out = _handler().handle_tool_call(
            "hindsight_validate_lesson", {"content": "always is good"}
        )
        payload = json.loads(out)["result"]
        assert payload["passed"] is False
        assert "FAIL" in payload["summary"]
        # The dry-run tool still records failures in the audit trail, matching
        # the legacy contract (FAIL → rejected_lessons.log).
        audit = (tmp_path / "rejected.jsonl").read_text().strip().splitlines()
        assert len(audit) == 1

    def test_validate_tool_dry_run_pass(self, tmp_path, monkeypatch):
        evidence = tmp_path / "evidence.md"
        evidence.write_text("evidence")
        monkeypatch.setenv(
            "HINDSIGHT_REJECTED_LESSONS_LOG", str(tmp_path / "rejected.jsonl")
        )
        out = _handler().handle_tool_call(
            "hindsight_validate_lesson",
            {"content": GOOD_CONTENT, "context": "pattern_discovery", "citations": [str(evidence)]},
        )
        payload = json.loads(out)["result"]
        assert payload["passed"] is True
        assert "PASS" in payload["summary"]
        assert not (tmp_path / "rejected.jsonl").exists()

    def test_retain_with_validate_rejects_and_does_not_write(self, tmp_path, monkeypatch):
        monkeypatch.setenv(
            "HINDSIGHT_REJECTED_LESSONS_LOG", str(tmp_path / "rejected.jsonl")
        )
        handler = _handler()
        out = handler.handle_tool_call(
            "hindsight_retain", {"content": "always is good", "validate": True}
        )
        result = json.loads(out)["result"]
        assert "rejected" in result.lower()
        handler._retain_manager._retain_batch.assert_not_called()
        # The rejection is recorded in the audit trail
        audit = (tmp_path / "rejected.jsonl").read_text().strip().splitlines()
        assert len(audit) == 1
        assert json.loads(audit[0])["validation"]["passed"] is False

    def test_retain_with_validate_pass_writes(self, tmp_path, monkeypatch):
        evidence = tmp_path / "evidence.md"
        evidence.write_text("evidence")
        monkeypatch.setenv(
            "HINDSIGHT_REJECTED_LESSONS_LOG", str(tmp_path / "rejected.jsonl")
        )
        handler = _handler()
        out = handler.handle_tool_call(
            "hindsight_retain",
            {
                "content": GOOD_CONTENT,
                "context": "pattern_discovery",
                "citations": [str(evidence)],
                "validate": True,
            },
        )
        assert json.loads(out)["result"] == "Memory stored successfully."
        handler._retain_manager._retain_batch.assert_called_once()

    def test_retain_without_validate_skips_gate(self):
        handler = _handler()
        out = handler.handle_tool_call(
            "hindsight_retain", {"content": "always is good"}
        )
        assert json.loads(out)["result"] == "Memory stored successfully."
        handler._retain_manager._retain_batch.assert_called_once()
