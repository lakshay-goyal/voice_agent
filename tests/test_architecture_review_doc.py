"""Prove current review statuses, citations and residual limits; no Docker needed."""

import os
import re
from pathlib import Path

os.environ.setdefault("TELEMETRY_ENABLED", "false")

ROOT = Path(__file__).resolve().parents[1]
TEXT = (ROOT / "docs/ARCHITECTURE_REVIEW.md").read_text()
LIMIT_KEYWORDS = [
    "config_cache_seconds",
    "secret guard",
    "replay",
    "CARD_PATTERN",
    "error_message",
    "late_report_duration_drift_seconds",
    "report_missing_at",
    "?phone=",
    "Anthropic",
    "SMTP",
    "never resent",
    "lost call.started",
    "active forever",
    "endedReason",
    "put_object",
    "found: false",
    "tool_invocations.result",
    "orphan",
    "mask_pii_text",
    "DialFailureRecorder",
    "slow dispatcher",
    "generated summary",
]


def test_tp38_workflow_rows_match_real_paths_and_symbols():
    section = TEXT.split("## 8.", 1)[1].split("### 8f.", 1)[0]
    rows = {row.split("|")[1].strip(): row.split("|") for row in section.splitlines() if row.startswith("| ")}
    for step in ["5", "20", "E10", "A7", "A8", "A9", "A10", "A12"]:
        assert rows[step][-2].strip().startswith("matches"), step
        current_path = None
        for reference in re.findall(r"`([^`]+)`", rows[step][-3]):
            path = reference.split(":")[0]
            if "/" in path:
                current_path = ROOT / (path if path.startswith(("shared/", "db/")) else "services/" + path)
                assert current_path.is_file(), reference
            elif current_path is not None:
                assert reference.split(".")[0] in current_path.read_text(), reference


def test_tp39_gaps_closed_with_task_evidence():
    section = TEXT.split("### 8f.", 1)[1].split("## 9.", 1)[0]
    for number in range(2, 10):
        line = next(line for line in section.splitlines() if line.startswith(f"- **G{number} "))
        assert "FIXED (" in line and re.search(r"T\d+", line), line


def test_tp40_findings_counts_match_status_table():
    summary = TEXT.split("### 2a.", 1)[1].split("### 2b.", 1)[0]
    rows = {
        line.split("|")[1].strip(): line.split("|")[-2].strip()
        for line in summary.splitlines()
        if line.startswith("| F")
    }
    for finding in ["F3", "F14", "F18", "F19", "F24", "F28"]:
        assert rows[finding].startswith("**fixed**"), finding
    assert "not deleted" not in rows["F22"]
    counts = TEXT.split("**Status today:**", 1)[1].split("### 2a.", 1)[0]
    for status in ["fixed", "partly fixed", "open"]:
        count = sum(value.startswith(f"**{status}**") for value in rows.values())
        assert f"**{count} {status}**" in counts


def test_tp41_structure_items_fixed():
    section = TEXT.split("## 9.", 1)[1]
    for item in ["S7", "S16", "S18"]:
        row = next(line for line in section.splitlines() if line.startswith(f"| {item} |"))
        assert "**Fixed:**" in row, item


def test_tp42_limits_are_explicit_without_superseded_claims():
    section = TEXT.split("## 6. Known remaining limitations", 1)[1].split("## 7.", 1)[0]
    for keyword in LIMIT_KEYWORDS + [
        "emulators",
        "embedding",
        "Twilio",
        "SSO",
        "dashboard",
        "per stream",
        "Grafana",
    ]:
        assert keyword.lower() in section.lower(), keyword
    for removed in [
        "Missed-webhook reconciliation is timeout only",
        "but not the stored objects",
        "is unique globally",
        "Open review findings",
    ]:
        assert removed not in section
