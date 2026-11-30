"""
CallScenario = a script for one kind of fake phone call.

Each scenario only says WHAT happens on the call (play). The shared helpers here
handle HOW a call ends, so every scenario ends the same way - like real Vapi:
  1. status-update "ended"   (the customer hung up)
  2. end-of-call-report      (the final report: summary, transcript, recording, messages)
"""

import asyncio
import random
import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timezone

from services.voice_simulator.call_session import CallSession
from services.voice_simulator.recordings import recording_url_for
from services.voice_simulator.webhook_client import VapiWebhookClient

DEFAULT_QUESTION = "How long does shipping usually take?"


class CallScenario(ABC):
    """Define the scripted conversation and webhook sequence for a simulated call."""

    name: str = "base"

    @abstractmethod
    async def play(self, call_session: CallSession, webhook_client: VapiWebhookClient) -> None:
        """Send all webhooks for this call, in order."""

    # ----- helpers shared by all scenarios -----

    async def pause(self) -> None:
        """Small real delay so the call looks real but the demo still finishes in seconds."""
        await asyncio.sleep(random.uniform(0.3, 1.0))

    @staticmethod
    def new_tool_call_id() -> str:
        return f"tc-{uuid.uuid4()}"

    @staticmethod
    def customer_question(call_session: CallSession) -> str:
        """What the customer talks about: the call reason if we know it, else a common question."""
        return call_session.call_reason or DEFAULT_QUESTION

    async def search_knowledge(
        self, call_session: CallSession, webhook_client: VapiWebhookClient, query: str
    ) -> str:
        """Run search_knowledge_base and return a sentence the assistant can say."""
        call_session.add_message("tool", f"search_knowledge_base(query={query!r})")
        result = await webhook_client.call_tool(
            call_session, self.new_tool_call_id(), "search_knowledge_base", {"query": query}
        )
        article = find_first_article(result)
        if article:
            title = article.get("title", "our help article")
            content = str(article.get("content", "")).strip()
            short_content = content[:160] + ("..." if len(content) > 160 else "")
            return f"According to our article '{title}': {short_content}"
        return "I could not find an article about that, but I have noted your question."

    async def end_call(
        self,
        call_session: CallSession,
        webhook_client: VapiWebhookClient,
        ended_reason: str,
        summary: str,
        duration_seconds: float | None = None,
        has_recording: bool = True,
    ) -> None:
        """Hang up first, then send the final report (real Vapi also sends them as two webhooks)."""
        if duration_seconds is None:
            duration_seconds = call_session.duration_seconds()
        await webhook_client.send_status(call_session, "ended", {"endedReason": ended_reason})
        await self.pause()  # the report always comes a moment after the hang-up
        await self.send_end_of_call_report(
            call_session, webhook_client, ended_reason, summary, duration_seconds, has_recording
        )

    async def send_end_of_call_report(
        self,
        call_session: CallSession,
        webhook_client: VapiWebhookClient,
        ended_reason: str,
        summary: str,
        duration_seconds: float,
        has_recording: bool,
    ) -> None:
        """The final webhook: everything the api needs to finish the call (no recording if nobody answered)."""
        ended_at = call_session.started_at.timestamp() + duration_seconds
        await webhook_client.send(
            call_session,
            "end-of-call-report",
            {
                "endedReason": ended_reason,
                "startedAt": call_session.started_at.isoformat(),
                "endedAt": datetime.fromtimestamp(ended_at, tz=timezone.utc).isoformat(),
                "durationSeconds": duration_seconds,
                "summary": summary,
                "transcript": call_session.transcript,
                "recordingUrl": recording_url_for(call_session.provider_call_id) if has_recording else None,
                "messages": call_session.messages,
            },
        )


def find_first_article(tool_result) -> dict | None:
    """
    The knowledge tool's exact result shape belongs to the api service,
    so we look in the usual places instead of depending on one shape.
    """
    if isinstance(tool_result, list):
        candidates = tool_result
    elif isinstance(tool_result, dict):
        candidates = []
        for key in ("articles", "results", "items", "matches"):
            if isinstance(tool_result.get(key), list):
                candidates = tool_result[key]
                break
        if not candidates and "title" in tool_result:
            candidates = [tool_result]
    else:
        candidates = []

    for candidate in candidates:
        if isinstance(candidate, dict):
            return candidate
    return None
