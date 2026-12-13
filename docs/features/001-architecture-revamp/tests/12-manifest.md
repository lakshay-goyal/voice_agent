# Test manifest 12 — In-call CRM read tool

State reflects final execution. The last column records the red-baseline reason.

TP01 · R1 · tests/test_voice_tool_catalog.py::test_tp01_crm_catalog_is_last_and_matches_snapshot · green · Catalog lacks CRM entry
TP02 · R2 · tests/test_voice_tool_catalog.py::test_tp02_crm_registry_matches_catalog_order · green · Missing CRM tool module
TP03 · R3, R6 · tests/test_lookup_crm_contact.py::test_tp03_memory_returns_masked_contact_and_outcome · green · Missing CRM tool module
TP04 · R3, R6 · tests/test_lookup_crm_contact.py::test_tp04_http_provider_returns_json_safe_contact · green · Missing CRM tool module
TP05 · R4, E8 · tests/test_lookup_crm_contact.py::test_tp05_untrusted_arguments_do_not_select_phone_or_store · green · Missing CRM tool module
TP06 · R5, E1 · tests/test_lookup_crm_contact.py::test_tp06_unknown_caller_never_reaches_unavailable_crm · green · Missing CRM tool module
TP07 · R5, E3 · tests/test_lookup_crm_contact.py::test_tp07_no_store_never_reaches_unavailable_crm · green · Missing CRM tool module
TP08 · R5, E4 · tests/test_lookup_crm_contact.py::test_tp08_absent_and_disabled_crm_are_not_found · green · Missing CRM tool module
TP09 · R6, E7 · tests/test_lookup_crm_contact.py::test_tp09_email_requires_full_match_and_contact_values_are_json_safe · green · Missing CRM tool module
TP10 · R7, E5 · tests/test_lookup_crm_contact.py::test_tp10_crm_outage_has_fixed_safe_value_error · green · Missing CRM tool module
TP11 · R7, E6 · tests/test_lookup_crm_contact.py::test_tp11_crm_deadline_precedes_gateway_timeout · green · Missing CRM tool module
TP12 · R8 · tests/test_lookup_crm_contact.py::test_tp12_tool_logs_no_contact_pii_on_success_outage_or_timeout · green · Missing CRM tool module
TP13 · R9 · tests/test_lookup_crm_contact.py::test_tp13_provider_is_lazily_created_and_reused · green · Missing CRM tool module
TP14 · R12 · tests/test_lookup_crm_contact.py::test_tp14_tenant_store_isolates_identical_customer_phones · green · Missing CRM tool module
TP15 · R3 · tests/test_lookup_crm_contact.py::test_tp15_gateway_saves_masked_success_and_outbox · green · Missing CRM tool module
TP16 · R7, E5 · tests/test_lookup_crm_contact.py::test_tp16_tp17_tp18_gateway_saves_safe_failure[outage] · green · Missing CRM tool module
TP17 · R7, E6 · tests/test_lookup_crm_contact.py::test_tp16_tp17_tp18_gateway_saves_safe_failure[slow] · green · Missing CRM tool module
TP18 · R11, E10 · tests/test_lookup_crm_contact.py::test_tp16_tp17_tp18_gateway_saves_safe_failure[denied] · green · Missing CRM tool module
TP19 · R13, E9 · tests/test_lookup_crm_contact.py::test_tp19_gateway_duplicate_returns_first_result · green · Missing CRM tool module
TP20 · R12 · tests/test_lookup_crm_contact.py::test_tp20_gateway_cannot_read_other_tenant_store · green · Missing CRM tool module
TP21 · R10 · tests/test_crm_tool_permission_migration.py::test_tp21_migration_allows_only_demo_tenants · green · Missing migration file
TP22 · R10, E12 · tests/test_crm_tool_permission_migration.py::test_tp22_migration_preserves_explicit_denial_on_replay · green · Missing migration file
TP23 · R5, R12, E2 · tests/test_lookup_crm_contact.py::test_tp23_other_tenant_customer_never_reaches_crm · green · Missing CRM tool module
TP24 · R14, E15 · tests/test_lookup_crm_contact.py::test_tp24_bad_provider_configuration_is_safe · green · Missing CRM tool module
TP25 · R8 · tests/test_lookup_crm_contact.py::test_tp25_traces_contain_only_safe_lookup_facts · green · Missing CRM tool module
TP26 · R8 · tests/test_lookup_crm_contact.py::test_tp26_crm_exception_cause_never_leaks_into_trace · green · Missing CRM tool module
TP27 · R13, E14 · tests/test_lookup_crm_contact.py::test_tp27_retry_while_requested_does_not_execute_again · green · Missing CRM tool module
TP28 · R13 · tests/test_lookup_crm_contact.py::test_tp28_retry_after_failure_keeps_first_error · green · Missing CRM tool module
TP29 · R3, E13 · tests/test_lookup_crm_contact.py::test_tp29_later_read_observes_new_crm_outcome · green · Missing CRM tool module
TP30 · R5 · tests/test_lookup_crm_contact.py::test_tp30_empty_trusted_phone_does_not_reach_crm · green · Missing CRM tool module
