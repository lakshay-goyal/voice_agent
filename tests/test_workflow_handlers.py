"""Pure-logic tests for the workflow engine (no database, no Docker)."""

from uuid import UUID, uuid4

from shared.events import EventType
from services.workflow_engine.billing_workflows import build_payment_failed_email
from services.workflow_engine.campaign_workflows import (
    DECISION_SCHEDULE,
    DECISION_SKIP_DO_NOT_CALL,
    DECISION_SKIP_UNKNOWN_CUSTOMER,
    build_campaign_idempotency_key,
    campaign_can_be_launched,
    classify_campaign_customer,
)
from services.workflow_engine.commerce_workflows import (
    build_commerce_idempotency_key,
    build_order_delayed_reason,
    build_order_shipped_sms,
    build_refund_requested_reason,
)
from services.workflow_engine.consumer import WorkflowEngineConsumer
from services.workflow_engine.dispatch_table import WORKFLOW_HANDLERS, find_handler
from services.workflow_engine.payload_parsing import parse_uuid_list, parse_uuid_or_none


def test_order_delayed_reason_mentions_order_for_dispatcher_scenario():
    reason = build_order_delayed_reason("1001")
    assert reason == "Order 1001 delayed - proactive update call"
    assert "order" in reason.lower()


def test_refund_reason_mentions_order():
    reason = build_refund_requested_reason("55")
    assert reason == "Refund request for order 55 - confirm details"
    assert "order" in reason.lower()


def test_idempotency_keys_are_stable():
    assert build_commerce_idempotency_key("evt-1") == "commerce:evt-1"
    campaign_id = UUID("00000000-0000-0000-0000-0000000000aa")
    customer_id = UUID("00000000-0000-0000-0000-0000000000bb")
    assert build_campaign_idempotency_key(campaign_id, customer_id) == f"campaign:{campaign_id}:{customer_id}"


def test_order_shipped_sms_is_an_sms_without_recipient():
    payload = build_order_shipped_sms("Ann", "9")
    assert payload["channel"] == "sms"
    assert "9" in payload["body"] and "Ann" in payload["body"]
    assert "recipient" not in payload  # the handler adds the trusted phone number


def test_order_shipped_sms_without_name():
    assert build_order_shipped_sms(None, "9")["body"].startswith("Hi,")


def test_payment_failed_email():
    payload = build_payment_failed_email(
        {"invoice_id": "inv-1", "amount": 12.5, "currency": "USD", "error": "declined"}
    )
    assert payload["channel"] == "email"
    assert "inv-1" in payload["subject"]
    assert "declined" in payload["body"]


def test_payment_failed_email_does_not_promise_a_retry():
    """reconcile_payments repeats only 'pending' payments; a 'failed' one needs a human."""
    body = build_payment_failed_email({"invoice_id": "inv-1"})["body"]
    assert "will retry" not in body.lower()
    assert "will not try this charge again automatically" in body


def test_classify_campaign_customer():
    assert (
        classify_campaign_customer(customer_found_in_tenant=False, do_not_call=False)
        == DECISION_SKIP_UNKNOWN_CUSTOMER
    )
    assert (
        classify_campaign_customer(customer_found_in_tenant=True, do_not_call=True)
        == DECISION_SKIP_DO_NOT_CALL
    )
    assert classify_campaign_customer(customer_found_in_tenant=True, do_not_call=False) == DECISION_SCHEDULE


def test_only_created_campaigns_are_launched():
    assert campaign_can_be_launched("created")
    assert not campaign_can_be_launched("launched")
    assert not campaign_can_be_launched("completed")


def test_parse_uuid_helpers():
    good = uuid4()
    assert parse_uuid_or_none(str(good)) == good
    assert parse_uuid_or_none("not-a-uuid") is None
    assert parse_uuid_or_none(None) is None
    valid, invalid = parse_uuid_list([str(good), "junk", str(good)])
    assert valid == [good]  # duplicates removed, order kept
    assert invalid == ["junk"]
    assert parse_uuid_list("not a list") == ([], [])


def test_dispatch_table_covers_contract_events():
    expected = {
        EventType.COMMERCE_ORDER_DELAYED,
        EventType.COMMERCE_REFUND_REQUESTED,
        EventType.COMMERCE_ORDER_SHIPPED,
        EventType.CAMPAIGN_CREATED,
        EventType.PAYMENT_FAILED,
        EventType.CALL_FINALIZED,  # no-answer redial (batch 2)
    }
    assert set(WORKFLOW_HANDLERS) == expected
    assert WorkflowEngineConsumer.interested_event_types == expected
    assert WorkflowEngineConsumer.consumer_name == "workflow-engine"
    assert find_handler("call.ended") is None
