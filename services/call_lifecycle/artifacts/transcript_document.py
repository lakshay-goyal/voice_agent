"""
Builds the transcript file we store in Cloud Storage for every ended call.

Pure functions (no database, no storage) so they are easy to unit test.
The output is deterministic JSON: the same call always gives the same
bytes, so a retried upload simply overwrites the object with identical data.
"""

import json
from typing import Any

TRANSCRIPT_ARTIFACT_KIND = "transcript"
TRANSCRIPT_CONTENT_TYPE = "application/json"
TRANSCRIPT_FILE_NAME = "transcript.json"
TRANSCRIPT_DOCUMENT_VERSION = 1


def build_transcript_document(
    call_id: str,
    tenant_id: str,
    transcript: str | None,
    summary: str | None,
    ended_reason: str | None,
    messages: list[dict[str, Any]],
) -> dict[str, Any]:
    """Collect everything a reviewer needs to read the conversation later."""
    clean_messages = []
    for position, message in enumerate(messages):
        clean_messages.append(
            {
                "position": position,
                "role": message.get("role") or "unknown",
                "content": message.get("content") or "",
                "spoken_at": message.get("spoken_at"),
            }
        )

    return {
        "document_version": TRANSCRIPT_DOCUMENT_VERSION,
        "tenant_id": tenant_id,
        "call_id": call_id,
        "ended_reason": ended_reason,
        "summary": summary,
        "transcript": transcript or "",
        "messages": clean_messages,
    }


def encode_transcript_document(document: dict[str, Any]) -> bytes:
    """JSON with sorted keys -> identical bytes for identical input."""
    return json.dumps(document, sort_keys=True, ensure_ascii=False, indent=2, default=str).encode("utf-8")
