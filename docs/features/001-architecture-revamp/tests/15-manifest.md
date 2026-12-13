# Test manifest 15 — Late report enrichment

TP01 · R4, R5 · tests/test_post_call_late_report.py::test_tp01_summary_registration_requires_finished_analysis_and_distinct_nonblank_text · green · passed against implemented enrichment
TP02 · R9 · tests/test_post_call_late_report.py::test_tp02_result_names_cover_all_combinations · green · passed against implemented enrichment
TP03 · R1 · tests/test_post_call_late_report.py::test_tp03_enriched_dispatch_has_no_network_preparer · green · passed against implemented enrichment
TP04 · R2, R3, R4, R6, R9, E1 · tests/test_post_call_late_report.py::test_tp04_late_report_updates_only_summary_and_requests_artifacts · green · passed against implemented enrichment
TP05 · R6, E10 · tests/test_post_call_late_report.py::test_tp05_failed_call_never_rebills_or_repeats_followups · green · passed against implemented enrichment
TP06 · R3, R4, E2 · tests/test_post_call_late_report.py::test_tp06_transcript_only_and_blank_summary · green · passed against implemented enrichment
TP07 · R4, E3 · tests/test_post_call_late_report.py::test_tp07_matching_trimmed_summary_is_noop · green · passed against implemented enrichment
TP08 · R3, R5, E4 · tests/test_post_call_late_report.py::test_tp08_before_analysis_summary_is_left_untouched · green · passed against implemented enrichment
TP09 · R3, E5 · tests/test_post_call_late_report.py::test_tp09_existing_artifacts_allow_summary_only · green · passed against implemented enrichment
TP10 · R3, E6 · tests/test_post_call_late_report.py::test_tp10_either_missing_kind_requests_artifacts · green · passed against implemented enrichment
TP11 · R8, E7, E13 · tests/test_post_call_late_report.py::test_tp11_duplicate_and_new_id_replay_retry_only_missing_artifacts · green · passed against implemented enrichment
TP12 · R7, E8 · tests/test_post_call_late_report.py::test_tp12_wrong_tenant_call_or_report_is_rejected · green · passed against implemented enrichment
TP13 · R7, E8 · tests/test_post_call_late_report.py::test_tp13_same_tenant_different_call_report_is_rejected · green · passed against implemented enrichment
TP14 · R7, E9 · tests/test_post_call_late_report.py::test_tp14_invalid_report_id_is_value_error_and_rolls_back · green · passed against implemented enrichment
TP15 · R2 · tests/test_post_call_repository.py::test_t15_tp15_late_report_lock_joins_the_call_and_tenant · green · passed against implemented enrichment
TP16 · R11 · tests/test_post_call_repository.py::test_t15_tp16_summary_replacement_is_distinct_post_processed_and_tenant_scoped · green · passed against implemented enrichment
TP17 · R3, R4, E11 · tests/test_post_call_late_report.py::test_tp17_empty_report_does_nothing · green · passed against implemented enrichment
TP18 · R3, E12 · tests/test_post_call_late_report.py::test_tp18_message_lines_are_a_transcript · green · passed against implemented enrichment
TP19 · R10, E14 · tests/test_post_call_late_report.py::test_tp19_missing_call_id_warns_without_enrichment · green · passed against implemented enrichment
TP20 · R3 · tests/test_post_call_late_report.py::test_tp20_recording_only_requests_no_transcript · green · passed against implemented enrichment
TP21 · R3, R9 · tests/test_post_call_late_report.py::test_tp21_database_material_controls_enrichment_while_flags_are_logged · green · passed against implemented enrichment
TP22 · R2, R6, R8 · tests/test_post_call_late_report.py::test_tp22_failure_rolls_back_artifacts_summary_and_claim_then_retries · green · passed against implemented enrichment
