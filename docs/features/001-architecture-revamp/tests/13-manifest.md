# Test manifest 13 — Retention deletes stored objects

31 parametrized cases; 27 plan rows. Baseline run: all 31 failed, no skips.

TP01 · R5 · tests/test_retention_cleanup.py::test_tp01_tenant_prefix_requires_complete_id · green · baseline red: specified tenant guard does not exist
TP02 · R1, R2 · tests/test_retention_cleanup.py::test_tp02_expired_files_and_rows_are_deleted · green · baseline red: specified cleanup function does not exist
TP03 · R3, E2 · tests/test_retention_cleanup.py::test_tp03_missing_object_finishes_row · green · baseline red: specified cleanup function does not exist
TP04 · R4, E3 · tests/test_retention_cleanup.py::test_tp04_failed_object_keeps_row_and_retries · green · baseline red: specified cleanup function does not exist
TP05 · R4, E4 · tests/test_retention_cleanup.py::test_tp05_hanging_object_times_out · green · baseline red: specified cleanup function does not exist
TP06 · R4, E6 · tests/test_retention_cleanup.py::test_tp06_invalid_storage_key_keeps_row · green · baseline red: specified cleanup function does not exist
TP07 · R5, R6, E5 · tests/test_retention_cleanup.py::test_tp07_foreign_object_is_untouched · green · baseline red: specified cleanup function does not exist
TP08 · R4, R5 · tests/test_retention_cleanup.py::test_tp08_warnings_contain_ids_and_error_types_only · green · baseline red: specified cleanup function does not exist
TP09 · R6 · tests/test_retention_cleanup.py::test_tp09_other_tenant_rows_and_objects_survive · green · baseline red: specified cleanup function does not exist
TP10 · R8, E7 · tests/test_retention_cleanup.py::test_tp10_bounded_oldest_batch_leaves_fresh_rows · green · baseline red: specified cleanup function does not exist
TP11 · R7 · tests/test_retention_cleanup.py::test_tp11_lost_row_race_is_not_counted · green · baseline red: specified cleanup function does not exist
TP12 · R9 · tests/test_retention_cleanup.py::test_tp12_provider_is_lazy_cached_and_injectable · green · baseline red: specified provider accessor does not exist
TP13 · R10, E9 · tests/test_retention_cleanup.py::test_tp13_bad_provider_fails_before_any_deletion · green · baseline red: misconfigured provider did not fail run
TP14 · R1, R6 · tests/test_retention_cleanup.py::test_tp14_repository_selects_only_tenant_expired_rows_in_order · green · baseline red: specified repository function does not exist
TP15 · R1, R8 · tests/test_retention_cleanup.py::test_tp15_repository_limits_oldest_rows · green · baseline red: specified repository function does not exist
TP16 · R2, R6, R7 · tests/test_retention_cleanup.py::test_tp16_row_delete_is_scoped_and_counts_only_winner · green · baseline red: specified repository function does not exist
TP17 · R1, R2, R11 · tests/test_retention_cleanup.py::test_tp17_job_deletes_only_expired_artifacts_for_both_tenants · green · baseline red: job rejects injected storage provider argument
TP18 · R4, R11 · tests/test_retention_cleanup.py::test_tp18_job_counts_failure_and_continues_other_tenant · green · baseline red: job rejects injected storage provider argument
TP19 · R9, R11, E10 · tests/test_retention_cleanup.py::test_tp19_absent_table_never_creates_provider · green · baseline red: missing object failure run detail key
TP20 · R12, E3, E4 · tests/test_retention_cleanup.py::test_tp20_cutoff_bounds_hangs_and_success_resets_streak · green · baseline red: specified cleanup function does not exist
TP21 · R11, R12 · tests/test_retention_cleanup.py::test_tp21_cutoff_skips_other_tenant_artifacts_but_finishes_bookkeeping · green · baseline red: job rejects injected storage provider argument
TP22 · R5, R12 · tests/test_retention_cleanup.py::test_tp22_key_guards_neither_increment_nor_reset_streak · green · baseline red: specified cleanup function does not exist
TP23 · R2, R3, R7 · tests/test_retention_cleanup.py::test_tp23_row_delete_failure_retries_missing_object · green · baseline red: specified cleanup function does not exist
TP24 · R2 · tests/test_retention_cleanup.py::test_tp24_object_precedes_row_without_transaction · green · baseline red: specified cleanup function does not exist
TP25 · R4 · tests/test_retention_cleanup.py::test_tp25_cancellation_preserves_rows_and_later_objects · green · baseline red: specified cleanup function does not exist
TP26 · R1, R8, R11 · tests/test_retention_cleanup.py::test_tp26_repository_ties_cutoff_zero_retention_and_empty_selection · green · baseline red: specified repository function does not exist
TP27 · R7, R11 · tests/test_retention_cleanup.py::test_tp27_actual_delete_metric_matches_result · green · baseline red: job rejects injected storage provider argument
