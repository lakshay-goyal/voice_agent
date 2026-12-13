"""Count LLM analysis outcomes without attaching conversation data to labels."""

from prometheus_client import Counter

POST_CALL_LLM_ANALYSIS = Counter(
    "post_call_llm_analysis_total",
    "LLM call analyses by result (ok / fallback_unavailable / fallback_invalid_reply / skipped_no_conversation)",
    ["result"],
)
