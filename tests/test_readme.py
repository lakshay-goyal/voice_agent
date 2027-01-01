"""Prove the reference guide keeps its Vapi checklist and known limits; no Docker needed."""

import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from pathlib import Path


def test_tp21_reference_covers_real_vapi_workflow_and_provider_switch():
    text = (Path(__file__).resolve().parents[1] / "docs/REFERENCE.md").read_text()
    assert "### Manual Vapi test checklist" in text
    section = text.split("### Manual Vapi test checklist", 1)[1].split("\n## ", 1)[0]
    for value in ["12", "13", "14", "15", "24", "llm_provider", "voice_provider", "llm_model", "voice_id"]:
        assert value in section


def test_tp43_reference_explains_residual_limits():
    text = (Path(__file__).resolve().parents[1] / "docs/REFERENCE.md").read_text()
    section = text.split("## 7. Known limitations", 1)[1]
    for keyword in [
        "secret guard",
        "replay",
        "late_report_duration_drift_seconds",
        "?phone=",
        "Anthropic",
        "SMTP",
        "active forever",
        "found: false",
        "orphan",
        "mask_pii_text",
        "slow dispatcher",
        "AGE_MINUTES",
        "ARCHITECTURE_REVIEW.md",
    ]:
        assert keyword in section, keyword
    for removed in [
        "it does not poll the provider",
        "Retention deletes artifact rows, not the stored objects",
        "is not reconciled at all",
    ]:
        assert removed not in section
    assert "### Manual Vapi test checklist" in text
