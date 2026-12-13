"""Scripted call scenarios (happy path, needs a ticket, no answer, transfer, order status)."""

from services.voice_simulator.scenarios.factory import SCENARIO_NAMES, create_scenario

__all__ = ["create_scenario", "SCENARIO_NAMES"]
