"""
Call analysis: what did the customer want (intent), was it solved (resolution status),
and a short summary of the conversation.

    base.py              -> `CallAnalyzer` interface + the small data classes it uses
    keyword_analyzer.py  -> `KeywordCallAnalyzer`, simple local rules (no account needed)
    summary.py           -> pure helpers that build a summary from the conversation lines
    factory.py           -> `create_call_analyzer(settings)` picks one from CALL_ANALYZER_PROVIDER

    llm_analyzer.py       -> bounded masked LLM classification with keyword fallback
    metrics.py            -> LLM success, fallback and skipped-conversation counts
"""

from services.post_call_processor.analysis.base import CallAnalysis, CallAnalyzer, CallFacts, ConversationLine
from services.post_call_processor.analysis.factory import create_call_analyzer

from services.post_call_processor.analysis.llm_analyzer import LlmCallAnalyzer

__all__ = [
    "LlmCallAnalyzer",
    "CallAnalysis",
    "CallAnalyzer",
    "CallFacts",
    "ConversationLine",
    "create_call_analyzer",
]
