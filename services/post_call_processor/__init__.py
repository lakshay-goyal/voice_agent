"""
Post-call processor worker: everything that happens AFTER a call is finalized.

Triggered by `call.finalized` (consumer group "post-call-processor"), in ONE transaction.
Step ids are the after-call steps of docs/ARCHITECTURE_REVIEW.md section 8e:
    A7.  store the transcript + recording in Cloud Storage (artifact references)
    A8.  register the provider's summary, or generate a simple one
    A9.  work out the customer's intent and the resolution status
    A10. record the call outcome in the CRM (only when the call has a customer)
    A11. ask the notification module to send the summary / support alerts
    A14. book ONE automatic callback for an unresolved call
and finally emit `call.post_processed`.

It also sends the LIVE human-handoff heads-up to support on `call.transfer_requested`
(handoff.py), so every notification text stays in notification_templates.py.
"""
