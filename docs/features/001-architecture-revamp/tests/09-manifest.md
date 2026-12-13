# Spec 09 test manifest

TP01 · R12 · tests/test_notification_delivery.py::test_tp01_delivery_budget_is_under_reclaim_idle · green · expected red baseline now passes
TP02 · R14, R15 · tests/test_notification_stuck_sweep.py::test_tp02_alert_payload_bounds_ids_and_contains_no_recipients · green · expected red baseline now passes
TP03 · R19 · tests/test_notification_repository.py::test_tp03_schema_has_sending_clock_index_and_status_check · green · expected red baseline now passes
TP04 · R1 · tests/test_notification_repository.py::test_tp04_new_claim_commits_sending_facts · green · expected red baseline now passes
TP05 · R2, R21 · tests/test_notification_repository.py::test_tp05_only_pending_rows_can_be_claimed_once · green · expected red baseline now passes
TP06 · R2, E9 · tests/test_notification_repository.py::test_tp06_foreign_tenant_cannot_claim_or_read_source · green · expected red baseline now passes
TP07 · R3, R5 · tests/test_notification_repository.py::test_tp07_results_only_change_sending_rows_of_the_owner · green · expected red baseline now passes
TP08 · R13, E10, E15 · tests/test_notification_repository.py::test_tp08_sweep_candidates_and_updates_recheck_age_status_and_tenant · green · expected red baseline now passes
TP09 · R1, R3, R20, E1 · tests/test_notification_consumer.py::test_tp09_slow_provider_runs_after_claim_without_transaction · green · expected red baseline now passes
TP10 · R9, E2 · tests/test_notification_consumer.py::test_tp10_committed_processed_marker_skips_preparation · green · baseline regression retained
TP11 · R21, E3 · tests/test_notification_consumer.py::test_tp11_competing_prepare_cannot_send_claimed_row · green · expected red baseline now passes
TP12 · R10, E4 · tests/test_notification_consumer.py::test_tp12_record_failure_leaves_claim_and_redelivery_never_resends · green · expected red baseline now passes
TP13 · R1, E5 · tests/test_notification_consumer.py::test_tp13_claim_database_error_sends_nothing · green · baseline regression retained
TP14 · R11, E16 · tests/test_notification_consumer.py::test_tp14_losing_processed_race_still_records_known_delivery · green · expected red baseline now passes
TP15 · R4, E6 · tests/test_notification_consumer.py::test_tp15_permanent_failure_is_masked_and_acknowledged · green · baseline regression retained
TP16 · R4 · tests/test_notification_consumer.py::test_tp16_unsupported_channel_records_failure_once · green · baseline regression retained
TP17 · R4 · tests/test_notification_consumer.py::test_tp17_failed_alert_counts_its_severity · green · baseline regression retained
TP18 · R3 · tests/test_notification_consumer.py::test_tp18_temporary_failure_retries_and_records_attempts · green · baseline regression retained
TP19 · R5, E7 · tests/test_notification_consumer.py::test_tp19_late_result_cannot_overwrite_sweep_unknown · green · expected red baseline now passes
TP20 · R6, E8 · tests/test_notification_consumer.py::test_tp20_invalid_tenants_are_acknowledged_without_notification · green · expected red baseline now passes
TP21 · R6, E18 · tests/test_notification_consumer.py::test_tp21_unknown_tenant_claim_fails_before_send · green · baseline regression retained
TP22 · R7, E8 · tests/test_notification_consumer.py::test_tp22_missing_recipient_writes_nothing_and_skips_alert · green · baseline regression retained
TP23 · R8 · tests/test_notification_consumer.py::test_tp23_alert_selects_tenant_email_then_support_fallback · green · baseline regression retained
TP24 · R2, E9 · tests/test_notification_consumer.py::test_tp24_wrong_tenant_or_finished_source_never_resends · green · expected red baseline now passes
TP25 · R20 · tests/test_notification_consumer.py::test_tp25_consumer_hooks_write_nothing · green · expected red baseline now passes
TP26 · R13, E10, E15 · tests/test_notification_stuck_sweep.py::test_tp26_sweep_marks_only_old_sending_and_preserves_event_headers · green · expected red baseline now passes
TP27 · R14, E12 · tests/test_notification_stuck_sweep.py::test_tp27_one_tenant_alert_covers_only_non_alert_sources · green · expected red baseline now passes
TP28 · R13, R14 · tests/test_notification_stuck_sweep.py::test_tp28_sweep_keeps_tenants_and_alerts_separate · green · expected red baseline now passes
TP29 · R15, E11 · tests/test_notification_stuck_sweep.py::test_tp29_stuck_alerts_do_not_create_alert_loops · green · expected red baseline now passes
TP30 · R13, E14 · tests/test_notification_stuck_sweep.py::test_tp30_repeated_sweep_is_idempotent_and_batch_is_bounded · green · expected red baseline now passes
TP31 · R13 · tests/test_notification_stuck_sweep.py::test_tp31_timeout_setting_controls_age_and_defaults_to_ten_minutes · green · expected red baseline now passes
TP32 · R16, E17 · tests/test_notification_stuck_sweep.py::test_tp32_later_tenant_failure_keeps_earlier_tenant_commit · green · expected red baseline now passes
TP33 · R17 · tests/test_notification_routes.py::test_tp33_authenticated_sweep_returns_repaired_count · green · expected red baseline now passes
TP34 · R17, R16, E13 · tests/test_notification_routes.py::test_tp34_unauthorized_calls_do_no_work_and_sweep_errors_surface · green · expected red baseline now passes
TP35 · R17 · tests/test_notification_routes.py::test_tp35_worker_composition_mounts_guarded_sweep_route · green · expected red baseline now passes
TP36 · R18 · tests/test_scheduler_registry.py::test_tp36_notification_sweep_is_last_http_job · green · expected red baseline now passes
TP37 · R3, R4, R10 · tests/test_notification_consumer.py::test_tp37_record_outbox_failure_rolls_back_state_and_metrics · green · expected red baseline now passes
TP38 · R2 · tests/test_notification_consumer.py::test_tp38_terminal_claim_never_resends · green · expected red baseline now passes
TP39 · R13, R14 · tests/test_notification_stuck_sweep.py::test_tp39_finished_scan_candidate_is_not_repaired_or_alerted · green · expected red baseline now passes
TP40 · R13, R14, R16 · tests/test_notification_stuck_sweep.py::test_tp40_aggregate_alert_failure_rolls_back_whole_tenant_batch · green · expected red baseline now passes
TP41 · R8 · tests/test_notification_consumer.py::test_tp41_alert_email_read_uses_pool_outside_transaction · green · expected red baseline now passes
