"""
Names of every domain event in the system (one place = no typos).

See docs/CONTRACTS.md for the payload of each event.
"""


class EventType:
    # --- call events (produced by the API from Vapi webhooks) ---
    """Keep event names consistent between the services that publish and consume them."""

    CALL_RECEIVED = "call.received"  # inbound call arrived
    CALL_STARTED = "call.started"  # customer picked up / call is live
    CALL_ENDED = "call.ended"  # customer hung up (status-update "ended")
    CALL_REPORT_RECEIVED = "call.report.received"  # final end-of-call report saved
    CALL_FAILED = "call.failed"  # could not connect / dial failed / missed webhooks
    CALL_TRANSFER_REQUESTED = "call.transfer_requested"  # agent asked for a human
    CALL_TRANSFERRED = "call.transferred"  # transfer report (forwarded or failed)

    # --- call jobs (produced by the scheduling interface + call dispatcher) ---
    CALL_JOB_SCHEDULED = "call_job.scheduled"
    CALL_JOB_DIALED = "call_job.dialed"
    CALL_JOB_FAILED = "call_job.failed"
    CALL_JOB_DEFERRED = "call_job.deferred"  # not allowed right now (hours / quota) -> later
    CALL_JOB_BLOCKED = "call_job.blocked"  # never allowed (do-not-call / no consent)
    CALL_JOB_RECONCILED = "call_job.reconciled"  # uncertain dial outcome was repaired

    # --- tools (produced by the API tool gateway) ---
    TOOL_REQUESTED = "tool.requested"
    TOOL_SUCCEEDED = "tool.succeeded"
    TOOL_FAILED = "tool.failed"

    # --- follow-up events (produced by consumers) ---
    CALL_FINALIZED = "call.finalized"  # call lifecycle
    NOTIFICATION_REQUESTED = "notification.requested"  # post-call processor / workflow engine
    NOTIFICATION_SENT = "notification.sent"  # notification service
    NOTIFICATION_FAILED = "notification.failed"  # notification service
    USAGE_RECORDED = "usage.recorded"  # usage metering (rated usage)
    BILLING_USAGE_ACCRUED = "billing.usage.accrued"  # billing (charge added to the open invoice)
    CALL_POST_PROCESSED = "call.post_processed"  # post-call processor (intent, resolution, follow-ups)

    # --- agent configuration (produced by the API) ---
    CONFIG_CREATED = "config.created"
    CONFIG_UPDATED = "config.updated"  # a new version was saved
    CONFIG_ACTIVATED = "config.activated"  # a version became the tenant default

    # --- campaigns (bulk outbound) ---
    CAMPAIGN_CREATED = "campaign.created"  # API
    CAMPAIGN_LAUNCHED = "campaign.launched"  # workflow engine (call jobs were created)

    # --- commerce / CRM (produced by the API from commerce webhooks) ---
    COMMERCE_ORDER_DELAYED = "commerce.order_delayed"
    COMMERCE_REFUND_REQUESTED = "commerce.refund_requested"
    COMMERCE_ORDER_SHIPPED = "commerce.order_shipped"

    # --- inbound e-mail (002-context-agent) ---
    EMAIL_RECEIVED = "email.received"  # API, from the e-mail webhook; the body stays in customer_emails

    # --- billing + payments ---
    INVOICE_FINALIZED = "invoice.finalized"  # billing
    PAYMENT_INITIATED = "payment.initiated"  # billing
    PAYMENT_SUCCEEDED = "payment.succeeded"  # billing or API (payment webhook)
    PAYMENT_FAILED = "payment.failed"  # billing or API (payment webhook)

    # --- storage ---
    ARTIFACT_STORED = "artifact.stored"  # post-call processor / API (knowledge upload)

    # --- operations ---
    ALERT_RAISED = "alert.raised"  # scheduler / dispatcher / relay -> notification

    # --- report timeouts (001-architecture-revamp T05) ---
    CALL_REPORT_MISSING = "call.report.missing"
    CALL_REPORT_ENRICHED = "call.report.enriched"

    # --- post-call follow-ups (001 T11) ---
    POST_CALL_ARTIFACTS_REQUESTED = "post_call.artifacts_requested"
    POST_CALL_ANALYSIS_REQUESTED = "post_call.analysis_requested"
    POST_CALL_CRM_UPDATE_REQUESTED = "post_call.crm_update_requested"


# Every commerce event type, handy for consumers that want "commerce.*".
COMMERCE_EVENT_TYPES = {
    EventType.COMMERCE_ORDER_DELAYED,
    EventType.COMMERCE_REFUND_REQUESTED,
    EventType.COMMERCE_ORDER_SHIPPED,
}
