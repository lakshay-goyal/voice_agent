# T14 test manifest

TP01 · R5 · tests/test_post_call_llm_analyzer.py::test_tp01_schema_constrains_existing_business_labels · green · owned run passes
TP02 · R3, E6, E11 · tests/test_post_call_llm_analyzer.py::test_tp02_prompt_masks_pii_and_neutralizes_delimiters · green · owned run passes
TP03 · R3, R4, E5, E14 · tests/test_post_call_llm_analyzer.py::test_tp03_long_transcript_keeps_whole_head_and_tail_and_masks_before_cut · green · owned run passes
TP04 · R2 · tests/test_post_call_llm_analyzer.py::test_tp04_completion_receives_the_documented_request · green · owned run passes
TP05 · R6 · tests/test_post_call_llm_analyzer.py::test_tp05_valid_reply_returns_conclusions_and_counts_success · green · owned run passes
TP06 · R6 · tests/test_post_call_llm_analyzer.py::test_tp06_provider_summary_wins_without_a_length_cap · green · owned run passes
TP07 · R6, R12, E8 · tests/test_post_call_llm_analyzer.py::test_tp07_recorded_facts_override_model_resolution · green · owned run passes
TP08 · R6, E9, E10 · tests/test_post_call_llm_analyzer.py::test_tp08_resolved_call_has_no_callback_and_model_summary_is_capped · green · owned run passes
TP09 · R7, E1 · tests/test_post_call_llm_analyzer.py::test_tp09_unavailable_provider_returns_keyword_analysis · green · owned run passes
TP10 · R8, E2 · tests/test_post_call_llm_analyzer.py::test_tp10_provider_response_errors_return_keyword_analysis · green · owned run passes
TP11 · R8, E3, E4 · tests/test_post_call_llm_analyzer.py::test_tp11_unchecked_malformed_replies_return_keyword_analysis · green · owned run passes
TP12 · R9, E7 · tests/test_post_call_llm_analyzer.py::test_tp12_no_spoken_conversation_skips_provider_and_warning · green · owned run passes
TP13 · R10 · tests/test_post_call_llm_analyzer.py::test_tp13_logs_only_fallback_category_and_error_class · green · owned run passes
TP14 · R11 · tests/test_post_call_llm_analyzer.py::test_tp14_programming_errors_propagate · green · owned run passes
TP15 · R1, E12 · tests/test_post_call_analysis.py::test_tp15_factory_selects_llm_with_keyword_fallback · green · owned run passes
TP16 · R12 · tests/test_post_call_analysis.py::test_tp16_fact_resolution_is_shared_without_changing_keyword_rules · green · owned run passes
TP17 · R7, E13 · tests/test_post_call_llm_analyzer.py::test_tp17_slow_provider_falls_back_before_reclaim · green · owned run passes
TP18 · R2, R9 · tests/test_post_call_llm_analyzer.py::test_tp18_assistant_only_conversation_is_analyzed · green · owned run passes
TP19 · R4 · tests/test_post_call_llm_analyzer.py::test_tp19_exact_transcript_budget_does_not_truncate · green · owned run passes
TP20 · R3 · tests/test_post_call_llm_analyzer.py::test_tp20_all_delimiters_are_neutralized_in_both_blocks · green · owned run passes
TP21 · R6, R8 · tests/test_post_call_llm_analyzer.py::test_tp21_summary_boundaries_and_invalid_reply_with_provider_summary · green · owned run passes
TP22 · R6, R12 · tests/test_post_call_llm_analyzer.py::test_tp22_competing_facts_keep_resolution_precedence · green · owned run passes
TP23 · R11 · tests/test_post_call_llm_analyzer.py::test_tp23_external_cancellation_propagates_without_provider_failure · green · owned run passes
