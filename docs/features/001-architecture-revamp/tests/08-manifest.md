# Spec 08 red test manifest

Pre-change execution: 37 failed, 16 passed; all 26 TP rows collected. Existing behavior is recorded as regression guards.

TP01 · (R7) · tests/test_assistant_builder.py::test_tp01_selected_providers_reach_vapi · green · AssertionError: assert 'openai' == 'anthropic'      - anthropic   + openai
TP02 · (R7, E6) · tests/test_assistant_builder.py::test_tp02_missing_or_empty_providers_use_defaults · green · Existing behavior regression guard passes
TP03 · (R8) · tests/test_assistant_builder.py::test_tp03_fallback_records_provider_defaults · green · KeyError: 'llm_provider'
TP04 · (R7, E7) · tests/test_assistant_builder.py::test_tp04_stored_custom_provider_passes_through · green · AssertionError: assert 'openai' == 'custom-x'      - custom-x   + openai
TP05 · (R11) · tests/test_voice_simulator_scenarios_base.py::test_tp05_returns_first_article_dictionary · green · Existing behavior regression guard passes
TP06 · (R11, E8) · tests/test_voice_simulator_scenarios_base.py::test_tp06_rejects_noncontract_shapes · green · AssertionError: assert {'title': 'A'} is None  +  where {'title': 'A'} = find_first_article([{'title': 'A'}])
TP07 · (R2) · tests/test_agent_config_schemas.py::test_tp07_create_defaults_to_existing_providers · green · AttributeError: 'AgentConfigCreate' object has no attribute 'llm_provider'
TP08 · (R5, R13, E2, E9) · tests/test_agent_config_schemas.py::test_tp08_invalid_provider_names_name_the_field · green · Failed: DID NOT RAISE <class 'pydantic_core._pydantic_core.ValidationError'>
TP09 · (R2) · tests/test_agent_config_service.py::test_tp09_create_snapshots_both_providers · green · KeyError: 'llm_provider'
TP10 · (R3) · tests/test_agent_config_service.py::test_tp10_provider_change_creates_snapshot_and_tenant_event · green · assert 1 == 2
TP11 · (R4, E3, E4) · tests/test_agent_config_service.py::test_tp11_unchanged_or_null_providers_do_not_version · green · Existing behavior regression guard passes
TP13 · (R5) · tests/test_agent_config_routes.py::test_tp13_bad_create_provider_is_rejected_without_writes · green · assert 201 == 422  +  where 201 = <Response [201 Created]>.status_code
TP14 · (R5) · tests/test_agent_config_routes.py::test_tp14_bad_update_provider_preserves_config_and_history · green · assert 200 == 422  +  where 200 = <Response [200 OK]>.status_code
TP15 · (R3) · tests/test_agent_config_routes.py::test_tp15_provider_update_is_returned_as_new_version · green · KeyError: 'llm_provider'
TP16 · (R6, E5) · tests/test_agent_config_routes.py::test_tp16_other_tenant_cannot_read_edit_or_list_versions · green · Existing behavior regression guard passes
TP17 · (R9) · tests/test_agent_config_routes.py::test_tp17_old_versions_return_null_providers · green · ValueError: not enough values to unpack (expected 2, got 1)
TP18 · (R1, E1) · tests/test_agent_config_repository.py::test_tp18_migration_defaults_old_configs_preserves_nullable_history_and_is_repeatable · green · FileNotFoundError: [Errno 2] No such file or directory: '/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-
TP19 · (R2) · tests/test_agent_config_repository.py::test_tp19_insert_persists_providers_in_config_and_snapshot_with_tenant_isolation · green · FileNotFoundError: [Errno 2] No such file or directory: '/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-
TP20 · (R3) · tests/test_agent_config_repository.py::test_tp20_update_persists_provider_and_rejects_other_tenant · green · FileNotFoundError: [Errno 2] No such file or directory: '/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-
TP21 · (R10) · tests/test_readme.py::test_tp21_readme_covers_real_vapi_workflow_and_provider_switch · green · assert '### Manual Vapi test checklist' in '# Voice Agent - AI Commerce Agent Platform (multi-tenant)\n\nAn AI voice agent that **calls customers** (o
TP22 · (R11, E8) · tests/test_voice_simulator_scenarios_base.py::test_tp22_search_speaks_only_contract_articles · green · assert False  +  where False = <built-in method startswith of str object at 0x10c3f4f30>('I could not find an article')  +    where <built-in method s
TP23 · (R2) · tests/test_agent_config_routes.py::test_tp23_create_and_read_expose_selected_providers · green · KeyError: 'llm_provider'
TP24 · (R12, E10) · tests/test_agent_config_routes.py::test_tp24_viewer_cannot_write_providers · green · Existing behavior regression guard passes
TP25 · (R3) · tests/test_agent_config_service.py::test_tp25_switching_both_providers_creates_one_complete_version · green · assert 1 == 2
TP26 · (R3, R4) · tests/test_agent_config_service.py::test_tp26_null_provider_preserved_during_other_provider_change · green · KeyError: 'llm_provider'
TP27 · (R11) · tests/test_voice_simulator_scenarios_base.py::test_tp27_first_dictionary_includes_empty_dictionary · green · Existing behavior regression guard passes
