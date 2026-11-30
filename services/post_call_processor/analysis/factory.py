"""
FACTORY for the call analyzer.

    CALL_ANALYZER_PROVIDER=keyword (default) -> KeywordCallAnalyzer (local rules)

Adding an LLM analyzer = a new CallAnalyzer class + one branch here.
"""

from shared.config import Settings

from services.post_call_processor.analysis.base import CallAnalyzer
from services.post_call_processor.analysis.keyword_analyzer import KeywordCallAnalyzer

SUPPORTED_CALL_ANALYZERS = ("keyword",)


def create_call_analyzer(settings: Settings) -> CallAnalyzer:
    provider_name = settings.call_analyzer_provider.strip().lower()
    if provider_name == "keyword":
        return KeywordCallAnalyzer()
    raise ValueError(
        f"Unknown CALL_ANALYZER_PROVIDER '{settings.call_analyzer_provider}', "
        f"expected one of {SUPPORTED_CALL_ANALYZERS}"
    )
