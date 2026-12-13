# Spec 04 test manifest

TP01 · R10,R11 · tests/test_base_consumer.py::test_tp01_envelope_masks_nested_pii_keeps_headers_and_does_not_mutate · green · Passed after masking implementation
TP02 · R10 · tests/test_base_consumer.py::test_tp02_secret_keys_win_and_only_hyphenated_uuids_survive · green · Passed after masking implementation
TP03 · R11 · tests/test_base_consumer.py::test_tp03_unknown_top_level_secret_and_name_are_masked · green · Passed after masking implementation
TP04 · R16 · tests/test_base_consumer.py::test_tp04_masked_envelope_parses_with_original_identity · green · Passed after masking implementation
TP05 · R1,R8 · tests/test_base_consumer.py::test_tp05_audit_writer_commits_once_and_duplicate_preserves_metrics · green (baseline) · Existing legacy compatibility already passes
TP06 · R8 · tests/test_base_consumer.py::test_tp06_audit_writer_missing_tenant_retries_then_dead_letters · green (baseline) · Existing legacy compatibility already passes
TP07 · R1 · tests/test_base_consumer.py::test_tp07_default_hooks_delegate_to_the_existing_handler · green · Passed after consumer prepare implementation
TP08 · R3 · tests/test_base_consumer.py::test_tp08_preparation_runs_outside_transaction_and_result_commits · green · Passed after consumer prepare implementation
TP09 · R2 · tests/test_base_consumer.py::test_tp09_committed_duplicate_skips_preparation_and_transaction · green · Passed after consumer prepare implementation
TP10 · R4 · tests/test_base_consumer.py::test_tp10_losing_claim_discards_preparation_without_business_write · green · Passed after consumer prepare implementation
TP11 · R5 · tests/test_base_consumer.py::test_tp11_provider_error_retries_then_preserves_error_in_dead_letter · green · Passed after consumer prepare implementation
TP12 · R6 · tests/test_base_consumer.py::test_tp12_handler_rollback_allows_preparation_again_on_redelivery · green · Passed after consumer prepare implementation
TP13 · R7 · tests/test_base_consumer.py::test_tp13_precheck_database_error_does_not_start_preparation · green · Passed after consumer prepare implementation
TP14 · R9,R14 · tests/test_base_consumer.py::test_tp14_parsed_dead_letter_masks_table_and_stream_with_raw_identity_columns · green · Passed after consumer prepare implementation
TP15 · R9 · tests/test_base_consumer.py::test_tp15_dead_letter_without_tenant_keeps_null_column_and_masks_payload · green · Passed after consumer prepare implementation
TP16 · R12,R14 · tests/test_base_consumer.py::test_tp16_unparseable_delivery_masks_raw_text_but_preserves_uuid · green · Passed after consumer prepare implementation
TP17 · R15 · tests/test_base_consumer.py::test_tp17_failed_dead_letter_insert_still_masks_stream_and_leaves_pending · green · Passed after consumer prepare implementation
TP18 · R8 · tests/test_base_consumer.py::test_tp18_legacy_consumer_requires_no_pool_fetchval · green (baseline) · Existing legacy compatibility already passes
TP19 · R13 · tests/test_outbox_relay_repository.py::test_tp19_relay_masks_envelope_and_unknown_keys_preserving_columns · green · Passed after consumer prepare implementation
TP20 · R13 · tests/test_outbox_relay_repository.py::test_tp20_relay_masks_non_dict_poison_envelopes · green · Passed after consumer prepare implementation
TP21 · R16 · tests/test_masked_dead_letter_replay.py::test_tp21_consumer_replay_republishes_masked_event_with_original_identity · green · Passed after masking implementation
TP22 · R16 · tests/test_masked_dead_letter_replay.py::test_tp22_relay_replay_resets_raw_event_id_column · green · Passed after masking implementation
TP23 · R3 · tests/test_base_consumer.py::test_tp23_prepared_object_reaches_handler_with_exact_identity · green · Passed after consumer prepare implementation
TP24 · R10 · tests/test_base_consumer.py::test_tp24_json_scalars_and_uuid_names_follow_existing_key_rules · green · Passed after masking implementation
TP25 · R5 · tests/test_base_consumer.py::test_tp25_reclaim_exhausts_preparation_retries_before_dead_lettering · green · Passed after consumer prepare implementation
