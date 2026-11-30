"""Prove spec 08 provider behavior; no Docker needed except repository tests."""

import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from pathlib import Path


def test_tp21_readme_covers_real_vapi_workflow_and_provider_switch():
    text = (Path(__file__).resolve().parents[1] / "README.md").read_text()
    assert "### Manual Vapi test checklist" in text
    section = text.split("### Manual Vapi test checklist", 1)[1].split("\n## ", 1)[0]
    for value in ["12", "13", "14", "15", "24", "llm_provider", "voice_provider", "llm_model", "voice_id"]:
        assert value in section
