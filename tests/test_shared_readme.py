"""Prove new reusable providers and secret guard are discoverable; no Docker needed."""

import os
from pathlib import Path

os.environ.setdefault("TELEMETRY_ENABLED", "false")


def test_tp45_shared_providers_and_guard_listed():
    text = (Path(__file__).resolve().parents[1] / "shared/README.md").read_text()
    for path in ["crm/", "llm/", "security/secret_guard.py"]:
        assert f"| `{path}` |" in text
