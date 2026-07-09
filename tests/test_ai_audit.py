"""Tests for AI prompt registry, audit log, and tracked client."""

import json

from droneforge.ai.audit import AIAuditLog, AIOperation
from droneforge.ai.client import TrackedClient
from droneforge.ai.prompts import PromptRegistry, get_registry


def test_prompt_registry_register():
    """Register a prompt, get it back."""
    reg = PromptRegistry()
    pv = reg.register("test-prompt", "You are a helper.", "Do {task}")
    assert pv.name == "test-prompt"
    assert pv.version == 1
    assert pv.id == "test-prompt-v1"
    assert pv.system == "You are a helper."
    assert pv.user_template == "Do {task}"
    assert pv.content_hash.startswith("sha256:")

    got = reg.get("test-prompt")
    assert got == pv


def test_prompt_registry_version_increment():
    """Same name, different content -> version bumps."""
    reg = PromptRegistry()
    v1 = reg.register("evolving", "System v1", "User v1")
    assert v1.version == 1

    v2 = reg.register("evolving", "System v2", "User v2")
    assert v2.version == 2
    assert v2.id == "evolving-v2"
    assert v2.content_hash != v1.content_hash

    # Latest should be v2
    assert reg.get("evolving") == v2
    # v1 still accessible
    assert reg.get_version("evolving", 1) == v1


def test_prompt_registry_no_bump_same_content():
    """Same content -> same version, no bump."""
    reg = PromptRegistry()
    v1 = reg.register("stable", "System", "User")
    v1_again = reg.register("stable", "System", "User")
    assert v1_again.version == 1
    assert v1_again.id == v1.id
    assert v1_again.content_hash == v1.content_hash


def test_prompt_registry_builtin_prompts():
    """Extraction, interview, and triage prompts are pre-registered."""
    reg = get_registry()
    prompts = reg.all_prompts()
    names = {p.name for p in prompts}

    # Extraction prompts for each component kind
    assert "extraction-motor" in names
    assert "extraction-esc" in names
    assert "extraction-battery" in names
    assert "extraction-prop" in names
    assert "extraction-fc" in names

    # Interview and triage prompts
    assert "interview" in names
    assert "triage" in names

    # Verify content is non-empty
    motor = reg.get("extraction-motor")
    assert "JSON" in motor.system
    assert motor.version >= 1

    interview = reg.get("interview")
    assert "mission.yaml" in interview.system


def test_ai_operation_record(tmp_path):
    """Write and read back an operation."""
    log = AIAuditLog(tmp_path / "audit.jsonl")
    op = AIOperation(
        operation_id="op-001",
        timestamp_utc="2026-07-09T12:00:00+00:00",
        prompt_id="extraction-motor-v1",
        prompt_version=1,
        prompt_hash="sha256:abc123",
        model_id="test-model",
        input_tokens=100,
        output_tokens=50,
        duration_ms=250,
        status="success",
        result_summary="extracted motor params",
    )
    log.record(op)

    ops = log.operations()
    assert len(ops) == 1
    assert ops[0].operation_id == "op-001"
    assert ops[0].prompt_id == "extraction-motor-v1"
    assert ops[0].status == "success"
    assert ops[0].duration_ms == 250
    assert ops[0].model_id == "test-model"

    # Verify JSONL format
    lines = (tmp_path / "audit.jsonl").read_text().strip().split("\n")
    assert len(lines) == 1
    parsed = json.loads(lines[0])
    assert parsed["operation_id"] == "op-001"


def test_ai_audit_log_summary(tmp_path):
    """Summary stats correct."""
    log = AIAuditLog(tmp_path / "audit.jsonl")

    # Record a few operations
    for i in range(3):
        log.record(AIOperation(
            operation_id=f"op-{i}",
            timestamp_utc=f"2026-07-09T12:0{i}:00+00:00",
            prompt_id="extraction-motor-v1",
            prompt_version=1,
            prompt_hash="sha256:aaa",
            duration_ms=100 + i * 50,
            status="success",
        ))
    log.record(AIOperation(
        operation_id="op-err",
        timestamp_utc="2026-07-09T12:05:00+00:00",
        prompt_id="interview-v1",
        prompt_version=1,
        prompt_hash="sha256:bbb",
        duration_ms=500,
        status="error",
        error="timeout",
    ))

    s = log.summary()
    assert s["total"] == 4
    assert s["by_prompt"]["extraction-motor"] == 3
    assert s["by_prompt"]["interview"] == 1
    assert s["by_status"]["success"] == 3
    assert s["by_status"]["error"] == 1
    assert s["avg_duration_ms"] is not None
    assert s["avg_duration_ms"] == round((100 + 150 + 200 + 500) / 4)


def test_tracked_client_records_success(tmp_path):
    """TrackedClient logs successful calls."""
    class FakeClient:
        def complete(self, system: str, user: str) -> str:
            return "extracted: motor XYZ"

    log = AIAuditLog(tmp_path / "audit.jsonl")
    client = TrackedClient(FakeClient(), log, model_id="fake-v1")

    result = client.complete("You extract.", "Datasheet here.", prompt_id="extraction-motor")
    assert result == "extracted: motor XYZ"

    ops = log.operations()
    assert len(ops) == 1
    assert ops[0].status == "success"
    assert ops[0].model_id == "fake-v1"
    assert ops[0].duration_ms is not None
    assert ops[0].duration_ms >= 0
    assert ops[0].input_tokens is not None
    assert ops[0].output_tokens is not None
    assert ops[0].result_summary == "extracted: motor XYZ"


def test_tracked_client_records_error(tmp_path):
    """TrackedClient logs errors from inner client."""
    class FailClient:
        def complete(self, system: str, user: str) -> str:
            raise RuntimeError("provider down")

    log = AIAuditLog(tmp_path / "audit.jsonl")
    client = TrackedClient(FailClient(), log, model_id="fail-v1")

    try:
        client.complete("sys", "usr")
    except RuntimeError:
        pass

    ops = log.operations()
    assert len(ops) == 1
    assert ops[0].status == "error"
    assert "provider down" in ops[0].error


def test_audit_log_filter_by_prompt(tmp_path):
    """Filter operations by prompt name."""
    log = AIAuditLog(tmp_path / "audit.jsonl")

    log.record(AIOperation(
        operation_id="op-1",
        timestamp_utc="2026-07-09T12:00:00+00:00",
        prompt_id="extraction-motor-v1",
        prompt_version=1,
        prompt_hash="sha256:aaa",
        status="success",
    ))
    log.record(AIOperation(
        operation_id="op-2",
        timestamp_utc="2026-07-09T12:01:00+00:00",
        prompt_id="interview-v1",
        prompt_version=1,
        prompt_hash="sha256:bbb",
        status="success",
    ))
    log.record(AIOperation(
        operation_id="op-3",
        timestamp_utc="2026-07-09T12:02:00+00:00",
        prompt_id="extraction-motor-v2",
        prompt_version=2,
        prompt_hash="sha256:ccc",
        status="success",
    ))

    motor_ops = log.operations(prompt_name="extraction-motor")
    assert len(motor_ops) == 2
    assert all("extraction-motor" in o.prompt_id for o in motor_ops)

    interview_ops = log.operations(prompt_name="interview")
    assert len(interview_ops) == 1
    assert interview_ops[0].prompt_id == "interview-v1"
