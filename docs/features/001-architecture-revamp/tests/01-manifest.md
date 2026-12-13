# T01 test manifest

BASE 56d758c; red baseline: 20 failed, four existing passing guards. Current: 24/24 green, no skips (28.30 s).

TP01 · R9 · tests/test_webhook_live_lookup.py::test_tp01_no_cache_reads_database_default · green · missing load_config_for_call selection helper
TP02 · R2 · tests/test_webhook_live_lookup.py::test_tp02_cached_no_default_returns_fallback · green · missing load_config_for_call selection helper
TP03 · R3,R4 · tests/test_webhook_live_lookup.py::test_tp03_stored_config_wins_over_cached_default · green · missing load_config_for_call selection helper
TP04 · R11,R12 · tests/test_webhook_live_lookup.py::test_tp04_inaccessible_config_warns_without_customer_data · green · missing load_config_for_call selection helper
TP05 · R3 · tests/test_webhook_live_lookup.py::test_tp05_stored_null_uses_default_chain · green · missing load_config_for_call selection helper
TP06 · R7 · tests/test_webhook_live_lookup.py::test_tp06_default_read_error_propagates · green · missing load_config_for_call selection helper
TP07 · R7 · tests/test_webhook_live_lookup.py::test_tp07_stored_config_read_error_propagates · green · missing load_config_for_call selection helper
TP08 · R1,R2,R3 · tests/test_webhook_assistant_request.py::test_tp08_cached_config_is_stored_and_matches_tool_authorization · green · stored config or ordering incorrect
TP09 · R2 · tests/test_webhook_assistant_request.py::test_tp09_negative_cache_stores_null_and_answers_fallback · green · stored config or ordering incorrect
TP10 · R4 · tests/test_webhook_assistant_request.py::test_tp10_duplicate_keeps_stored_config_after_default_changes · green · stored config or ordering incorrect
TP11 · R5 · tests/test_webhook_assistant_request.py::test_tp11_insert_loser_answers_winners_config · green · stored config or ordering incorrect
TP12 · R5 · tests/test_webhook_assistant_request.py::test_tp12_insert_loser_with_null_winner_reloads_default_chain · green · stored config or ordering incorrect
TP13 · R6 · tests/test_webhook_assistant_request.py::test_tp13_unknown_line_reads_no_config_and_writes_nothing · green · existing behavior preserved (decision recorded)
TP14 · R7 · tests/test_webhook_assistant_request.py::test_tp14_default_failure_leaves_no_inbox_call_or_event · green · stored config or ordering incorrect
TP15 · R7 · tests/test_webhook_assistant_request.py::test_tp15_existing_config_failure_leaves_inbox_and_events_unchanged · green · stored config or ordering incorrect
TP16 · R8 · tests/test_webhook_assistant_request.py::test_tp16_post_commit_read_failure_retry_uses_stored_config_once · green · stored config or ordering incorrect
TP17 · R9 · tests/test_webhook_assistant_request.py::test_tp17_without_cache_stores_and_answers_database_default · green · existing behavior preserved (decision recorded)
TP18 · R10 · tests/test_webhook_assistant_request.py::test_tp18_status_update_keeps_database_default_selection · green · existing behavior preserved (decision recorded)
TP19 · R11,R12 · tests/test_webhook_assistant_request.py::test_tp19_foreign_stored_config_warns_and_uses_tenant_default · green · stored config or ordering incorrect
TP20 · R12 · tests/test_webhook_assistant_request.py::test_tp20_both_tenant_lines_store_their_own_cached_configs · green · stored config or ordering incorrect
TP21 · R1,R2 · tests/test_webhook_assistant_request.py::test_tp21_new_inbound_emits_exactly_one_received_event · green · existing behavior preserved (decision recorded)
TP22 · R3,R9 · tests/test_webhook_assistant_request.py::test_tp22_uncached_existing_call_answers_stored_nondefault · green · stored config or ordering incorrect
TP23 · R5 · tests/test_webhook_assistant_request.py::test_tp23_fallback_preload_loses_to_stored_config · green · stored config or ordering incorrect
TP24 · R9,R11,R12 · tests/test_webhook_assistant_request.py::test_tp24_uncached_foreign_stored_config_uses_scoped_default · green · stored config or ordering incorrect
