"""Keep historical doc tables separate from current workflow IDs; no Docker needed."""

import json
import os
import re
from pathlib import Path

os.environ.setdefault("TELEMETRY_ENABLED", "false")

ROOT = Path(__file__).resolve().parents[1]


def historical_row(section, row_id):
    line = next(line for line in section.splitlines() if line.startswith(f"| {row_id} |"))
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", line)[1:-1]]


def test_review_f1_historical_box_ids_keep_topics_and_table_columns():
    text = (ROOT / "docs/ARCHITECTURE_REVIEW.md").read_text()
    section = text.split("### 1a.", 1)[1].split("### 1b.", 1)[0]
    customer = historical_row(section, "5")
    assert len(customer) == 6
    assert customer[1:3] == ["Customer — Phone / voice", "ellipse"]
    assert "**implemented** (simulated)" in customer[3]
    assert "simulated caller" in customer[4]
    assert customer[5] == "External actor"
    storage = historical_row(section, "20")
    assert len(storage) == 6
    assert storage[1:3] == ["Cloud Storage — Knowledge / call artifacts", "box"]
    assert "**missing**" in storage[3]
    assert "minio_provider.py" in storage[4]
    assert "tenants/<tenant_id>/" in storage[5]


def test_review_f1_historical_build_step_keeps_commerce_scope():
    text = (ROOT / "docs/ARCHITECTURE_REVIEW.md").read_text()
    section = text.split("## 3.", 1)[1].split("## 4.", 1)[0]
    row = historical_row(section, "5")
    assert len(row) == 5
    assert row[1] == "Commerce: `CommerceProvider` + mock service"
    assert row[2] == "commerce"
    assert row[3] == "none (005 unused)"
    assert row[4] == "F25"


def test_review_f4_notification_result_map_cites_live_symbol():
    text = (ROOT / "docs/architecture_insights.html").read_text()
    match = re.search(r"const STEPS = (\[.*?\n\])\.map\(", text, re.S)
    assert match
    steps = json.loads(re.sub(r",\s*\]", "]", match[1]))
    result_step = next(row for row in steps if row[0] == "A13")
    assert result_step[4] == ["notification_service/consumer.py · _record_result"]
    source = (ROOT / "services/notification_service/consumer.py").read_text()
    assert "async def _record_result(" in source
