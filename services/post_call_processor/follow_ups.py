"""Build the payloads connecting independently retried post-call steps."""


def build_artifacts_requested_payload(recording_url: str | None, has_transcript: bool) -> dict:
    """Describe available artifacts; the handler reads their current DB contents."""
    return {"recording_url": recording_url, "has_transcript": has_transcript}


def needs_artifacts(recording_url: str | None, has_transcript: bool) -> bool:
    """No-answer calls with no conversation or recording need no archive event."""
    return bool(recording_url) or has_transcript


def build_analysis_requested_payload(
    outcome: str, ended_reason: str | None, provider_summary: str | None
) -> dict:
    """Preserve the outcome and treat a blank provider summary as absent."""
    return {
        "outcome": outcome,
        "ended_reason": ended_reason,
        "provider_summary": provider_summary if provider_summary and provider_summary.strip() else None,
    }


def build_crm_update_requested_payload(
    customer_id, intent: str, resolution_status: str, summary: str
) -> dict:
    """Carry the conclusions that were reported when analysis committed."""
    return {
        "customer_id": str(customer_id),
        "intent": intent,
        "resolution_status": resolution_status,
        "summary": summary,
    }


def build_post_processed_payload(
    intent: str,
    resolution_status: str,
    summary: str,
    crm_update_requested: bool,
    notification_requested: bool,
    callback_call_job_id: str | None,
) -> dict:
    """Report completion of analysis separately from the deferred CRM write."""
    return {
        "intent": intent,
        "resolution_status": resolution_status,
        "summary": summary,
        "crm_update_requested": crm_update_requested,
        "notification_requested": notification_requested,
        "callback_call_job_id": callback_call_job_id,
    }
