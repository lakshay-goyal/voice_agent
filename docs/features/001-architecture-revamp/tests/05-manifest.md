# TDD manifest — spec 05

Baseline red run: 30 failed, 4 passed; no skips. TP05/08/26/27 are specified existing-behavior regressions. All other failures are missing production symbols or behavior assertions.

TP16 · R6, R7 · tests/test_call_lifecycle_consumer.py::test_tp16_missing_report_finalizes_from_facts_and_completes_job · green · verified owned suite against PostgreSQL
TP17 · R7, E3 · tests/test_call_lifecycle_consumer.py::test_tp17_never_connected_call_finalizes_failed_with_zero_duration · green · verified owned suite against PostgreSQL
TP18 · R8, E1 · tests/test_call_lifecycle_consumer.py::test_tp18_saved_report_wins_over_timeout_event · green · verified owned suite against PostgreSQL
TP19 · R9 · tests/test_call_lifecycle_consumer.py::test_tp19_timeout_does_not_change_finalized_or_live_calls · green · verified owned suite against PostgreSQL
TP20 · R10, E7 · tests/test_call_lifecycle_consumer.py::test_tp20_wrong_tenant_or_unknown_missing_call_is_acknowledged · green · verified owned suite against PostgreSQL
TP21 · R14, E6 · tests/test_call_lifecycle_consumer.py::test_tp21_duplicate_missing_event_finalizes_once · green · verified owned suite against PostgreSQL
TP22 · R11, E2 · tests/test_call_lifecycle_consumer.py::test_tp22_late_report_enriches_without_changing_billing_or_refinalizing · green · verified owned suite against PostgreSQL
TP23 · R11, R12, E8, E9 · tests/test_call_lifecycle_consumer.py::test_tp23_failed_call_keeps_null_billed_duration_and_existing_summary · green · verified owned suite against PostgreSQL
TP24 · R14 · tests/test_call_lifecycle_consumer.py::test_tp24_duplicate_late_report_enriches_once · green · verified owned suite against PostgreSQL
TP25 · R12, E10 · tests/test_call_lifecycle_consumer.py::test_tp25_duration_drift_observes_difference_and_zero · green · verified owned suite against PostgreSQL
TP26 · R13 · tests/test_call_lifecycle_consumer.py::test_tp26_timely_report_still_finalizes_normally · green (baseline regression) · existing specified behavior already passes
TP27 · R16, E7 · tests/test_call_lifecycle_consumer.py::test_tp27_wrong_tenant_report_still_raises_without_writes · green (baseline regression) · existing specified behavior already passes
TP28 · R7, E5 · tests/test_call_lifecycle_consumer.py::test_tp28_ended_reason_decides_failed_or_transferred · green · verified owned suite against PostgreSQL
TP29 · R7 · tests/test_call_lifecycle_consumer.py::test_tp29_existing_duration_and_locked_facts_win_over_event_snapshot · green · verified owned suite against PostgreSQL
TP30 · R11 · tests/test_call_lifecycle_consumer.py::test_tp30_late_report_fills_empty_text_but_preserves_populated_fields · green · verified owned suite against PostgreSQL
TP31 · R12 · tests/test_call_lifecycle_consumer.py::test_tp31_absent_report_duration_does_not_observe_drift · green · verified owned suite against PostgreSQL
TP07 · R1, E12 · tests/test_call_repository.py::test_tp07_stale_forwarding_fails_but_recent_forwarding_stays · green · verified owned suite against PostgreSQL
TP08 · R1, E11 · tests/test_call_repository.py::test_tp08_pending_ended_event_protects_forwarding · green (baseline regression) · existing specified behavior already passes
TP09 · R2 · tests/test_call_repository.py::test_tp09_hung_up_call_is_never_failed_by_dispatcher · green · verified owned suite against PostgreSQL
TP10 · R3 · tests/test_call_repository.py::test_tp10_missing_marker_keeps_status_and_original_update_time · green · verified owned suite against PostgreSQL
TP11 · R3 · tests/test_call_repository.py::test_tp11_recent_reported_and_nonended_calls_are_untouched · green · verified owned suite against PostgreSQL
TP12 · R5, E13 · tests/test_call_repository.py::test_tp12_marking_is_once_per_call_and_tenant_is_preserved · green · verified owned suite against PostgreSQL
TP32 · R3 · tests/test_call_repository.py::test_tp32_report_marking_respects_the_batch_limit · green · verified owned suite against PostgreSQL
TP33 · R3, R5 · tests/test_call_repository.py::test_tp33_concurrent_marking_skips_locked_call_and_emits_it_once · green · verified owned suite against PostgreSQL
TP13 · R4 · tests/test_dispatch_reconciliation.py::test_tp13_failed_and_missing_events_share_one_transaction · green · verified owned suite against PostgreSQL
TP14 · R4 · tests/test_dispatch_reconciliation.py::test_tp14_missing_event_allows_absent_start_and_job · green · verified owned suite against PostgreSQL
TP15 · R4 · tests/test_dispatch_reconciliation.py::test_tp15_configured_report_grace_controls_selection · green · verified owned suite against PostgreSQL
TP34 · R4 · tests/test_dispatch_reconciliation.py::test_tp34_missing_report_repair_is_counted · green · verified owned suite against PostgreSQL
TP01 · R7, E3, E4 · tests/test_report_timeout.py::test_tp01_duration_from_ended_facts · green · verified owned suite against PostgreSQL
TP02 · R8, R9 · tests/test_report_timeout.py::test_tp02_only_ended_without_report_can_finalize · green · verified owned suite against PostgreSQL
TP03 · R11 · tests/test_report_timeout.py::test_tp03_only_terminal_calls_have_late_reports · green · verified owned suite against PostgreSQL
TP04 · R11, E9 · tests/test_report_timeout.py::test_tp04_enrichment_payload_describes_report_material · green · verified owned suite against PostgreSQL
TP05 · R15 · tests/test_report_timeout.py::test_tp05_existing_status_guards_stay_unchanged · green (baseline regression) · existing specified behavior already passes
TP06 · R12, E10 · tests/test_report_timeout.py::test_tp06_duration_drift_keeps_billed_zero_for_null · green · verified owned suite against PostgreSQL
