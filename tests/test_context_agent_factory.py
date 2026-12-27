"""CONTEXT_AGENT_PROVIDER selects the agent; the local agents honour the interface. No Docker needed."""

import asyncio
import os
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import pytest

from shared.config import Settings
from shared.context_agent import ContextAgentUnavailableError, ContextQuestion, create_context_agent
from shared.context_agent.disabled_agent import DisabledContextAgent
from shared.context_agent.eve_agent import EveContextAgent
from shared.context_agent.fake_agent import FakeContextAgent

QUESTION = ContextQuestion(uuid4(), uuid4(), "Refund?")


@pytest.mark.parametrize(
    ("name", "agent_class"),
    [("disabled", DisabledContextAgent), (" EVE ", EveContextAgent), ("fake", FakeContextAgent)],
)
def test_provider_name_selects_the_agent(name, agent_class):
    agent = create_context_agent(Settings(_env_file=None, context_agent_provider=name))
    assert isinstance(agent, agent_class)


def test_agent_is_disabled_unless_somebody_switches_it_on(monkeypatch):
    monkeypatch.delenv("CONTEXT_AGENT_PROVIDER", raising=False)
    assert isinstance(create_context_agent(Settings(_env_file=None)), DisabledContextAgent)


def test_unknown_provider_is_rejected():
    with pytest.raises(ValueError, match="CONTEXT_AGENT_PROVIDER"):
        create_context_agent(Settings(_env_file=None, context_agent_provider="evee"))


@pytest.mark.parametrize(
    "agent",
    [DisabledContextAgent(), FakeContextAgent(unavailable=True), FakeContextAgent(delay_seconds=30)],
    ids=["disabled", "unavailable", "slow"],
)
def test_agents_without_an_answer_raise_the_shared_error(agent):
    with pytest.raises(ContextAgentUnavailableError):
        asyncio.run(agent.ask(QUESTION, 0.05))
