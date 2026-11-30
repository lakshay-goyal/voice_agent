"""Prove canonical contract rows agree with additive revamp contracts; no Docker needed."""

import os
from pathlib import Path

os.environ.setdefault("TELEMETRY_ENABLED", "false")

TEXT = (Path(__file__).resolve().parents[1] / "docs/CONTRACTS.md").read_text()


def row(start):
    return next(line for line in TEXT.splitlines() if line.replace("`", "").startswith(start))


def test_tp44_superseded_contract_rows_are_aligned():
    assert "crm_update_requested" in row("| call.post_processed |")
    assert "crm_updated" not in row("| call.post_processed |")
    assert "call-dispatcher" in row("| call.ended |")
    assert "notification" in row("| alert.raised |")
    simulator = TEXT.split("## Voice simulator API", 1)[1].split("## Commerce mock API", 1)[0]
    assert "crm_lookup" in simulator and "GET /calls/{provider_call_id}" in simulator
    assert "| CRM updater |" not in TEXT
    assert "lookup_crm_contact" in row("- Tool names:")
    assert "{timestamp}" not in row("Dedupe key:")
    assert "call.report.missing" in row("| reconcile_calls |")
    assert "max_stuck_job_resets" in row("| recover_stuck_jobs |")
    assert "stored object" in row("| retention_cleanup |")
    assert "LlmCallAnalyzer" in row("| Call analyzer |")
    assert "call.report.missing" in row("| call-lifecycle |")


def test_tp44_additive_contract_blocks_remain():
    # These are the actual headings/row markers read on merged T01–T13, then T14–T16.
    markers = [
        "### assistant-request order (001 T01)",
        "## Start-up secret guard (001-architecture-revamp T02)",
        "### Vapi webhook keys and call direction (001 T03)",
        "## Consumer prepare step and masked dead letters (001-architecture-revamp T04)",
        "## Report timeouts and late reports (001-architecture-revamp T05)",
        "## T06 — Shared CRM provider",
        "## T07 — LLM client for post-call analysis",
        "### Agent config providers (001 T08)",
        "## Two-phase notification delivery (001-architecture-revamp T09)",
        "## Provider status poll (001-architecture-revamp T10)",
        "## Post-call processing after the event split (001-architecture-revamp T11)",
        "Tool added by 001-architecture-revamp T12",
        "retention_cleanup and stored objects (001-architecture-revamp T13)",
    ]
    markers.extend(
        [
            "## LLM call analyzer (001 T14)",
            "## Late report enrichment in post-call (001 T15)",
            "## Stuck-job reset cap (001-architecture-revamp T16)",
        ]
    )
    for marker in markers:
        assert marker in TEXT, marker
