"""Unit tests for picking the simulator scenario from the call reason."""

from services.call_dispatcher.scenarios import choose_scenario, find_order_id


def test_default_demo_reasons_keep_their_scenarios():
    assert choose_scenario("Follow up on refund request") == "happy"
    assert choose_scenario(None) == "happy"
    assert choose_scenario("Customer did not pick up - no answer test") == "no_answer"
    assert choose_scenario("Complaint about delivery") == "needs_ticket"


def test_transfer_and_human_go_to_transfer():
    assert choose_scenario("Customer asked to talk to a human") == "transfer"
    assert choose_scenario("Transfer to billing team") == "transfer"


def test_order_and_delay_go_to_order_status():
    assert choose_scenario("Your order ORD-1001 is delayed") == "order_status"
    assert choose_scenario("Shipping delay notice") == "order_status"


def test_order_id_is_found_in_the_reason():
    assert find_order_id("Your order ord-1234 is delayed") == "ORD-1234"
    assert find_order_id("Follow up on refund request") is None
