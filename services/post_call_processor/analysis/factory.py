"""
FACTORY for the call analyzer.

    CALL_ANALYZER_PROVIDER=keyword (default) -> KeywordCallAnalyzer (local rules)

    CALL_ANALYZER_PROVIDER=llm -> LlmCallAnalyzer (LLM_PROVIDER, keyword fallback)
"""

from shared.config import Settings
from shared.llm.factory import create_llm_client

from services.post_call_processor.analysis.base import CallAnalyzer
from services.post_call_processor.analysis.keyword_analyzer import KeywordCallAnalyzer

from services.post_call_processor.analysis.llm_analyzer import LlmCallAnalyzer

SUPPORTED_CALL_ANALYZERS = ("keyword", "llm")


def create_call_analyzer(settings: Settings) -> CallAnalyzer:
    provider_name = settings.call_analyzer_provider.strip().lower()
    if provider_name == "keyword":
        return KeywordCallAnalyzer()
    if provider_name == "llm":
        return LlmCallAnalyzer(create_llm_client(settings), fallback=KeywordCallAnalyzer())
    raise ValueError(
        f"Unknown CALL_ANALYZER_PROVIDER '{settings.call_analyzer_provider}', "
        f"expected one of {SUPPORTED_CALL_ANALYZERS}"
    )
