"""Prove the architecture map describes merged code; text only, no Docker needed."""

import json
import os
import re
from pathlib import Path

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import pytest

ROOT = Path(__file__).resolve().parents[1]
TEXT = (ROOT / "docs/architecture_insights.html").read_text()
STEP_GAPS = {
    "5": ["G2"],
    "20": ["G7"],
    "E10": ["G3", "G4"],
    "A7": ["G9"],
    "A8": ["G8"],
    "A9": ["G8", "G9"],
    "A10": ["G7", "G9"],
    "A12": ["G6"],
}


def load_array(name):
    match = re.search(r"const " + name + r" = (\[.*?\n\])(?:\.map\(|;)", TEXT, re.S)
    assert match, name
    body = re.sub(r"^\s*//.*$", "", match[1], flags=re.M)
    return json.loads(re.sub(r",\s*\]", "]", body))


def assert_reference(reference):
    path, _, name = reference.partition(" · ")
    resolved = ROOT / (path if path.startswith(("shared/", "db/")) else "services/" + path)
    assert resolved.is_file(), reference
    if name:
        assert name.split(".")[0] in resolved.read_text(), reference


def test_tp34_workflow_steps_are_complete():
    steps = load_array("STEPS")
    assert all(row[5] != "partial" for row in steps)
    by_id = {row[0]: row for row in steps}
    for step, gaps in STEP_GAPS.items():
        assert by_id[step][5] == "ok", step
        assert by_id[step][7] == gaps, step


def test_tp35_workflow_references_exist_after_rebase():
    by_id = {row[0]: row for row in load_array("STEPS")}
    for step in STEP_GAPS:
        for reference in by_id[step][4]:
            assert_reference(reference)


def test_tp36_gaps_findings_audit_and_events_describe_revamp():
    assert all(row[1] == "fixed" for row in load_array("GAPS"))
    assert all(row[3] == "fixed" for row in load_array("FINDINGS"))
    assert all(row[3] != "open" for row in load_array("AUDIT"))
    events = {row[0]: row for row in load_array("EVENTS")}
    for name in [
        "call.report.missing",
        "call.report.enriched",
        "post_call.artifacts_requested",
        "post_call.analysis_requested",
        "post_call.crm_update_requested",
    ]:
        assert name in events
    assert "call-dispatcher" in events["call.ended"][1]
    assert "notification" in events["alert.raised"][1]


@pytest.mark.parametrize("name", ["STEPS", "EVENTS", "BOXES", "FINDINGS", "AUDIT", "GAPS", "TEST_HISTORY"])
def test_tp37_every_data_array_is_json_compatible(name):
    assert load_array(name)


def test_tp37_counts_come_from_registry_and_test_history():
    from services.scheduler.jobs.registry import build_job_registry
    from shared.config import Settings

    boxes = {row[2]: row for row in load_array("BOXES")}
    count = len(build_job_registry(Settings(_env_file=None)))
    assert f"{count} named jobs" in boxes["Cloud Scheduler"][6]
    history = load_array("TEST_HISTORY")
    assert len(history) in (6, 7)
    measured = history[-1][1] if len(history) == 7 else 579
    assert f'kpi("{measured}", "", "Unit tests passing' in TEXT
    assert "Gaps still open (G1–G9 are fixed)" in TEXT
