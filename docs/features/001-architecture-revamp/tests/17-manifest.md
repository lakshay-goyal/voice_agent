# Tests 17 — Live-path proof and docs

Base b94820e · 57 TP rows. Unit red proof: 76 failed / 15 existing regression cases passed, no skips. Live module baseline: missing revamp_stack_is_running symbol (expected red; no network run).

TP02 intentionally preserves existing reasons and passes on BASE. TP37 JSON parse cases already pass, while registry/KPI assertions are red. Live TP23–32 are not claimed green until the rebuilt main stack is exercised. T14–T16 additive block assertions remain red until R38 rebase.

TP01 · R1, E1 · tests/test_choose_scenario.py::test_tp01_crm_reason_and_priority · green · owned behavior/doc assertions pass after R38
TP02 · R1 · tests/test_choose_scenario.py::test_default_demo_reasons_keep_their_scenarios; tests/test_choose_scenario.py::test_transfer_and_human_go_to_transfer; tests/test_choose_scenario.py::test_transfer_wins_over_ticket_and_no_answer_spelling_is_checked_last; tests/test_choose_scenario.py::test_order_and_delay_go_to_order_status; tests/test_choose_scenario.py::test_explicit_scenario_wins_over_the_reason; tests/test_choose_scenario.py::test_order_id_is_found_in_the_reason; tests/test_choose_scenario.py::test_simulator_reads_the_reason_the_dispatcher_puts_in_the_assistant · green · existing scenario regression preserved on BASE
TP03 · R2 · tests/test_choose_scenario.py::test_tp03_explicit_crm_scenario · green · owned behavior/doc assertions pass after R38
TP04 · R4 · tests/test_crm_lookup_scenario.py::test_tp04_describes_crm_result · green · owned behavior/doc assertions pass after R38
TP05 · R3 · tests/test_crm_lookup_scenario.py::test_tp05_tp06_crm_play_finishes_with_report · green · owned behavior/doc assertions pass after R38
TP06 · R3, E2 · tests/test_crm_lookup_scenario.py::test_tp05_tp06_crm_play_finishes_with_report · green · owned behavior/doc assertions pass after R38
TP07 · R5 · tests/test_seed_data.py::test_tp07_both_seed_configs_enable_catalog_tools · green · owned behavior/doc assertions pass after R38
TP08 · R6 · tests/test_seed_data.py::test_tp08_tp09_existing_config_upgraded_once · green · owned behavior/doc assertions pass after R38
TP09 · R6, E3 · tests/test_seed_data.py::test_tp08_tp09_existing_config_upgraded_once · green · owned behavior/doc assertions pass after R38
TP10 · R7, E4 · tests/test_seed_data.py::test_tp10_rejected_seed_update_propagates · green · owned behavior/doc assertions pass after R38
TP11 · R6 · tests/test_seed_data.py::test_tp11_missing_tools_in_seed_order · green · owned behavior/doc assertions pass after R38
TP12 · R8 · tests/test_docker_compose.py::test_tp12_api_can_reach_crm · green · owned behavior/doc assertions pass after R38
TP13 · R9 · tests/test_docker_compose.py::test_tp13_common_env_passes_guard_and_llm_selection · green · owned behavior/doc assertions pass after R38
TP14 · R10 · tests/test_docker_compose.py::test_tp14_scheduler_waits_for_notification_health · green · owned behavior/doc assertions pass after R38
TP15 · R11 · tests/test_demo_call.py::test_tp15_vapi_body_contains_trusted_line_and_timestamp · green · owned behavior/doc assertions pass after R38
TP16 · R12 · tests/test_demo_call.py::test_tp16_tp17_event_helpers_keep_order_and_duplicates · green · owned behavior/doc assertions pass after R38
TP17 · R12 · tests/test_demo_call.py::test_tp16_tp17_event_helpers_keep_order_and_duplicates · green · owned behavior/doc assertions pass after R38
TP18 · R13 · tests/test_demo_call.py::test_tp18_voice_usage_is_call_scoped · green · owned behavior/doc assertions pass after R38
TP19 · R14 · tests/test_demo_call.py::test_tp19_mailpit_search_count · green · owned behavior/doc assertions pass after R38
TP20 · R15 · tests/test_demo_call.py::test_tp20_tool_result_normalized · green · owned behavior/doc assertions pass after R38
TP21 · R24, E5, E21 · tests/test_demo_call.py::test_tp21_scheduler_accepts_only_success; tests/test_readme.py::test_tp21_readme_covers_real_vapi_workflow_and_provider_switch · green · owned behavior/doc assertions pass after R38
TP22 · R25, E8 · tests/test_demo_call.py::test_tp22_rejected_first_webhook_stops_flow · green · owned behavior/doc assertions pass after R38
TP23 · R16, R26 · tests/integration/test_revamp_live_paths.py::test_tp23_inbound_uses_default_config · green · live tenant/API/Mailpit proof passed
TP24 · R17, R5, R8 · tests/integration/test_revamp_live_paths.py::test_tp24_crm_tool_found_contact · green · live tenant/API/Mailpit proof passed
TP25 · R17, E11 · tests/integration/test_revamp_live_paths.py::test_tp25_wrong_tenant_reads_return_404 · green · live tenant/API/Mailpit proof passed
TP26 · R18 · tests/integration/test_revamp_live_paths.py::test_tp26_post_call_follow_up_events_and_crm_marker · green · live tenant/API/Mailpit proof passed
TP27 · R19 · tests/integration/test_revamp_live_paths.py::test_tp27_email_sent_once_after_settle · green · live tenant/API/Mailpit proof passed
TP28 · R20, R23 · tests/integration/test_revamp_live_paths.py::test_tp28_ended_facts_billed_once · green · live tenant/API/Mailpit proof passed
TP29 · R21, E14 · tests/integration/test_revamp_live_paths.py::test_tp29_late_report_enriches_without_rebilling · green · live tenant/API/Mailpit proof passed
TP30 · R28, E10 · tests/integration/test_revamp_live_paths.py::test_tp30_duplicate_late_webhook_stays_idempotent · green · live tenant/API/Mailpit proof passed
TP31 · R22 · tests/integration/test_revamp_live_paths.py::test_tp31_stuck_forwarding_is_finalized_failed · green · live tenant/API/Mailpit proof passed
TP32 · R23, E7 · tests/integration/test_revamp_live_paths.py::test_tp32_age_status_guard_preserves_terminal_row · green · live tenant/API/Mailpit proof passed
TP33 · R27, E12 · tests/test_demo_call.py::test_tp33_probe_requires_revamp_schema · green · owned behavior/doc assertions pass after R38
TP34 · R35 · tests/test_architecture_insights_data.py::test_tp34_workflow_steps_are_complete · green · owned behavior/doc assertions pass after R38
TP35 · R35, R29, R38, E16 · tests/test_architecture_insights_data.py::test_tp35_workflow_references_exist_after_rebase · green · owned behavior/doc assertions pass after R38
TP36 · R35 · tests/test_architecture_insights_data.py::test_tp36_gaps_findings_audit_and_events_describe_revamp · green · owned behavior/doc assertions pass after R38
TP37 · R35, E15 · tests/test_architecture_insights_data.py::test_tp37_every_data_array_is_json_compatible; tests/test_architecture_insights_data.py::test_tp37_counts_come_from_registry_and_test_history · green · owned behavior/doc assertions pass after R38
TP38 · R29, R38 · tests/test_architecture_review_doc.py::test_tp38_workflow_rows_match_real_paths_and_symbols · green · owned behavior/doc assertions pass after R38
TP39 · R30 · tests/test_architecture_review_doc.py::test_tp39_gaps_closed_with_task_evidence · green · owned behavior/doc assertions pass after R38
TP40 · R31 · tests/test_architecture_review_doc.py::test_tp40_findings_counts_match_status_table · green · owned behavior/doc assertions pass after R38
TP41 · R32 · tests/test_architecture_review_doc.py::test_tp41_structure_items_fixed · green · owned behavior/doc assertions pass after R38
TP42 · R33 · tests/test_architecture_review_doc.py::test_tp42_limits_are_explicit_without_superseded_claims · green · owned behavior/doc assertions pass after R38
TP43 · R34 · tests/test_readme.py::test_tp43_readme_explains_residual_limits · green · owned behavior/doc assertions pass after R38
TP44 · R36 · tests/test_contracts_doc.py::test_tp44_superseded_contract_rows_are_aligned; tests/test_contracts_doc.py::test_tp44_additive_contract_blocks_remain · green · owned behavior/doc assertions pass after R38
TP45 · R37 · tests/test_shared_readme.py::test_tp45_shared_providers_and_guard_listed · green · owned behavior/doc assertions pass after R38
TP46 · R25, E19 · tests/test_demo_call.py::test_tp46_transfer_error_stops_before_forwarding_or_scheduler · green · owned behavior/doc assertions pass after R38
TP47 · R39, E20 · tests/test_demo_call.py::test_tp47_driven_status_timeout_stops_before_scheduler · green · owned behavior/doc assertions pass after R38
TP48 · R24 · tests/test_demo_call.py::test_tp48_reconcile_has_bounded_runs · green · owned behavior/doc assertions pass after R38
TP49 · R23, E22 · tests/test_demo_call.py::test_tp49_unreachable_age_database_returns_failure · green · owned behavior/doc assertions pass after R38
TP50 · R16, R17, E18 · tests/test_demo_call.py::test_tp50_config_mismatch_and_failed_or_deferred_crm · green · owned behavior/doc assertions pass after R38
TP51 · R18 · tests/test_demo_call.py::test_tp51_post_call_requires_all_events_and_crm_timestamp · green · owned behavior/doc assertions pass after R38
TP52 · R19, E9 · tests/test_demo_call.py::test_tp52_notification_requires_one_delivered_mail · green · owned behavior/doc assertions pass after R38
TP53 · R19, R21 · tests/test_demo_call.py::test_tp53_notification_and_call_selection_are_scoped · green · owned behavior/doc assertions pass after R38
TP54 · R1 · tests/test_choose_scenario.py::test_tp54_crm_preserves_higher_priority_and_legacy_spelling · green · owned behavior/doc assertions pass after R38
TP55 · R6, R7 · tests/test_seed_data.py::test_tp55_inactive_config_upgraded_before_activation · green · owned behavior/doc assertions pass after R38
TP56 · R21, R39 · tests/test_demo_call.py::test_tp56_late_report_not_sent_before_settled · green · owned behavior/doc assertions pass after R38
TP57 · R17, R26 · tests/test_demo_call.py::test_tp57_new_checks_affect_exit_and_keep_existing_order · green · owned behavior/doc assertions pass after R38

Execute: 57/57 green; 0 red/disputed/stalled. Owned91/no skips; standalone unit1365/no skips; full verifier1386/no skips,82.30% coverage.

Review confirmation: 57/57 green; F1–F5 closed. Owned+review regressions102/no skips; final standalone unit1376/no skips; full confirmation1397/no skips,82.30% coverage. Revamp history/KPI remeasured to1376. Existing11 test-file hashes unchanged.
