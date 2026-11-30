# Test manifest — 16 stuck-job reset cap

TP01 · R2,R10 · tests/test_dispatch_reconciliation.py::test_t16_tp01_cap_decision_counts_allowed_resets · green · owned recovery tests passed
TP02 · R4,R10 · tests/test_dispatch_reconciliation.py::test_t16_tp02_give_up_message_and_configured_cap · green · owned recovery tests passed
TP03 · R1 · tests/test_call_job_repository.py::test_t16_tp03_migration_default_not_null_and_nonnegative · green · owned recovery tests passed
TP04 · R2 · tests/test_call_job_repository.py::test_t16_tp04_selects_only_old_claims_oldest_first_with_limit · green · owned recovery tests passed
TP05 · R3,R5,R8 · tests/test_call_job_repository.py::test_t16_tp05_reset_and_call_failure_recheck_tenant_and_status · green · owned recovery tests passed
TP06 · R12 · tests/test_call_job_repository.py::test_t16_tp06_lock_and_write_sql_preserve_overlap_and_tenant_guards · green · owned recovery tests passed
TP07 · R3,R5,R8 · tests/test_dispatch_repository.py::test_t16_tp07_recovery_facade_returns_dicts_and_preserves_argument_order · green · owned recovery tests passed
TP08 · R3,R7 · tests/test_dispatch_reconciliation.py::test_t16_tp08_first_recovery_resets_job_and_commits_retry_event · green · owned recovery tests passed
TP09 · R4,R5,R6,R7 · tests/test_dispatch_reconciliation.py::test_t16_tp09_cap_fails_undialed_call_and_counts_only_committed_failure · green · owned recovery tests passed
TP10 · R5 · tests/test_dispatch_reconciliation.py::test_t16_tp10_give_up_without_call_emits_only_job_failure · green · owned recovery tests passed
TP11 · R5 · tests/test_dispatch_reconciliation.py::test_t16_tp11_live_and_failed_calls_are_preserved · green · owned recovery tests passed
TP12 · R8 · tests/test_dispatch_reconciliation.py::test_t16_tp12_settled_job_does_not_emit_or_count_reset · green · owned recovery tests passed
TP13 · R7 · tests/test_dispatch_reconciliation.py::test_t16_tp13_mixed_batch_is_committed_together · green · owned recovery tests passed
TP14 · R11 · tests/test_dispatch_reconciliation.py::test_t16_tp14_outbox_error_rolls_back_entire_batch · green · owned recovery tests passed
TP15 · R2,R3,R4,R5 · tests/test_dispatch_reconciliation.py::test_t16_tp15_real_batch_preserves_tenant_event_identity · green · owned recovery tests passed
TP16 · R9 · tests/test_dispatch_reconciliation.py::test_t16_tp16_task_queue_stops_give_up_but_delivers_reset · green · owned recovery tests passed
TP17 · R11 · tests/test_dispatch_reconciliation.py::test_t16_tp17_call_failed_save_error_rolls_back_call_jobs_and_metrics · green · owned recovery tests passed
TP18 · R5 · tests/test_dispatch_reconciliation.py::test_t16_tp18_ringing_fails_but_finalized_call_is_preserved · green · owned recovery tests passed
TP19 · R2,R7,R12 · tests/test_dispatch_reconciliation.py::test_t16_tp19_second_run_without_reclaim_has_no_effect · green · owned recovery tests passed
TP20 · R4,R10 · tests/test_dispatch_reconciliation.py::test_t16_tp20_nonpositive_cap_gives_up_on_first_detection · green · owned recovery tests passed
