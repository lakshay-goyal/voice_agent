"""Unit tests for picking the simulator scenario from the call reason (one rule, in the voice simulator)."""

from services.call_dispatcher.call_reason import find_order_id
from services.voice_simulator.call_session import OUTBOUND_CALL_TYPE, CallSession
from services.voice_simulator.scenarios.factory import choose_scenario_name, scenario_for_reason
from shared.voice.assistant_builder import build_assistant


def test_default_demo_reasons_keep_their_scenarios():
    assert scenario_for_reason("Follow up on refund request") == "happy"
    assert scenario_for_reason(None) == "happy"
    assert scenario_for_reason("Customer did not pick up - no answer test") == "no_answer"
    assert scenario_for_reason("Reminder call - no-answer test") == "no_answer"
    assert scenario_for_reason("Complaint about delivery") == "needs_ticket"
    assert scenario_for_reason("Customer complaint, open a ticket") == "needs_ticket"


def test_transfer_and_human_go_to_transfer():
    assert scenario_for_reason("Customer asked to talk to a human") == "transfer"
    assert scenario_for_reason("Transfer to billing team") == "transfer"
    assert scenario_for_reason("Billing dispute - customer wants a human, transfer the call") == "transfer"


def test_transfer_wins_over_ticket_and_no_answer_spelling_is_checked_last():
    # Same results the old dispatcher + simulator pair gave together.
    assert scenario_for_reason("Complaint: customer wants a human") == "transfer"
    assert scenario_for_reason("Order ORD-1 delayed - no-answer retry") == "order_status"


def test_order_and_delay_go_to_order_status():
    assert scenario_for_reason("Your order ORD-1001 is delayed") == "order_status"
    assert scenario_for_reason("Shipping delay notice") == "order_status"
    assert scenario_for_reason("Order ORD-1001 delayed - proactive update call") == "order_status"
    assert scenario_for_reason("Refund request for order ORD-1001 - confirm details") == "order_status"


def test_explicit_scenario_wins_over_the_reason():
    assert choose_scenario_name("no_answer", "Follow up on refund request") == "no_answer"
    assert choose_scenario_name("happy", "Transfer to billing team") == "transfer"
    assert choose_scenario_name("made-up", "Shipping delay notice") == "order_status"


def test_order_id_is_found_in_the_reason():
    assert find_order_id("Your order ord-1234 is delayed") == "ORD-1234"
    assert find_order_id("Follow up on refund request") is None


def test_simulator_reads_the_reason_the_dispatcher_puts_in_the_assistant():
    # The dispatcher no longer sends a scenario: the simulator reads the reason from the prompt.
    agent_config = {
        "system_prompt": "You are a helpful agent.",
        "name": "Agent",
        "first_message": "Hi",
        "enabled_tools": [],
    }
    assistant = build_assistant(
        agent_config,
        server_url="http://api",
        webhook_secret="secret",
        customer_name="Ada",
        call_reason="Transfer to billing team",
    )
    call_session = CallSession(
        provider_call_id="sim-1",
        call_type=OUTBOUND_CALL_TYPE,
        customer_phone="+15550001111",
        assistant=assistant,
    )

    assert call_session.call_reason == "Transfer to billing team"
    assert choose_scenario_name(None, call_session.call_reason) == "transfer"


def test_tp01_crm_reason_and_priority():
    assert scenario_for_reason("CRM lookup - read back my contact") == "crm_lookup"
    assert scenario_for_reason("crm and order ORD-1") == "crm_lookup"
    assert scenario_for_reason("Transfer, crm") == "transfer"


def test_tp03_explicit_crm_scenario():
    from services.voice_simulator.scenarios.crm_lookup import CrmLookupScenario
    from services.voice_simulator.scenarios.factory import create_scenario

    assert isinstance(create_scenario("crm_lookup"), CrmLookupScenario)
    assert choose_scenario_name("crm_lookup", None) == "crm_lookup"


def test_tp54_crm_preserves_higher_priority_and_legacy_spelling():
    assert scenario_for_reason("CRM no answer") == "no_answer"
    assert scenario_for_reason("CRM complaint") == "needs_ticket"
    assert scenario_for_reason("CRM no-answer") == "crm_lookup"
