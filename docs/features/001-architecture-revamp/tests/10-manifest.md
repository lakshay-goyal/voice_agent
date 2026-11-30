# Spec 10 test manifest

Red phase: 37 new tests failed for missing behavior/symbols; 12 existing tests passed. No skips.
TP11 · R6 · tests/test_call_repository.py::test_t10_tp11_silent_candidate_read_is_nonmutating · green · verified after original red phase
TP12 · R10, R12, R18, E10 · tests/test_call_repository.py::test_t10_tp12_fail_is_tenant_and_call_scoped · green · verified after original red phase
TP13 · R11, R12, R18 · tests/test_call_repository.py::test_t10_tp13_report_candidates_and_scoped_mark · green · verified after original red phase
TP14 · R8, R9, R18 · tests/test_call_repository.py::test_t10_tp14_ended_marker_once_for_live_tenant_call · green · verified after original red phase
TP15 · R7, R18 · tests/test_call_repository.py::test_t10_tp15_touch_checks_tenant_and_read_status · green · verified after original red phase
TP35 · R13 · tests/test_call_repository.py::test_t10_tp35_candidates_oldest_first · green · verified after original red phase
TP31 · R8, R9 · tests/test_call_repository.py::test_t10_tp31_ended_marker_skips_locked_call · green · verified after original red phase
TP16 · R6, R7, R14, E1 · tests/test_dispatch_reconciliation.py::test_t10_tp16_active_call_gets_new_window · green · verified after original red phase
TP17 · R10, R14, R16, E5, E6 · tests/test_dispatch_reconciliation.py::test_t10_tp17_unknown_and_unavailable_fail · green · verified after original red phase
TP18 · R10, R11, E7 · tests/test_dispatch_reconciliation.py::test_t10_tp18_no_provider_id_uses_timeout_without_poll · green · verified after original red phase
TP19 · R13, R14, E8 · tests/test_dispatch_reconciliation.py::test_t10_tp19_poll_count_defers_remainder · green · verified after original red phase
TP20 · R13, E8 · tests/test_dispatch_reconciliation.py::test_t10_tp20_exhausted_budget_defers_every_poll · green · verified after original red phase
TP21 · R13 · tests/test_dispatch_reconciliation.py::test_t10_tp21_poll_slots_alternate_lists · green · verified after original red phase
TP22 · R7, E11 · tests/test_dispatch_reconciliation.py::test_t10_tp22_active_missing_report_gets_new_grace · green · verified after original red phase
TP23 · R12, E9 · tests/test_dispatch_reconciliation.py::test_t10_tp23_recheck_lost_race_saves_nothing · green · verified after original red phase
TP24 · R19, E15 · tests/test_dispatch_reconciliation.py::test_t10_tp24_database_error_keeps_prior_commit · green · verified after original red phase
TP25 · R15, R17, E13 · tests/test_dispatch_reconciliation.py::test_t10_tp25_poll_flag_defaults_and_disabled_path · green · verified after original red phase
TP26 · R6, R8, R14, E2, E14 · tests/test_dispatch_reconciliation.py::test_t10_tp26_provider_ended_is_atomic_utc_event · green · verified after original red phase
TP27 · R9, E3 · tests/test_dispatch_reconciliation.py::test_t10_tp27_api_marker_during_poll_prevents_duplicate · green · verified after original red phase
TP28 · R7, E1 · tests/test_dispatch_reconciliation.py::test_t10_tp28_real_active_call_is_not_failed · green · verified after original red phase
TP29 · R10, R12, E4 · tests/test_dispatch_reconciliation.py::test_t10_tp29_moved_call_spared_unknown_call_failed · green · verified after original red phase
TP30 · R7, R11, R12 · tests/test_dispatch_reconciliation.py::test_t10_tp30_reports_active_ended_and_raced · green · verified after original red phase
TP32 · R8, R19 · tests/test_dispatch_reconciliation.py::test_t10_tp32_outbox_failure_rolls_back_ended_marker · green · verified after original red phase
TP33 · R7, R12 · tests/test_dispatch_reconciliation.py::test_t10_tp33_active_touch_does_not_overwrite_moved_call · green · verified after original red phase
TP34 · R13, R14 · tests/test_dispatch_reconciliation.py::test_t10_tp34_budget_boundary_preserves_no_id_action · green · verified after original red phase
TP36 · R8 · tests/test_dispatch_reconciliation.py::test_t10_tp36_missing_end_time_uses_utc_poll_time · green · verified after original red phase
TP03 · R5, E12 · tests/test_provider_status_poll.py::test_t10_tp03_classification · green · verified after original red phase
TP04 · R1, R14 · tests/test_provider_status_poll.py::test_t10_tp04_poll_counts_results_and_only_catches_unavailable · green · verified after original red phase
TP07 · R3 · tests/test_simulator_voice_provider.py::test_t10_tp07_simulator_lookup · green · verified after original red phase
TP08 · R1, R3, E5 · tests/test_simulator_voice_provider.py::test_t10_tp08_simulator_errors · green · verified after original red phase
TP37 · R1, R3 · tests/test_simulator_voice_provider.py::test_t10_tp37_simulator_total_deadline · green · verified after original red phase
TP09 · R4, E14 · tests/test_vapi_voice_provider.py::test_t10_tp09_vapi_status_and_auth · green · verified after original red phase
TP10 · R1, R4, E5, E6 · tests/test_vapi_voice_provider.py::test_t10_tp10_vapi_errors_and_deadline · green · verified after original red phase
TP01 · R4, E14 · tests/test_voice_provider_base.py::test_t10_tp01_provider_timestamps · green · verified after original red phase
TP02 · R1, E5 · tests/test_voice_provider_base.py::test_t10_tp02_malformed_status_is_unavailable · green · verified after original red phase
TP05 · R2 · tests/test_voice_simulator_routes.py::test_t10_tp05_status_view · green · verified after original red phase
TP06 · R2 · tests/test_voice_simulator_routes.py::test_t10_tp06_unknown_id_and_dial_lookup · green · verified after original red phase
