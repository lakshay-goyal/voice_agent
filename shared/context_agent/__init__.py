"""Ask an external agent one question about one call and get a grounded answer in time.

base.py defines the interface and its data; eve_agent.py talks to the Eve agent
(context_agent/, serverless on Vercel) and eve_stream.py reads its event stream;
disabled_agent.py and fake_agent.py need no network; factory.py selects one.
"""

from shared.context_agent.base import (
    ContextAgent,
    ContextAgentUnavailableError,
    ContextAnswer,
    ContextQuestion,
)
from shared.context_agent.factory import create_context_agent

__all__ = [
    "ContextAgent",
    "ContextAgentUnavailableError",
    "ContextAnswer",
    "ContextQuestion",
    "create_context_agent",
]
