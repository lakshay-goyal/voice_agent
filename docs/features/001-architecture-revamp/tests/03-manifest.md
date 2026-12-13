# T03 test manifest

Baseline: 28 failed, 5 passed (33 parametrized cases); 18 red rows, 5 regression rows. Postgres reachable; no skips.

TP01 · R1 · tests/test_webhook_normalizer.py::test_tp01_web_call_is_inbound · green · old direction or timestamp key behavior
TP02 · R1 · tests/test_webhook_normalizer.py::test_tp02_phone_call_directions · green (regression) · existing guard passes with intended schema
TP03 · R2 · tests/test_webhook_normalizer.py::test_tp03_unknown_type_warns_without_customer_phone · green · old direction or timestamp key behavior
TP04 · R3 · tests/test_webhook_normalizer.py::test_tp04_retried_status_has_one_key · green · old direction or timestamp key behavior
TP05 · R3 · tests/test_webhook_normalizer.py::test_tp05_status_and_call_identity_are_distinct · green (regression) · existing guard passes with intended schema
TP06 · R4 R5 · tests/test_webhook_normalizer.py::test_tp06_lookup_and_report_keys_ignore_timestamp · green · old direction or timestamp key behavior
TP07 · R5 · tests/test_webhook_normalizer.py::test_tp07_transcript_content_and_key_order · green · old direction or timestamp key behavior
TP08 · R3 R5 R6 · tests/test_webhook_normalizer.py::test_tp08_empty_status_uses_content_key · green · old direction or timestamp key behavior
TP09 · R6 · tests/test_webhook_normalizer.py::test_tp09_key_never_contains_raw_timestamp · green · old direction or timestamp key behavior
TP10 · R6 · tests/test_webhook_normalizer.py::test_tp10_absent_timestamp_has_same_key · green · old direction or timestamp key behavior
TP11 · R7 R11 · tests/test_tool_repository.py::test_tp11_migration_is_repeatable_and_preserves_existing_rows · green · missing migration
TP12 · R7 R8 · tests/test_tool_repository.py::test_tp12_two_tenants_can_store_the_same_provider_tool_id · green · old conflict target rejects scoped schema
TP13 · R9 · tests/test_tool_repository.py::test_tp13_repeated_tool_id_in_one_tenant_is_duplicate · green · old conflict target rejects scoped schema
TP14 · R8 · tests/test_tool_repository.py::test_tp14_tool_result_cannot_cross_tenant_boundary · green · old conflict target rejects scoped schema
TP15 · R10 · tests/test_transfer_service.py::test_tp15_same_tool_id_can_transfer_calls_in_two_tenants · green (regression) · existing guard passes with intended schema
TP16 · R10 · tests/test_transfer_service.py::test_tp16_same_tenant_reuses_transfer_and_emits_once · green (regression) · existing guard passes with intended schema
TP17 · R8 R9 · tests/test_webhook_tool_calls.py::test_tp17_two_tenants_execute_same_tool_id_and_retry_own_answer · green · old conflict target rejects scoped schema
TP18 · R3 · tests/test_webhook_inbox_keys.py::test_tp18_retried_ringing_stores_one_inbox_row · green · old direction or timestamp key behavior
TP19 · R5 R6 · tests/test_webhook_inbox_keys.py::test_tp19_transcripts_without_timestamp_keep_distinct_content · green · old direction or timestamp key behavior
TP20 · R1 · tests/test_webhook_inbox_keys.py::test_tp20_web_call_registers_inbound_and_emits_received_once · green · old direction or timestamp key behavior
TP21 · R3 R5 · tests/test_webhook_normalizer.py::test_tp21_non_string_status_uses_content_hash · green · old direction or timestamp key behavior
TP22 · R2 · tests/test_webhook_normalizer.py::test_tp22_non_string_call_type_is_unknown · green · old direction or timestamp key behavior
TP23 · R7 · tests/test_transfer_service.py::test_tp23_null_tool_ids_allow_distinct_calls_and_guard_one_open_transfer · green (regression) · existing guard passes with intended schema

Execution: all 23 TP rows green; owned + tenant-resolver run: 42 passed, no skips. Frozen test snapshot unchanged.
