# Spec 02 test manifest

All 14 rows failed before implementation; the final column preserves that red-phase evidence.

TP01 · R1 · tests/test_secret_guard.py::test_app_env_defaults_to_local_and_reads_environment_tp01 · green · Settings app_env field is missing
TP02 · R2 · tests/test_secret_guard.py::test_default_placeholders_are_listed_once_in_declaration_order_tp02 · green · Secret guard module is not implemented
TP03 · R2 · tests/test_secret_guard.py::test_placeholder_matching_ignores_case_and_accepts_secure_values_tp03 · green · Secret guard module is not implemented
TP04 · R2 · tests/test_secret_guard.py::test_empty_optional_and_disabled_login_secrets_are_allowed_tp04 · green · Secret guard module is not implemented
TP05 · R3 · tests/test_secret_guard.py::test_local_and_test_environments_allow_placeholders_tp05 · green · Secret guard module is not implemented
TP06 · R4 · tests/test_secret_guard.py::test_production_refusal_names_fields_without_leaking_values_tp06 · green · Secret guard module is not implemented
TP07 · R4 · tests/test_secret_guard.py::test_staging_typos_and_empty_environment_fail_closed_tp07 · green · Secret guard module is not implemented
TP08 · R5 · tests/test_secret_guard.py::test_production_accepts_replaced_secrets_tp08 · green · Secret guard module is not implemented
TP09 · R8 · tests/test_secret_guard.py::test_documented_env_file_keeps_local_startup_working_tp09 · green · Example APP_ENV line is missing
TP10 · R6 · tests/test_worker_runner.py::test_insecure_worker_refuses_before_binding_or_building_tp10 · green · Secret guard module is not implemented
TP11 · R7 · tests/test_api_service_main.py::test_api_startup_refuses_before_connecting_to_database_tp11 · green · Secret guard module is not implemented
TP12 · R2,R4 · tests/test_secret_guard.py::test_optional_fields_and_embedded_repeated_markers_are_guarded_tp12 · green · Secret guard module is not implemented
TP13 · R6 · tests/test_worker_runner.py::test_insecure_worker_refuses_before_tracing_tp13 · green · Secret guard module is not implemented
TP14 · R2,R5 · tests/test_secret_guard.py::test_guard_uses_supplied_settings_after_environment_changes_tp14 · green · Secret guard module is not implemented
