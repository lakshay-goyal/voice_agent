# T07 test manifest

Initial run: 82 failed; missing shared.llm package / Settings fields, no test syntax or path errors.

TP01 · R1 · tests/test_llm_client.py::test_tp01_package_contract_is_abstract · green · Missing LLM package or settings
TP02 · R2 · tests/test_llm_client.py::test_tp02_settings_defaults_and_environment · green · Missing LLM package or settings
TP03 · R3, E14 · tests/test_llm_client.py::test_tp03_factory_selects_offline_default_and_normalizes_vendor · green · Missing LLM package or settings
TP04 · R4 · tests/test_llm_client.py::test_tp04_factory_rejects_invalid_selection_safely · green · Missing LLM package or settings
TP05 · R5, E2 · tests/test_llm_client.py::test_tp05_invalid_request_never_reaches_network · green · Missing LLM package or settings
TP06 · R6 · tests/test_llm_client.py::test_tp06_default_reply_covers_all_types_deterministically · green · Missing LLM package or settings
TP07 · R7 · tests/test_llm_client.py::test_tp07_scripted_replies_are_ordered_then_default · green · Missing LLM package or settings
TP08 · R7, E6 · tests/test_llm_client.py::test_tp08_invalid_script_is_consumed_and_fail_with_is_raised · green · Missing LLM package or settings
TP09 · R10, E6 · tests/test_llm_client.py::test_tp09_schema_errors_report_paths_without_values · green · Missing LLM package or settings
TP10 · R8, E1 · tests/test_llm_client.py::test_tp10_wire_format_and_blank_system · green · Missing LLM package or settings
TP11 · R9, E3 · tests/test_llm_client.py::test_tp11_thinking_blocks_are_skipped · green · Missing LLM package or settings
TP12 · R10, E4, E5, E6 · tests/test_llm_client.py::test_tp12_unusable_success_is_not_retried · green · Missing LLM package or settings
TP13 · R11, E7 · tests/test_llm_client.py::test_tp13_overload_retries_but_refusal_stops · green · Missing LLM package or settings
TP14 · R11 · tests/test_llm_client.py::test_tp14_transient_failures_recover · green · Missing LLM package or settings
TP15 · R11, R14, E12, E17 · tests/test_llm_client.py::test_tp15_timeouts_have_bounded_attempts, tests/test_llm_client.py::test_tp15_total_attempt_deadline_cancels_slow_transport · green · Missing LLM package or settings
TP16 · R11, E8 · tests/test_llm_client.py::test_tp16_retry_delay_math · green · Missing LLM package or settings
TP17 · R12, E10 · tests/test_llm_client.py::test_tp17_authentication_failure_overrides_retry_header · green · Missing LLM package or settings
TP18 · R13, E9, E11, E15 · tests/test_llm_client.py::test_tp18_permanent_failures_are_not_retried · green · Missing LLM package or settings
TP19 · R14 · tests/test_llm_client.py::test_tp19_httpx_timeouts_cover_each_phase · green · Missing LLM package or settings
TP20 · R15 · tests/test_llm_client.py::test_tp20_logs_and_exceptions_never_include_content · green · Missing LLM package or settings
TP21 · R16 · tests/test_llm_client.py::test_tp21_metrics_count_each_attempt_and_success_latency · green · Missing LLM package or settings
TP22 · R17 · tests/test_llm_client.py::test_tp22_constructor_rejects_unusable_configuration · green · Missing LLM package or settings
TP23 · R8, E13 · tests/test_llm_client.py::test_tp23_concurrent_calls_keep_their_own_schema · green · Missing LLM package or settings
TP24 · R9 · tests/test_llm_client.py::test_tp24_stop_sequence_returns_first_text_block · green · Missing LLM package or settings
TP25 · R10 · tests/test_llm_client.py::test_tp25_malformed_success_shapes_raise_typed_error · green · Missing LLM package or settings
TP26 · R10, R15 · tests/test_llm_client.py::test_tp26_schema_errors_do_not_expose_unexpected_names_or_nested_values · green · Missing LLM package or settings
TP27 · R7 · tests/test_llm_client.py::test_tp27_fake_deep_copy_and_failure_precedence · green · Missing LLM package or settings
TP28 · R5 · tests/test_llm_client.py::test_tp28_unsupported_deep_schema_keywords_fail_before_io · green · Missing LLM package or settings
