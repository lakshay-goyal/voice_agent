# Spec 11 test manifest

TP01 · R1, R7 · tests/test_post_call_follow_ups.py::test_tp01_follow_up_payloads · green · baseline red; implementation passes
TP02 · R9 · tests/test_post_call_follow_ups.py::test_tp02_crm_payload_serializes_customer_id · green · baseline red; implementation passes
TP03 · R4 · tests/test_post_call_archiver.py::test_tp03_transcript_upload_and_only_new_reference_emits · green · baseline red; implementation passes
TP04 · R5, E8 · tests/test_post_call_archiver.py::test_tp04_transcript_storage_failure_is_counted · green · baseline red; implementation passes
TP05 · R5, E7 · tests/test_post_call_archiver.py::test_tp05_recording_failures_and_absent_url · green · baseline red; implementation passes
TP06 · R6, R7 · tests/test_post_call_processor.py::test_tp06_unresolved_call_requests_callback_crm_and_summary · green · baseline red; implementation passes
TP07 · R7 · tests/test_post_call_processor.py::test_tp07_failed_call_alerts_without_callback · green · baseline red; implementation passes
TP08 · R7 · tests/test_post_call_processor.py::test_tp08_callback_booked_by_tool_not_booked_again · green · baseline red; implementation passes
TP09 · R7 · tests/test_post_call_processor.py::test_tp09_only_last_no_answer_redial_alerts · green · baseline red; implementation passes
TP10 · R8, E3 · tests/test_post_call_processor.py::test_tp10_analysis_commit_rechecks_processed_marker · green · baseline red; implementation passes
TP11 · R8, E5 · tests/test_post_call_processor.py::test_tp11_processed_call_never_invokes_analyzer · green · baseline red; implementation passes
TP12 · R9, E15 · tests/test_post_call_processor.py::test_tp12_crm_inapplicable_emits_no_request · green · baseline red; implementation passes
TP13 · R19 · tests/test_post_call_repository.py::test_tp13_pool_read_has_no_row_lock_but_locking_read_does · green · baseline red; implementation passes
TP14 · R19 · tests/test_post_call_repository.py::test_tp14_messages_and_crm_target_are_tenant_scoped · green · baseline red; implementation passes
TP15 · R10, R19 · tests/test_post_call_repository.py::test_tp15_crm_marker_is_once_only_and_tenant_scoped · green · baseline red; implementation passes
TP16 · R1 · tests/test_post_call_consumer.py::test_tp16_finalized_only_emits_and_deduplicates · green · baseline red; implementation passes
TP17 · R1, E1 · tests/test_post_call_consumer.py::test_tp17_empty_call_only_requests_analysis · green · baseline red; implementation passes
TP18 · R2, E2 · tests/test_post_call_consumer.py::test_tp18_processed_call_does_not_request_follow_ups · green · baseline red; implementation passes
TP19 · R3, E16 · tests/test_post_call_consumer.py::test_tp19_finalized_rejects_wrong_tenant · green · baseline red; implementation passes
TP20 · R4, R16 · tests/test_post_call_consumer.py::test_tp20_artifacts_replay_is_duplicate_without_io · green · baseline red; implementation passes
TP21 · R4, E6 · tests/test_post_call_consumer.py::test_tp21_new_artifacts_event_skips_existing_objects · green · baseline red; implementation passes
TP22 · R5, E7 · tests/test_post_call_consumer.py::test_tp22_recording_failure_keeps_transcript · green · baseline red; implementation passes
TP23 · R3, E16 · tests/test_post_call_consumer.py::test_tp23_artifacts_reject_wrong_tenant_before_upload · green · baseline red; implementation passes
TP24 · R6, R7, R16 · tests/test_post_call_consumer.py::test_tp24_analysis_saves_conclusions_and_independent_crm_request · green · baseline red; implementation passes
TP25 · R8, E4 · tests/test_post_call_consumer.py::test_tp25_two_prepared_analysis_deliveries_only_commit_once · green · baseline red; implementation passes
TP26 · R3, E16 · tests/test_post_call_consumer.py::test_tp26_analysis_rejects_wrong_tenant_before_analyzing · green · baseline red; implementation passes
TP27 · R10, R16 · tests/test_post_call_consumer.py::test_tp27_crm_updates_once_and_marks_synced · green · baseline red; implementation passes
TP28 · R12, E10, E11 · tests/test_post_call_consumer.py::test_tp28_crm_outage_preserves_analysis_and_can_retry · green · baseline red; implementation passes
TP29 · R11, E12 · tests/test_post_call_consumer.py::test_tp29_unknown_crm_contact_completes_without_sync_marker · green · baseline red; implementation passes
TP30 · R13, E13, E14 · tests/test_post_call_consumer.py::test_tp30_crm_skips_removed_store_and_existing_sync_marker · green · baseline red; implementation passes
TP31 · R3, E16 · tests/test_post_call_consumer.py::test_tp31_crm_rejects_wrong_tenant_before_provider_write · green · baseline red; implementation passes
TP32 · R15, R18, E20 · tests/test_post_call_consumer.py::test_tp32_transfer_remains_live_heads_up_and_deduplicates · green · baseline red; implementation passes
TP33 · R17, E18 · tests/test_post_call_consumer.py::test_tp33_missing_identifiers_are_acknowledged_without_work · green · baseline red; implementation passes
TP34 · R14 · tests/test_post_call_consumer.py::test_tp34_factory_uses_shared_crm_and_old_package_removed · green · baseline red; implementation passes
TP35 · R20, E22 · tests/test_post_call_consumer.py::test_tp35_analyzer_error_retries_without_conclusions · green · baseline red; implementation passes
TP36 · R10, R16, E19 · tests/test_post_call_consumer.py::test_tp36_crm_success_db_failure_retries_idempotently · green · baseline red; implementation passes
TP37 · R4, R6, E9 · tests/test_post_call_consumer.py::test_tp37_analysis_before_artifacts_completes_independently · green · baseline red; implementation passes
TP38 · R7 · tests/test_post_call_processor.py::test_tp38_commit_uses_current_consent_and_callback_tools · green · baseline red; implementation passes
TP39 · R4, R5 · tests/test_post_call_consumer.py::test_tp39_transcript_storage_failure_still_stores_recording · green · baseline red; implementation passes
TP40 · R13 · tests/test_post_call_consumer.py::test_tp40_removed_customer_or_phones_skip_crm · green · baseline red; implementation passes
TP41 · R1, R4 · tests/test_post_call_consumer.py::test_tp41_messages_only_call_archives_conversation · green · baseline red; implementation passes
TP42 · R4 · tests/test_post_call_consumer.py::test_tp42_artifacts_read_current_database_not_stale_payload · green · baseline red; implementation passes
