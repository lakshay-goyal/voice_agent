# Spec 06 test manifest

TP01 · R1 · tests/test_crm_provider.py::test_tp01_public_interface_is_abstract_and_records_are_frozen · green · production providers satisfy the scenario
TP02 · R2 · tests/test_crm_provider.py::test_tp02_factory_selects_provider · green · production providers satisfy the scenario
TP03 · R3 · tests/test_crm_provider.py::test_tp03_unknown_provider_lists_allowed_values · green · production providers satisfy the scenario
TP04 · R12, E13 · tests/test_crm_provider.py::test_tp04_memory_latest_outcome_preserves_first_recorded_order · green · production providers satisfy the scenario
TP05 · R12, E2 · tests/test_crm_provider.py::test_tp05_memory_redelivery_replaces_one_record · green · production providers satisfy the scenario
TP06 · R12, R11, E3 · tests/test_crm_provider.py::test_tp06_memory_unknown_phone_and_wrong_store_are_isolated · green · production providers satisfy the scenario
TP07 · R12, E4 · tests/test_crm_provider.py::test_tp07_memory_outage_raises_for_reads_and_writes · green · production providers satisfy the scenario
TP08 · R13 · tests/test_crm_provider.py::test_tp08_disabled_provider_returns_absence · green · production providers satisfy the scenario
TP09 · R4, E7 · tests/test_crm_provider.py::test_tp09_http_reads_commerce_contact · green · production providers satisfy the scenario
TP10 · R4, R7, E13 · tests/test_crm_provider.py::test_tp10_http_latest_outcome_preserves_first_recorded_order · green · production providers satisfy the scenario
TP11 · R5 · tests/test_crm_provider.py::test_tp11_unknown_contact_avoids_outcomes_read · green · production providers satisfy the scenario
TP12 · R11, E3 · tests/test_crm_provider.py::test_tp12_http_wrong_store_does_not_expose_or_write_contact · green · production providers satisfy the scenario
TP13 · R6, E4 · tests/test_crm_provider.py::test_tp13_customer_read_outage_is_unavailable · green · production providers satisfy the scenario
TP14 · R6, E5 · tests/test_crm_provider.py::test_tp14_outcomes_read_outage_is_unavailable · green · production providers satisfy the scenario
TP15 · R6, E6 · tests/test_crm_provider.py::test_tp15_malformed_customer_or_outcomes_is_unavailable · green · production providers satisfy the scenario
TP16 · R7, E2 · tests/test_crm_provider.py::test_tp16_http_redelivery_is_idempotent_and_request_has_contract_shape · green · production providers satisfy the scenario
TP17 · R8, E8 · tests/test_crm_provider.py::test_tp17_permanent_write_rejections_return_false · green · production providers satisfy the scenario
TP18 · R9, E4, E11, E12 · tests/test_crm_provider.py::test_tp18_transient_or_unexpected_write_reply_is_unavailable · green · production providers satisfy the scenario
TP19 · R10 · tests/test_crm_provider.py::test_tp19_http_requests_have_read_and_write_deadlines · green · production providers satisfy the scenario
TP20 · R14 · tests/test_crm_provider.py::test_tp20_provider_logs_never_include_contact_pii · green · production providers satisfy the scenario
TP21 · R15, E1 · tests/test_crm_provider.py::test_tp21_blank_inputs_short_circuit_before_io_or_outage · green · production providers satisfy the scenario
TP22 · R4, R7, E9 · tests/test_crm_provider.py::test_tp22_http_path_segments_cannot_change_endpoint · green · production providers satisfy the scenario
TP23 · R4, E7 · tests/test_crm_provider.py::test_tp23_optional_contact_fields_map_to_absence · green · production providers satisfy the scenario
TP24 · R14 · tests/test_crm_provider.py::test_tp24_provider_spans_have_tenant_context_without_contact_pii · green · production providers satisfy the scenario
TP25 · R4, R12 · tests/test_crm_provider.py::test_tp25_outcomes_stay_with_their_contact · green · production providers satisfy the scenario
TP26 · R11, R12 · tests/test_crm_provider.py::test_tp26_same_call_id_is_independent_between_stores · green · production providers satisfy the scenario
TP27 · R6 · tests/test_crm_provider.py::test_tp27_outcomes_not_found_is_unavailable · green · production providers satisfy the scenario
TP28 · R6 · tests/test_crm_provider.py::test_tp28_malformed_outcomes_raise_typed_error · green · production providers satisfy the scenario
TP29 · R6 · tests/test_crm_provider.py::test_tp29_unexpected_read_status_does_not_follow_redirect · green · production providers satisfy the scenario
