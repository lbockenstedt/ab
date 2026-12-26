# CODEMAP -- .

_Generated 2026-12-25 01:21 UTC by `tools/codemap_scanner.py` -- single-pass AST, stdlib only._

| metric | value |
| --- | --- |
| files scanned | 378 |
| parsed ok | 378 |
| parse failures | 0 |
| top-level defs | 5396 |
| total defs (f/c/m) | 7553 |
| call sites | 50452 |
| resolved call sites | 38200 |
| unresolved call sites | 12252 |
| import edges | 666 |
| cross-module call edges | 497 |
| distinct modules | 379 |

## 1. Cross-module dependency map

### 1.1 Hubs -- most depended-upon (by fan-in)

| module | fan-in | importers |
| --- | --- | --- |
| main | 77 | admin_ops, ai_spend, app_state, batch, chat, config_store, feature_build, feature_drive, fix_engine, fix_outcomes, github_ops, hub_agent ... |
| model_selection | 33 | agent_orchestrator, chat, feature_build, feature_drive, fix_engine, github_ops, hub_agent, llm_client, llm_proxy, log_scan, pr_remediate, pr_review ... |
| pr_remediate | 29 | fix_engine, mission_control, pr_review, routes, tests/test_ai_fix_ci_repair, tests/test_ai_fix_pr_standard_review, tests/test_docs_prs_not_gated, tests/test_dual_panel_composite_scoring, tests/test_fleet_guardrails_and_agents, tests/test_last_turn_opus_escalation, tests/test_pr_remediate, tests/test_premium_escalation ... |
| fix_engine | 28 | admin_ops, check_test_regressions, feature_build, feature_drive, llm_proxy, main, pr_actions, pr_override_gate, pr_panel_receipts, pr_remediate, pr_review, routes ... |
| app_state | 27 | admin_ops, fix_engine, hub_agent, llm_client, main, pr_actions, pr_local_hold, pr_override_gate, pr_panel_receipts, pr_remediate, pr_review, routes ... |
| llm_client | 25 | agent_orchestrator, feature_build, fix_engine, hub_agent, llm_proxy, main, pr_remediate, pr_review, routes, stage_models, submission_review, tests/test_ai_fix_pr_standard_review ... |
| config_store | 24 | admin_ops, ai_spend, app_state, auth, feature_build, fix_outcomes, llm_client, llm_proxy, local_requests, main, oidc, pr_actions ... |
| github_ops | 20 | admin_ops, chat, feature_build, feature_drive, fix_engine, log_scan, main, pr_actions, pr_review, routes, sim_session, submission_publish ... |
| model_registry | 19 | ai_spend, fix_engine, llm_client, llm_migrate, llm_proxy, model_selection, request_activity, routes, stage_models, tests/test_llm_client_requirements_path, tests/test_lm_pool_provider, tests/test_model_registry ... |
| branch_policy | 18 | feature_build, fix_engine, pr_actions, pr_remediate, pr_review, routes, tests/test_branch_policy, tests/test_branch_policy_settings, tests/test_direct_push_guard, tests/test_docs_prs_not_gated, tests/test_feature_automerge_gate, tests/test_feature_build ... |
| workers | 18 | feature_drive, llm_client, local_requests, main, pr_review, routes, tests/test_close_shipped_features, tests/test_connectivity_outage_alert, tests/test_failed_retry, tests/test_fix_publication_outcomes, tests/test_ghost_alerts, tests/test_github_state_sync ... |
| local_requests | 16 | feature_build, feature_checkpoint, fix_engine, llm_client, pr_panel_receipts, pr_review, request_activity, routes, tests/test_autonomy_recovery, tests/test_fix_update_receipts, tests/test_llm_queue_progress, tests/test_pr_panel_hold_api ... |
| feature_boundary | 15 | feature_build, feature_drive, fix_engine, llm_proxy, pr_remediate, pr_review, routes, sim_session, tests/test_docs_prs_not_gated, tests/test_feature_automerge_gate, tests/test_feature_boundary, tests/test_feature_build ... |
| pr_review | 15 | pr_remediate, pr_review_score, routes, scripts/local_review, tests/test_ai_fix_pr_standard_review, tests/test_dual_panel_composite_scoring, tests/test_local_review, tests/test_local_review_attest, tests/test_marker_comment_trust, tests/test_pr_local_hold, tests/test_pr_panel_receipts, tests/test_pr_review_fast_lane ... |
| routes | 13 | admin_ops, main, promote_ops, tests/test_admin_ops, tests/test_ai_spend, tests/test_autonomy_recovery, tests/test_config_store_transactions, tests/test_dashboard_activity, tests/test_mission_control, tests/test_processed_transactions, tests/test_request_activity, tests/test_stage_models ... |
| hub_agent | 11 | fix_engine, routes, tests/test_hub_agent_console_accounts, tests/test_hub_agent_mtls_materials, tests/test_hub_agent_stale_hub_secret, tests/test_hub_agent_tls_verify_diagnostic, tests/test_llm_queue_progress, tests/test_lm_complete, tests/test_login_failure_report, tests/test_probe_detection, workers |
| log_scan | 11 | feature_drive, fix_engine, health_check, hub_agent, main, routes, tests/test_edit_guards, tests/test_ghost_alerts, tests/test_issue_reopen_propagation, tests/test_processed_transactions, tests/test_webui_shell |
| repo_tools | 11 | feature_build, fix_engine, llm_client, local_repo_agent, pr_review, tests/test_autonomy_recovery, tests/test_local_repo_agent, tests/test_pr_fix_retry_feedback, tests/test_repo_tools_agentic_fix, tests/test_repo_tools_build_agent, tests/test_stage2_cli_parity |
| auth | 10 | main, oidc, routes, tests/test_ai_spend, tests/test_dashboard_activity, tests/test_mission_control, tests/test_oidc, tests/test_pr_local_hold, tests/test_pr_panel_hold_api, tests/test_webui_shell |
| mission_control | 9 | app_state, main, routes, tests/test_dashboard_activity, tests/test_dual_panel_composite_scoring, tests/test_mission_control, tests/test_rendered_review_head, tests/test_request_activity, tests/test_show_log_details |
| fix_progress | 8 | feature_build, fix_engine, pr_remediate, pr_review, tests/test_fix_model_ladder, tests/test_fix_progress, tests/test_review_ladder, tests/test_uncapped_free_loops |
| local_repo_agent | 8 | feature_build, fix_engine, llm_client, pr_review, tests/test_autonomy_recovery, tests/test_local_repo_agent, tests/test_local_repo_agent_crlf, tests/test_reviewer_tool_budget_wrapup |
| pr_review_score | 8 | feature_drive, fix_engine, github_ops, pr_remediate, pr_review, scripts/local_review, tests/test_marker_comment_trust, tests/test_pr_review_score |
| skills_loader | 8 | feature_build, feature_drive, fix_engine, pr_review, scripts/local_review, sim_session, tests/test_local_review, workers |
| ai_spend | 7 | fix_engine, llm_client, main, pr_review, routes, tests/test_ai_spend, tests/test_fix_outcomes |
| az_console | 7 | auto_scale, azure_health, chat, tests/test_auto_scale, tests/test_az_console, tests/test_az_console_shell_vetting, tests/test_health_check |
| worker_activity | 7 | local_requests, mission_control, request_activity, tests/test_llm_queue_progress, tests/test_request_activity, tests/test_worker_activity, tests/test_worker_activity_receipts |
| feature_allowlist | 6 | pr_remediate, pr_review, tests/test_docs_prs_not_gated, tests/test_feature_allowlist, tests/test_feature_automerge_gate, tests/test_promotion_confidence_bypass |
| feature_build | 6 | feature_drive, routes, tests/test_feature_drive_classify, tests/test_feature_publication_recovery, tests/test_processed_transactions, tests/test_review_ladder |
| fix_failures | 6 | pr_remediate, pr_review, tests/test_pr_fix_retry_feedback, tests/test_remediation_barren_budget, tests/test_remediation_contended_budget, tests/test_review_thrash_rework |

### 1.2 Drivers -- heaviest dependencies (by fan-out)

| module | fan-out | depends-on |
| --- | --- | --- |
| pr_review | 36 | ai_spend, app_state, attr_definition_lookup, batch, branch_policy, check_test_regressions, check_tooltips, check_unattended_mutation, config_store, feature_allowlist, feature_boundary, fix_engine, fix ... |
| routes | 32 | ai_spend, app_state, auth, auto_scale, branch_policy, chat, config_store, feature_boundary, feature_build, fix_engine, fix_outcomes, gh_actions_health, github_ops, health_check, hub_agent, llm_client, ... |
| fix_engine | 23 | ai_spend, app_state, branch_policy, check_test_regressions, feature_boundary, fix_progress, fix_update_guard, fleet_checks, github_ops, hub_agent, llm_client, local_repo_agent, local_requests, log_sca ... |
| main | 21 | admin_ops, ai_spend, app_state, auth, batch, chat, config_store, dedup, fix_engine, github_ops, llm_client, llm_migrate, llm_proxy, log_scan, mission_control, ollama_setup, probe_signatures, routes, s ... |
| pr_remediate | 20 | app_state, branch_policy, contract_guard, feature_allowlist, feature_boundary, fix_engine, fix_failures, fix_progress, fix_update_guard, fleet_guardrails, llm_client, model_selection, perf_auditor, pr ... |
| feature_build | 17 | branch_policy, config_store, feature_boundary, feature_checkpoint, fix_engine, fix_progress, fix_update_guard, fleet_checks, github_ops, llm_client, local_repo_agent, local_requests, main, model_selec ... |
| llm_client | 14 | ai_spend, app_state, batch, claude_cli_native_tools, config_store, llm_perf, local_repo_agent, local_requests, main, model_registry, model_selection, repo_tools, request_activity, workers |
| workers | 14 | feature_drive, fix_engine, fix_update_guard, gh_actions_health, health_check, hub_agent, llm_client, local_requests, main, model_registry, ollama_setup, pr_review, promote_ops, skills_loader |
| feature_drive | 10 | feature_boundary, feature_build, fix_engine, github_ops, log_scan, main, model_selection, pr_review_score, skills_loader, workers |
| pr_actions | 9 | app_state, branch_policy, config_store, fix_engine, gh_actions_health, github_ops, main, pr_override_gate, pr_panel_receipts |
| tests/test_processed_transactions | 9 | app_state, config_store, feature_build, fix_engine, github_ops, log_scan, main, routes, workers |
| hub_agent | 8 | app_state, llm_client, log_scan, main, model_selection, os_updates_ab, request_session, sim_session |
| tests/test_pr_panel_receipts | 8 | app_state, fix_engine, local_requests, main, pr_panel_receipts, pr_review, pr_review_retry, workers |
| tests/test_review_ladder | 8 | app_state, feature_build, fix_engine, fix_progress, llm_client, local_requests, main, pr_review |
| llm_proxy | 7 | chat, config_store, feature_boundary, fix_engine, llm_client, model_registry, model_selection |
| submission_review | 7 | config_store, fix_engine, llm_client, main, submission_publish, submission_routes, submission_store |
| tests/test_ai_fix_pr_standard_review | 7 | app_state, fix_engine, llm_client, main, pr_actions, pr_remediate, pr_review |
| tests/test_autonomy_recovery | 7 | config_store, feature_checkpoint, local_repo_agent, local_requests, main, repo_tools, routes |
| tests/test_llm_queue_progress | 7 | app_state, hub_agent, llm_client, local_requests, main, request_activity, worker_activity |
| tests/test_pr_local_hold | 7 | app_state, auth, fix_engine, llm_client, main, pr_local_hold, pr_review |
| tests/test_pr_panel_hold_api | 7 | app_state, auth, fix_engine, local_requests, main, pr_panel_receipts, workers |
| tests/test_review_thrash_rework | 7 | app_state, fix_failures, llm_client, main, model_selection, pr_remediate, review_progress |
| admin_ops | 6 | app_state, config_store, fix_engine, github_ops, main, routes |
| tests/test_ai_spend | 6 | ai_spend, auth, config_store, llm_client, main, routes |
| tests/test_fleet_guardrails_and_agents | 6 | contract_guard, fleet_guardrails, perf_auditor, pr_concierge, pr_remediate, twin_sync |
| tests/test_marker_comment_trust | 6 | feature_drive, fix_engine, github_ops, main, pr_review, pr_review_score |
| tests/test_mission_control | 6 | app_state, auth, main, mission_control, pr_actions, routes |
| tests/test_request_activity | 6 | github_ops, main, mission_control, request_activity, routes, worker_activity |
| chat | 5 | agent_orchestrator, az_console, github_ops, main, model_selection |
| request_activity | 5 | config_store, local_requests, main, model_registry, worker_activity |

### 1.3 All import edges (src -> local deps)

- `pr_review` -> ai_spend, app_state, attr_definition_lookup, batch, branch_policy, check_test_regressions, check_tooltips, check_unattended_mutation, config_store, feature_allowlist, feature_boundary, fix_engine, fix_failures, fix_outcomes, fix_progress, fix_update_guard, fleet_checks, gh_actions_health, github_ops, lint_python, llm_client, local_repo_agent, local_requests, model_selection, pr_actions, pr_local_hold, pr_panel_receipts, pr_remediate, pr_review_retry, pr_review_score, pr_template, repo_tools, review_progress, secrets_scan, skills_loader, workers
- `routes` -> ai_spend, app_state, auth, auto_scale, branch_policy, chat, config_store, feature_boundary, feature_build, fix_engine, fix_outcomes, gh_actions_health, github_ops, health_check, hub_agent, llm_client, local_requests, log_scan, main, mission_control, model_registry, model_selection, oidc, pr_actions, pr_local_hold, pr_override_gate, pr_panel_receipts, pr_remediate, pr_review, review_progress, stage_models, workers
- `fix_engine` -> ai_spend, app_state, branch_policy, check_test_regressions, feature_boundary, fix_progress, fix_update_guard, fleet_checks, github_ops, hub_agent, llm_client, local_repo_agent, local_requests, log_scan, main, model_registry, model_selection, pr_remediate, pr_review_score, pr_template, repo_tools, skills_loader, stage_models
- `main` -> admin_ops, ai_spend, app_state, auth, batch, chat, config_store, dedup, fix_engine, github_ops, llm_client, llm_migrate, llm_proxy, log_scan, mission_control, ollama_setup, probe_signatures, routes, submission_review, submission_routes, workers
- `pr_remediate` -> app_state, branch_policy, contract_guard, feature_allowlist, feature_boundary, fix_engine, fix_failures, fix_progress, fix_update_guard, fleet_guardrails, llm_client, model_selection, perf_auditor, pr_actions, pr_concierge, pr_review, pr_review_score, review_progress, secrets_scan, twin_sync
- `feature_build` -> branch_policy, config_store, feature_boundary, feature_checkpoint, fix_engine, fix_progress, fix_update_guard, fleet_checks, github_ops, llm_client, local_repo_agent, local_requests, main, model_selection, pr_template, repo_tools, skills_loader
- `llm_client` -> ai_spend, app_state, batch, claude_cli_native_tools, config_store, llm_perf, local_repo_agent, local_requests, main, model_registry, model_selection, repo_tools, request_activity, workers
- `workers` -> feature_drive, fix_engine, fix_update_guard, gh_actions_health, health_check, hub_agent, llm_client, local_requests, main, model_registry, ollama_setup, pr_review, promote_ops, skills_loader
- `feature_drive` -> feature_boundary, feature_build, fix_engine, github_ops, log_scan, main, model_selection, pr_review_score, skills_loader, workers
- `pr_actions` -> app_state, branch_policy, config_store, fix_engine, gh_actions_health, github_ops, main, pr_override_gate, pr_panel_receipts
- `tests/test_processed_transactions` -> app_state, config_store, feature_build, fix_engine, github_ops, log_scan, main, routes, workers
- `hub_agent` -> app_state, llm_client, log_scan, main, model_selection, os_updates_ab, request_session, sim_session
- `tests/test_pr_panel_receipts` -> app_state, fix_engine, local_requests, main, pr_panel_receipts, pr_review, pr_review_retry, workers
- `tests/test_review_ladder` -> app_state, feature_build, fix_engine, fix_progress, llm_client, local_requests, main, pr_review
- `llm_proxy` -> chat, config_store, feature_boundary, fix_engine, llm_client, model_registry, model_selection
- `submission_review` -> config_store, fix_engine, llm_client, main, submission_publish, submission_routes, submission_store
- `tests/test_ai_fix_pr_standard_review` -> app_state, fix_engine, llm_client, main, pr_actions, pr_remediate, pr_review
- `tests/test_autonomy_recovery` -> config_store, feature_checkpoint, local_repo_agent, local_requests, main, repo_tools, routes
- `tests/test_llm_queue_progress` -> app_state, hub_agent, llm_client, local_requests, main, request_activity, worker_activity
- `tests/test_pr_local_hold` -> app_state, auth, fix_engine, llm_client, main, pr_local_hold, pr_review
- `tests/test_pr_panel_hold_api` -> app_state, auth, fix_engine, local_requests, main, pr_panel_receipts, workers
- `tests/test_review_thrash_rework` -> app_state, fix_failures, llm_client, main, model_selection, pr_remediate, review_progress
- `admin_ops` -> app_state, config_store, fix_engine, github_ops, main, routes
- `tests/test_ai_spend` -> ai_spend, auth, config_store, llm_client, main, routes
- `tests/test_fleet_guardrails_and_agents` -> contract_guard, fleet_guardrails, perf_auditor, pr_concierge, pr_remediate, twin_sync
- `tests/test_marker_comment_trust` -> feature_drive, fix_engine, github_ops, main, pr_review, pr_review_score
- `tests/test_mission_control` -> app_state, auth, main, mission_control, pr_actions, routes
- `tests/test_request_activity` -> github_ops, main, mission_control, request_activity, routes, worker_activity
- `chat` -> agent_orchestrator, az_console, github_ops, main, model_selection
- `request_activity` -> config_store, local_requests, main, model_registry, worker_activity
- `scripts/local_review` -> fix_engine, main, pr_review, pr_review_score, skills_loader
- `submission_routes` -> app_state, config_store, github_ops, main, submission_store
- `tests/test_admin_ops` -> admin_ops, app_state, config_store, main, routes
- `tests/test_dashboard_activity` -> app_state, auth, main, mission_control, routes
- `tests/test_fix_model_ladder` -> fix_engine, fix_progress, llm_client, main, model_selection
- `tests/test_webui_shell` -> app_state, auth, log_scan, main, routes
- `app_state` -> config_store, main, mission_control, review_progress
- `github_ops` -> dedup, main, model_selection, pr_review_score
- `sim_session` -> feature_boundary, github_ops, main, skills_loader
- `submission_publish` -> github_ops, main, pr_template, submission_routes
- `tests/test_ai_fix_ci_repair` -> app_state, main, pr_actions, pr_remediate
- `tests/test_docs_prs_not_gated` -> branch_policy, feature_allowlist, feature_boundary, pr_remediate
- `tests/test_dual_panel_composite_scoring` -> main, mission_control, pr_remediate, pr_review
- `tests/test_feature_publication_recovery` -> branch_policy, config_store, feature_build, feature_drive
- `tests/test_fix_failure_classification` -> fix_engine, llm_client, main, model_selection
- `tests/test_fix_outcomes` -> ai_spend, config_store, fix_outcomes, main
- `tests/test_fix_publication_outcomes` -> config_store, fix_engine, main, workers
- `tests/test_lm_pool_provider` -> llm_client, main, model_registry, workers
- `tests/test_promotion_confidence_bypass` -> branch_policy, feature_allowlist, feature_boundary, pr_remediate
- `tests/test_stage_models` -> llm_client, main, routes, stage_models
- `tests/test_submission_review` -> main, submission_review, submission_routes, submission_store
- `tests/test_worker_activity_receipts` -> local_requests, main, request_activity, worker_activity
- `ai_spend` -> config_store, main, model_registry
- `health_check` -> auto_scale, azure_health, log_scan
- `local_requests` -> config_store, worker_activity, workers
- `log_scan` -> github_ops, main, model_selection
- `mission_control` -> pr_remediate, pr_review_retry, worker_activity
- `pr_override_gate` -> app_state, fix_engine, pr_panel_receipts
- `pr_panel_receipts` -> app_state, fix_engine, local_requests
- `stage_models` -> llm_client, model_registry, model_selection
- `tests/test_connectivity_outage_alert` -> llm_client, main, workers
- `tests/test_edit_guards` -> fix_engine, log_scan, main
- `tests/test_feature_automerge_gate` -> branch_policy, feature_allowlist, feature_boundary
- `tests/test_feature_build` -> branch_policy, feature_boundary, model_selection
- `tests/test_ghost_alerts` -> log_scan, main, workers
- `tests/test_health_check` -> az_console, azure_health, health_check
- `tests/test_lm_complete` -> hub_agent, llm_client, main
- `tests/test_local_review` -> main, pr_review, skills_loader
- `tests/test_local_review_attest` -> app_state, main, pr_review
- `tests/test_pr_review_fast_lane` -> gh_actions_health, main, pr_review
- `tests/test_promotion_brief` -> main, pr_review, pr_template
- `tests/test_repo_tools_agentic_fix` -> model_registry, model_selection, repo_tools
- `tests/test_rules_digest` -> fix_engine, fleet_checks, main
- `tests/test_submission_routes` -> main, submission_routes, submission_store
- `agent_orchestrator` -> llm_client, model_selection
- `fix_outcomes` -> config_store, main
- `oidc` -> auth, config_store
- `promote_ops` -> main, routes
- `request_session` -> main, sim_session
- `tests/test_agent_orchestrator` -> agent_orchestrator, model_selection
- `tests/test_auto_scale` -> auto_scale, az_console
- `tests/test_chat_fix_routing` -> github_ops, main
- `tests/test_close_shipped_features` -> main, workers
- `tests/test_config_store_transactions` -> main, routes
- `tests/test_failed_retry` -> main, workers
- `tests/test_feature_drive_classify` -> feature_boundary, feature_build
- `tests/test_fix_update_receipts` -> local_requests, main
- `tests/test_function_edits` -> fix_engine, main
- `tests/test_github_state_sync` -> main, workers
- `tests/test_issue_reopen_propagation` -> github_ops, log_scan
- `tests/test_llm_client_requirements_path` -> model_registry, model_selection
- `tests/test_local_repo_agent` -> local_repo_agent, repo_tools
- `tests/test_model_registry` -> model_registry, model_selection
- `tests/test_no_security_issues` -> github_ops, main
- `tests/test_nvidia_provider` -> llm_migrate, model_registry
- `tests/test_oidc` -> auth, oidc
- `tests/test_openrouter_free_first` -> model_registry, model_selection
- `tests/test_os_updates_ab` -> os_update, os_updates_ab
- `tests/test_pr_fix_retry_feedback` -> fix_failures, repo_tools
- `tests/test_pr_remediate` -> model_selection, pr_remediate
- `tests/test_premium_escalation` -> model_registry, pr_remediate
- `tests/test_probe_detection` -> hub_agent, probe_signatures
- `tests/test_recurrence_comment` -> github_ops, main
- `tests/test_remediation_barren_budget` -> fix_failures, pr_remediate
- `tests/test_remediation_contended_budget` -> fix_failures, pr_remediate
- `tests/test_remediation_fail_loop` -> pr_remediate, review_progress
- `tests/test_request_session` -> request_session, sim_session
- `tests/test_retry_lane_worker` -> main, workers
- `tests/test_sonnet_55_first_fix_attempt` -> model_registry, model_selection
- `tests/test_stage1_delivery` -> main, workers
- `tests/test_stage2_cli_parity` -> main, repo_tools
- `tests/test_submission_publish` -> submission_publish, submission_store
- `tests/test_uncapped_free_loops` -> fix_progress, pr_remediate
- `tests/test_update_singleflight` -> fix_update_guard, main
- `auth` -> config_store
- `auto_scale` -> az_console
- `azure_health` -> az_console
- `batch` -> main
- `check_test_regressions` -> fix_engine
- `codebase_audit/audit_db` -> codebase_audit
- `codebase_audit/cli` -> codebase_audit
- `codebase_audit/engine` -> codebase_audit
- `codebase_audit/panels` -> <root>
- `config_store` -> main
- `feature_checkpoint` -> local_requests
- `llm_migrate` -> model_registry
- `local_repo_agent` -> repo_tools
- `model_selection` -> model_registry
- `ollama_setup` -> main
- `os_updates_ab` -> os_update
- `pr_local_hold` -> app_state
- `pr_review_score` -> pr_review
- `skills_loader` -> main
- `tests/test_analyze_logs_requirements` -> model_selection
- `tests/test_attr_definition_lookup` -> attr_definition_lookup
- `tests/test_auth_lifecycle` -> oidc
- `tests/test_az_console` -> az_console
- `tests/test_az_console_shell_vetting` -> az_console
- `tests/test_batch_gemini_key` -> batch
- `tests/test_branch_policy` -> branch_policy
- `tests/test_branch_policy_settings` -> branch_policy
- `tests/test_chat_requirements` -> model_selection
- `tests/test_check_test_regressions` -> check_test_regressions
- `tests/test_check_tooltips` -> check_tooltips
- `tests/test_check_unattended_mutation` -> check_unattended_mutation
- `tests/test_claude_cli_build_profile` -> claude_cli_native_tools
- `tests/test_claude_cli_native_tools` -> claude_cli_native_tools
- `tests/test_dedup` -> dedup
- `tests/test_direct_push_guard` -> branch_policy
- `tests/test_feature_allowlist` -> feature_allowlist
- `tests/test_feature_boundary` -> feature_boundary
- `tests/test_feature_settings_roundtrip` -> branch_policy
- `tests/test_fix_boundary_publication` -> feature_boundary
- `tests/test_fix_engine_retry_triggers` -> model_selection
- `tests/test_fix_engine_reviewer_panel` -> model_selection
- `tests/test_fix_progress` -> fix_progress
- `tests/test_fleet_checks` -> fleet_checks
- `tests/test_gh_actions_health` -> gh_actions_health
- `tests/test_health_check_settings` -> health_check
- `tests/test_hub_agent_console_accounts` -> hub_agent
- `tests/test_hub_agent_help_ask_requirements` -> model_selection
- `tests/test_hub_agent_mtls_materials` -> hub_agent
- `tests/test_hub_agent_stale_hub_secret` -> hub_agent
- `tests/test_hub_agent_tls_verify_diagnostic` -> hub_agent
- `tests/test_integration_branch` -> branch_policy
- `tests/test_last_turn_opus_escalation` -> pr_remediate
- `tests/test_lint_python_ruff_resolution` -> lint_python
- `tests/test_llm_client_instrumentation` -> llm_perf
- `tests/test_llm_migrate` -> llm_migrate
- `tests/test_llm_perf_store` -> llm_perf
- `tests/test_local_repo_agent_crlf` -> local_repo_agent
- `tests/test_login_failure_report` -> hub_agent
- `tests/test_model_provider_policy` -> model_selection
- `tests/test_model_registry_ui` -> model_registry
- `tests/test_model_selection` -> model_selection
- `tests/test_model_selection_explain` -> model_selection
- `tests/test_oidc_directory_groups` -> oidc
- `tests/test_os_request_expiry` -> os_updates_ab
- `tests/test_pr_actions_branch_deletion` -> branch_policy
- `tests/test_pr_fix_local_admission` -> llm_client
- `tests/test_pr_intent_statement` -> pr_template
- `tests/test_pr_review_own_pr_skip` -> branch_policy
- `tests/test_pr_review_score` -> pr_review_score
- `tests/test_promote_ops` -> promote_ops
- `tests/test_promotion_soft_score_no_remediate` -> pr_remediate
- `tests/test_queue_for_retry_stale` -> pr_review_retry
- `tests/test_remediate_before_merge` -> pr_remediate
- `tests/test_remediation_attempts_persist` -> pr_remediate
- `tests/test_remediation_fleet_owned` -> pr_remediate
- `tests/test_remediation_guardrails` -> pr_remediate
- `tests/test_remediation_latch_recovery` -> pr_remediate
- `tests/test_remediation_merge_eligible` -> pr_remediate
- `tests/test_remediation_objective` -> pr_remediate
- `tests/test_remediation_panel_states` -> pr_remediate
- `tests/test_remediation_pending` -> pr_remediate
- `tests/test_rendered_review_head` -> mission_control
- `tests/test_repo_tools_build_agent` -> repo_tools
- `tests/test_reviewed_head_merge` -> pr_override_gate
- `tests/test_reviewer_tool_budget_wrapup` -> local_repo_agent
- `tests/test_secrets_scan` -> secrets_scan
- `tests/test_self_undefined_names` -> lint_python
- `tests/test_show_log_details` -> mission_control
- `tests/test_sim_session` -> sim_session
- `tests/test_submission_store` -> submission_store
- `tests/test_templates_no_hot_reload` -> main
- `tests/test_tier1_merge_deadlock` -> pr_remediate
- `tests/test_undefined_name_evidence` -> lint_python
- `tests/test_worker_activity` -> worker_activity
- `watchdog` -> os_updates_ab

### 1.4 Cross-module call edges (top, by frequency)

| caller | callee-module | calls |
| --- | --- | --- |
| routes | main | 54 |
| workers | main | 40 |
| routes | model_registry | 34 |
| fix_engine | main | 27 |
| tests/test_fleet_checks | fleet_checks | 21 |
| log_scan | main | 19 |
| tests/test_model_registry | model_registry | 19 |
| llm_migrate | model_registry | 17 |
| chat | main | 15 |
| pr_review | fix_engine | 15 |
| routes | oidc | 15 |
| app_state | main | 14 |
| tests/test_review_ladder | fix_engine | 13 |
| tests/test_sim_session | sim_session | 13 |
| tests/test_oidc | oidc | 12 |
| feature_build | fix_engine | 11 |
| feature_drive | main | 11 |
| tests/test_health_check | health_check | 11 |
| tests/test_request_session | request_session | 11 |
| fix_engine | llm_client | 10 |
| routes | llm_client | 10 |
| tests/test_branch_policy | branch_policy | 10 |
| tests/test_edit_guards | fix_engine | 10 |
| tests/test_mission_control | mission_control | 10 |
| github_ops | main | 9 |
| tests/test_pr_panel_receipts | pr_panel_receipts | 9 |
| workers | llm_client | 9 |
| llm_client | main | 8 |
| pr_panel_receipts | local_requests | 8 |
| tests/test_pr_panel_receipts | local_requests | 8 |
| tests/test_worker_activity_receipts | worker_activity | 8 |
| feature_build | main | 7 |
| llm_client | model_selection | 7 |
| tests/test_agent_orchestrator | agent_orchestrator | 7 |
| tests/test_ai_spend | ai_spend | 7 |
| tests/test_processed_transactions | fix_engine | 7 |
| codebase_audit/cli | codebase_audit | 6 |
| feature_build | local_requests | 6 |
| github_ops | dedup | 6 |
| llm_client | ai_spend | 6 |
| model_selection | model_registry | 6 |
| pr_remediate | fix_engine | 6 |
| pr_review | pr_panel_receipts | 6 |
| pr_review | app_state | 6 |
| routes | stage_models | 6 |
| routes | fix_engine | 6 |
| tests/test_lm_pool_provider | llm_client | 6 |
| tests/test_model_selection | model_selection | 6 |
| tests/test_pr_intent_statement | pr_template | 6 |
| tests/test_submission_publish | submission_publish | 6 |
| tests/test_worker_activity_receipts | local_requests | 6 |
| auto_scale | az_console | 5 |
| feature_build | llm_client | 5 |
| fix_engine | local_requests | 5 |
| local_repo_agent | repo_tools | 5 |
| ollama_setup | main | 5 |
| pr_remediate | review_progress | 5 |
| scripts/local_review | fix_engine | 5 |
| tests/test_ai_fix_ci_repair | pr_remediate | 5 |
| tests/test_failed_retry | workers | 5 |

## 2. Call hotspots

### 2.1 Most-called functions/classes (by call-site count)

| name | module | calls | defined@ |
| --- | --- | --- | --- |
| LlmRequirements | model_selection | 26 | model_selection.py:40 |
| load_config | main | 18 | main (undef/external) |
| warning | main | 16 | main (undef/external) |
| info | main | 15 | main (undef/external) |
| error | main | 13 | main (undef/external) |
| select_model | model_selection | 11 | model_selection.py:394 |
| debug | main | 10 | main (undef/external) |
| resolve | model_registry | 9 | model_registry.py:1193 |
| is_local_provider | model_registry | 8 | model_registry.py:60 |
| get | main | 8 | main (undef/external) |
| pending | local_requests | 8 | local_requests.py:125 |
| _claim_issue | fix_engine | 8 | fix_engine.py:7090 |
| _release_issue | fix_engine | 8 | fix_engine.py:7103 |
| auto_remediate_pr | pr_remediate | 8 | pr_remediate.py:1265 |
| remediation_pending | pr_remediate | 8 | pr_remediate.py:1052 |
| exception | main | 7 | main (undef/external) |
| load_processed | main | 7 | main (undef/external) |
| update_processed | main | 7 | main (undef/external) |
| _ensure_label | github_ops | 7 | github_ops.py:202 |
| FixProgress | fix_progress | 7 | fix_progress.py:34 |
| is_trusted_comment | pr_review_score | 7 | pr_review_score.py:109 |
| capability_rank | model_registry | 7 | model_registry.py:137 |
| should_remediate | pr_remediate | 7 | pr_remediate.py:581 |
| maybe_auto_remediate | pr_remediate | 7 | pr_remediate.py:1833 |
| get_log_path | main | 6 | main.py:116 |
| get | app_state | 6 | app_state (undef/external) |
| set_task_step | app_state | 6 | app_state.py:114 |
| call_llm | main | 6 | main (undef/external) |
| update_task_state | main | 6 | main (undef/external) |
| _enumerate_candidates | llm_client | 6 | llm_client.py:3253 |
| load_config | config_store | 6 | config_store.py:373 |
| MessageSigner | hub_agent | 6 | hub_agent.py:160 |
| upgrade_copilot_model_rules | model_registry | 6 | model_registry.py:774 |
| SubmissionStore | submission_store | 6 | submission_store.py:25 |
| resolve_self_diagnosis_repo | main | 5 | main (undef/external) |
| ProcessedStoreError | config_store | 5 | config_store.py:439 |
| get_llm_perf_snapshot | llm_client | 5 | llm_client.py:2787 |
| _model_key | llm_client | 5 | llm_client.py:2793 |
| LmPoolUnavailable | llm_client | 5 | llm_client.py:3886 |
| process_single_issue | fix_engine | 5 | fix_engine.py:7219 |
| auto_branch_name | branch_policy | 5 | branch_policy.py:81 |
| evidence | local_requests | 5 | local_requests.py:131 |
| render | pr_template | 5 | pr_template.py:85 |
| consume | local_requests | 5 | local_requests.py:137 |
| retire_completed | local_requests | 5 | local_requests.py:162 |
| apply_ai_fix | fix_engine | 5 | fix_engine.py:5619 |
| LmPoolDeferred | llm_client | 5 | llm_client.py:3894 |
| LmPoolDispatchUnknown | llm_client | 5 | llm_client.py:3890 |
| is_free_provider | fix_progress | 5 | fix_progress.py:19 |
| get_monitored_repos | github_ops | 5 | github_ops.py:33 |
| _get_hub_agent_client | workers | 5 | workers.py:612 |
| complete | local_requests | 5 | local_requests.py:198 |
| explain_selection | model_selection | 5 | model_selection.py:453 |
| summary | worker_activity | 5 | worker_activity.py:272 |
| snapshot | worker_activity | 5 | worker_activity.py:265 |
| speed_tier | model_registry | 5 | model_registry.py:114 |
| update_pr_review | app_state | 5 | app_state.py:890 |
| identity | pr_panel_receipts | 5 | pr_panel_receipts.py:61 |
| record_pr_review | app_state | 5 | app_state.py:274 |
| __new__ | hub_agent | 5 | hub_agent (undef/external) |

### 2.2 Modules by incoming calls (hot targets)

| module | incoming calls |
| --- | --- |
| fix_engine | 262 |
| main | 246 |
| llm_client | 159 |
| model_registry | 119 |
| pr_remediate | 78 |
| pr_review | 76 |
| workers | 74 |
| fleet_checks | 69 |
| model_selection | 67 |
| local_requests | 61 |
| app_state | 53 |
| mission_control | 53 |
| log_scan | 47 |
| config_store | 46 |
| routes | 45 |
| oidc | 44 |
| az_console | 41 |
| github_ops | 38 |
| branch_policy | 36 |
| worker_activity | 36 |
| pr_panel_receipts | 34 |
| ai_spend | 31 |
| auth | 31 |
| setup/coordinator_env/router | 30 |
| hub_agent | 29 |
| repo_tools | 28 |
| sim_session | 28 |
| request_session | 27 |
| health_check | 26 |
| pr_review_score | 26 |
| chat | 25 |
| feature_build | 25 |
| tests/test_pr_panel_receipts | 23 |
| agent_orchestrator | 21 |
| os_update | 21 |
| pr_actions | 21 |
| .github/hooks/ai_budget | 20 |
| llm_proxy | 18 |
| tests/test_promote_routes | 18 |
| watchdog | 18 |
| pr_template | 17 |
| review_progress | 17 |
| tools/codemap_scanner | 17 |
| auto_scale | 16 |
| tests/test_sim_session | 16 |
| lint_python | 15 |
| scripts/local_review | 15 |
| skills_loader | 15 |
| stage_models | 15 |
| submission_publish | 15 |
| tests/test_update_singleflight | 15 |
| dedup | 14 |
| feature_boundary | 14 |
| gh_actions_health | 14 |
| .claude/skills/model-ledger/localstat | 13 |
| batch | 13 |
| feature_allowlist | 13 |
| feature_drive | 13 |
| llm_perf | 13 |
| tests/test_sandbox_backend | 13 |

## 3. Per-module map

### `fix_engine` -- `fix_engine.py`

_LOC~8734 · funcs 196 · classes 4 · methods 1 · lambdas 5 · calls 2520 · fan-in 28 · fan-out 23_

- _progress(task_id, step=None, **fields) @L45  _Report pipeline progress to the Working on now card (app_state.set_task_step)._
- _opened_at(issue) @L54  _The issue's creation time as a naive local ISO string, or None._
- **class QueueLocalException** @L64 `(Exception)`
    _Kept for backward compatibility with persisted 'awaiting_local' issue states._
- **class FixCheckoutResetError** @L69 `(RuntimeError)`
    _A failed reset prevents another attempt in the same checkout._
- _fix_pr_body(issue, repo_git, base_branch, confidence) @L83  _Render a fix PR's body against the fleet template._
- _robust_json_loads(text) @L147  _json.loads with one repair retry for a recurring, specific failure:_
- _loads_llm_json_object(text) @L177  __robust_json_loads for a single-object LLM answer that may arrive wrapped_
- _sanitize_json_string_newlines(raw) @L208  _Escape raw control characters (newline/CR/tab) found INSIDE a JSON or_
- _relax_json_fix_strings(raw, key_re=None, next_member_re=None, bracket_closes=True) @L285  _Repair the single most destructive way an LLM's fix JSON breaks: a_
- _json_string_spans(text) @L365  _(start, end) index of every JSON string literal in *text*, where `end`_
- _looks_truncated_json(text) @L395  _True when *text* was cut off mid-object rather than being malformed._
- _close_truncated_json(text) @L429  _Complete a response that was cut off mid-object so the COMPLETE edits it_
- _enclosing_flat_object(text, spans, idx) @L556  _(open, close) of the innermost {...} containing *idx*, but ONLY if that_
- _flat_object_keys(text, spans, open_idx, close_idx) @L594  _The key names of a flat object — every string inside it that is followed_
- _repair_missing_object_keys(raw, schema_keys=_EDIT_OBJECT_KEYS, max_repairs=8) @L610  _Re-attach a schema key the model forgot to emit._
- _first_json_array_of_strings(text) @L677  _The first balanced `[...]` in *text* that parses AND is a list of_
- _parse_reviewer_json(raw) @L723  _Parse a reviewer's {confidence, verdict, critique} object, applying the_
- _has_verdict_key(obj) @L756  _True if obj is a dict with a "verdict" key (any letter case)._
- _canon_verdict_keys(obj) @L762  _Return a copy of obj with the verdict/confidence/critique keys lower-cased._
- _balanced_brace_span(text, start) @L769  _The `{...}` substring starting at text[start], ending at its matching `}`_
- _extract_reviewer_verdict(text) @L797  _Find the reviewer's verdict object anywhere in a reply, or None._
- _regression_triage_context(repo_git, issue, prior_commit=None, prior_files=None) @L836  _For a REOPENED, previously-fixed issue: figure out what changed the fix's_
- _prior_failure_context(issue_info) @L908  _For an issue being re-run after a terminal failure: tell the builder WHY_
- _notify_bug_fixed(issue) @L966  _If a GitHub issue came from an LM 'File a Bug' report (hidden bug-report-id_
- _notify_bug_in_progress(issue) @L991  _If a GitHub issue came from an LM 'File a Bug' report (hidden bug-report-id_
- _authenticated_remote(remote, plain_url, token) @L1018  _Re-embeds the GitHub token on a remote only for the duration of a push/pull,_
- push_or_raise(remote, refspec, force=False) @L1031  _remote.push() that FAILS when the push did not land._
- _needs_spoke_core(repo_path) @L1132  _True when this repo imports BaseSpoke but does not contain it._
- _exclude_spoke_core_from_pytest(test_cmd, repo_path) @L1162  _Keep default pytest discovery out of a provisioned _lm checkout._
- _spoke_core_pythonpath(cwd) @L1180  _PYTHONPATH entries for a provisioned _lm checkout, or None._
- _process_has_ambient_caps() @L1211  _True when THIS process holds ambient capabilities._
- _bwrap_launch_prefix() @L1230  _argv prefix that lets bwrap start under ambient capabilities, or []._
- _bwrap_usable() @L1261  _True when bwrap can actually create the namespaces it needs._
- _sandbox_backend() @L1306  _Returns the name of the first usable sandbox backend, or None._
- _bwrap_argv(cwd, command, network=True, venv_bin=None, pythonpath=None) @L1332  _Builds the bubblewrap argv for running `command` in `cwd`._
- run_sandboxed_command(command, cwd, network=True, timeout=SANDBOX_TEST_TIMEOUT) @L1405  _Executes a command in a sandbox. Fails closed (returns an error result)_
- _retry_budget(rec) @L1542  _The automatic-retry fields of an issue record, to carry into its next record._
- _public_reason(text) @L1555  _A model-written reason made safe for a public issue. Fails closed: text that me…_
- _stop_no_code_change(issue, issue_id, why, repo_git, dismiss=True) @L1566  _The coder found no code cause: hand the issue to ops (label, record) and stop r…_
- analyze_issue(issue) @L1617  _Decide whether an issue has enough information to attempt a fix._
- _looks_code_like(tok) @L1749  _True if a bare token looks like a code symbol (camelCase, snake_case, has a_
- _extract_issue_identifiers(issue_body) @L1760  _Pull likely code symbols out of an issue body, most-specific first: explicit_
- _grep_files_for_identifiers(repo_path, all_files, identifiers) @L1805  _Rank repo files by how many of the issue's identifiers they literally contain._
- _extract_error_symbols(issue_body) @L1847  _The highest-signal identifiers ONLY — the exact symbol named by an error message_
- _extract_cited_paths(feedback, all_files, avoid=None) @L1873  _On a RETRY, pull the file paths a reviewer explicitly named out of the_
- identify_files_to_fix(repo_path, issue_body, error_context=None, retarget=False, avoid_paths=None) @L1943  _error_context: the previous attempt's failure feedback, handed to the LLM_
- _test_failure_headline(output, max_ids=5) @L2093  _One-line summary of a failed test run, for the first line of the log entry._
- _sandbox_infra_failure(result) @L2116  _True when the sandbox itself failed, rather than the repository's tests._
- is_verification_infra_failure(message) @L2143  _True when a verify_fix/prepare_environment message reports a broken_
- _exclude_sandbox_venv(repo_path) @L2150  _Keeps sandbox scaffolding out of commits._
- _worktree_state(repo_path) @L2180  _Porcelain status as a {path: code} map, or None if it cannot be read._
- discard_verification_artifacts(repo_path, before) @L2217  _Reverts files that the TEST RUN touched, leaving the fix itself intact._
- _python_requirement_files(repo_path) @L2260  _Every requirements*.txt in the repo, repo-relative and sorted._
- _smoke_available(repo_path) @L2285  _True when verify_fix can run the fleet smoke test: the repo has a CI_
- _smoke_command(*flags) @L2292  _The sandboxed smoke.sh invocation. Fleet rules are skipped because AB_
- prepare_environment(repo_path) @L2302  _Installs dependencies in the sandbox._
- _is_reasoning_model_with_low_threshold(model_name) @L2507  _Detect reasoning models that stub at ~5K tokens vs qwen4's ~24-28K._
- _get_review_caps_for_model(model_name, candidate=None) @L2534  _Return (context_max_chars, total_max_chars) appropriate for this reviewer._
- _parse_review_text_tool_calls(text) @L2619  _Pull <tool_call>{...}</tool_call> blocks out of a reply's text._
- _repo_file_text(repo, head_sha, path, checkout_path=None) @L2644  _Resolve one file's text for the reviewer. Returns (text, error) — exactly_
- _fetch_repo_file_for_review(repo, head_sha, path, checkout_path=None, pattern=None) @L2707  _Executor for fetch_repo_file — read-only, bounded, never raises (a bad_
- _diff_context_paths(prompt, limit) @L2757  _Ordered, de-duplicated file paths named by either header style._
- _full_file_context(repo, head_sha, prompt, can_fetch_itself, checkout_path=None, context_budget=None, model_name=None) @L2774  _Full text of the files this diff touches, as a prompt addendum ("" if none)._
- _run_reviewer_turn(prompt, system_prompt, reviewer_candidate, task_id, repo, head_sha, repo_checkout_path=None) @L2840  _One reviewer's turn. Local seats use bounded JSON tool requests on the_
- _ensure_review_checkout(repo_path, repo, head_sha, config) @L3148  _A local directory claude_cli's native tools (Read/Grep/Glob/git) can_
- _panel_allowlist(config) @L3206  _Active allowlist patterns as a tuple of lower-case strings; () means policy dis…_
- _model_allowed(model, patterns) @L3218  _True when `model` matches any pattern in `patterns` (case-insensitive fnmatch o…_
- _fix_allowlist(config) @L3271  _Active fix-model allowlist patterns; () means policy disabled._
- _csv_models(value) @L3299  _Model ids from a comma/space separated Settings value, in order, without repeat…_
- _ladder_models(config=None) @L3304  _The coding ladder's model ids, in order: the Settings override (FIX_LADDER_MODE…_
- _review_policy(config=None) @L3322  _The ``review`` section from MODEL_POLICY_FILE (``{}`` on any error), with the_
- _ladder_exclusions(config, existing=()) @L3346  _Exclusions that seat the first coding-ladder rung still available, or None._
- _fix_model_exclusions(config, existing=()) @L3409  _Model keys to exclude so only allowlisted models can write code._
- _premium_allowlist(config) @L3473  _Return the premium escalation model patterns (lower-case); () means the tier is…_
- is_premium_fix_model(model, config=None) @L3485  _Is *model* one of the premium escalation models?_
- _premium_fix_exclusions(config, existing=(), *, want_premium=False) @L3497  _Model keys to exclude so the fix pool contains ONLY the premium_
- _last_turn_fix_exclusions(config, existing=()) @L3540  _Model keys to exclude so only Opus-class models write the final fix._
- _is_local_provider(provider) @L3595  _Use the same self-hosted provider classification as the model picker._
- _reviewer_name(candidate) @L3602  _Panel display name carrying the model, e.g. "Reviewer (copilot/claude-opus-5)".…_
- _resolve_builder(config, candidates, builder_n=None, builder_key=None) @L3611  _Resolve the builder's model and exclusion key from ``builder_key`` or ``builder…_
- _select_review_panel(config, builder_n=None, builder_key=None, max_reviewers=_REVIEW_PANEL_MAX) @L3641  _Picks up to max_reviewers DISTINCT models for the reviewer panel via_
- _lm_review_filters(config) @L3846  _Seats for the LM-hosted review passes the config maps, in order (Qwen on both s…_
- _is_openrouter_candidate(candidate) @L3856  _True when a review candidate would dispatch to OpenRouter (never a reviewer)._
- _review_ladder(config, builder_n=None, builder_key=None) @L3878  _The review ladder panel from MODEL_POLICY_FILE, or ``None`` (use existing panel…_
- _truncate_diff(text, limit) @L3941  _Cap a diff at `limit` chars on a LINE boundary, with a marker that tells the_
- _cap_diff_per_file(diff_text, per_file_chars) @L3964  _Cap each file's section of a unified diff independently, on a line boundary._
- _cloud_frontier_fallback(exclude_keys, config) @L3993  _One allowlisted (see _panel_allowlist) candidate on a NON-local provider, not in_
- _reviewer_vote(r, prompt, checkout_path, task_id, repo, head_sha, config, panel_keys=None, panel_candidates=None, allow_fallback=True) @L4018  _Run ONE reviewer turn. Returns (vote_dict|None, failed_name|None)._
- panel_verdict(votes, missing=0) @L4203  _A panel's (average confidence, verdict) from its reviewers' votes._
- diff_details(diff_text) @L4222  _The change as review_fix shows it to reviewers: a headed diff block._
- reviewer_prompt(issue_body, fix_details) @L4227  _The prompt every review-panel reviewer gets: the issue or PR brief, the_
- _build_critique_reviews(votes) @L4286  _The ``critique`` string and structured ``reviews`` list for ``votes``._
- _ladder_result(votes, reviewers, failed_reviewers, verdict, confidence, stage, pass_confidence=None) @L4310  _Build the panel-result dict used by ``review_fix``._
- _run_review_filters(filters, reviewers, review_one, pass_confidence) @L4330  _Run the LM filter seats in order; return (votes, failed, early_result)._
- _run_review_ladder(reviewers, review_one, pass_confidence) @L4362  _Run the review ladder one seat at a time and return review_fix's result._
- _parse_review_followups(critique) @L4425  _The reviewer's non-blocking 'Follow-ups' items from a critique, one per line._
- _followup_title_exists(gh_current, repo_name, title) @L4465  _True when an open issue with this exact title already exists; None when_
- _file_review_followups(gh_current, repo_name, gh_repo, issue, issue_id, critique) @L4479  _File a review's non-blocking 'Follow-ups' as separate GitHub issues._
- _spend_gate_hold_seconds(config) @L4542  _Seconds this review should HOLD while the AI spend gate is shut, else 0._
- _frontier_rework_local(last_failure, used_model_out) @L4570  _True when the coder should be the free/local tier: the last attempt was_
- review_fix(repo_path, issue_body, proposed_fixes, force_cloud=None, task_id=None, builder_n=None, builder_key=None, diff_override=None, repo=None, head_sha=None, progress=None) @L4587  _Run a cross-provider reviewer panel on a proposed fix._
- _failure_summary(last_failure, attempts) @L4889  _One line naming why the run gave up, cause first._
- _confidence_valid(value) @L4916  _True when a reviewer's RAW confidence is a real number in 0..100._
- _norm_confidence(value) @L4931  _Coerce a reviewer's ``confidence`` to the 0.0–1.0 scale every consumer assumes._
- _should_check_already_resolved(last_failure, config) @L4965  _Pure gate (no LLM/network): run the already-resolved verification only for_
- _resolved_gate(result, config) @L4978  _Pure decision: given the verifier's parsed result, decide whether to mark_
- _should_precheck_landed_fix(config) @L5007  _Gate for the landed-fix pre-check (config ``precheck_landed_fix``)._
- _landed_fix_commits(repo_git, issue_num, limit=_LANDED_FIX_MAX_COMMITS) @L5020  _Commits already on this branch whose message references *issue_num*._
- _added_lines(diff_text, limit=40) @L5053  _Substantive added lines of a unified diff (no +++ header, no blank/brace_
- _landed_fix_still_applied(repo_git, commits, min_ratio=0.6) @L5070  _True when the landed commits' added lines are STILL in the working tree._
- _diff_files(diff_text) @L5126  _Paths touched by a unified diff._
- _landed_fix_context(repo_git, commits) @L5132  _Evidence blob for the verifier: what landed, and the diff that landed._
- _already_resolved_verdict(repo_git, issue_body, config, issue_id, landed_context='') @L5149  _Run the verifier and ALWAYS log what came back._
- _resolve_as_already_fixed(issue, issue_id, repo_name, issue_num, verdict, attempts, state, how='') @L5181  _Close *issue* as already fixed and record it as RESOLVED, not failed._
- verify_already_resolved(repo_path, issue_body, config, task_id=None, landed_context='') @L5245  _Ask a model whether the reported problem is ALREADY absent from the current_
- _strip_repo_prefix(repo_root, filepath) @L5329  _Longest trailing part of `filepath` that is an existing file under `repo_root`,…_
- _safe_repo_target(repo_root, filepath, what='apply fix') @L5359  _Resolve *filepath* under *repo_root*, rejecting absolute paths, ``..``_
- _mask_line_values(line) @L5421  _Mask what a source line may hold as a secret: URL userinfo, quoted or backtick …_
- _repo_grep_context(repo_path, identifiers, skip_paths=(), max_chars=6000, per_id=6) @L5429  _Where the issue's code-like identifiers (GET_AGENTS, _KEEPALIVE_CMDS, fooBar) a…_
- _issue_identifiers(issue_body) @L5458  _Pull candidate code identifiers from an issue body (prioritising the_
- _... +38 more top-level defs (use --max-defs)_

### `routes` -- `routes.py`

_LOC~5809 · funcs 191 · classes 1 · methods 0 · lambdas 87 · calls 2489 · fan-in 13 · fan-out 32_

- _model_stage_rows(config, model_options) @L26  _Rows for Settings -> Model policy: one editable pattern list per stage._
- hub_agent_status() @L109  _Current Hub agent connection/approval status + config (for the Settings UI badg…_
- hub_agent_reregister() @L127  _Force re-onboarding: clear the stored session secret and restart the agent._
- _reregister_hub_agent() @L139  _Finish the original local stop/pause/setup workflow under its worker-owned clai…_
- _login_redirect_path(value: str) -> str @L164  _Keep redirects local, rejecting browser-normalized separators and controls._
- login_page(request: Request, next: str='', error: str='') @L174  _Show the login page (or setup, or go straight in if already signed in)._
- login_submit(request: Request) @L191  _Check the login form; on success set the session cookie and redirect._
- logout(request: Request) @L229  _Clear the session cookie and go back to the login page._
- setup_admin_page(request: Request, error: str='') @L238  _First-run account creation. 404s once ANY account exists, so it is a_
- setup_admin_submit(request: Request) @L253  _Create the first admin account from the setup form._
- _sso_error_page(message: str, status: int=400) @L295  _A styled HTML page for an SSO failure (browsers land here mid-redirect,_
- oidc_enabled() @L317  _Cheap probe the login page uses to decide whether to show the Microsoft_
- oidc_login(request: Request) @L327  _Mint PKCE + state + nonce, stash them in a signed cookie, and redirect the_
- oidc_callback(request: Request, code: str='', state: str='', error: str='', error_description: str='') @L353  _Validate the state cookie, exchange the code, verify the id-token, enforce_
- oidc_config_get() @L405  _Return the stored OIDC config (secret redacted) for the Settings UI._
- oidc_groups_list() @L421  _List the tenant's Entra groups (id + displayName) for the allowed-group_
- oidc_config_set(request: Request) @L469  _Persist the operator-editable OIDC config from the Settings UI._
- auth_list_users() @L489  _List the accounts._
- auth_create_user(request: Request) @L496  _Create an account from the JSON body._
- auth_set_password(request: Request) @L515  _Change an account's password._
- auth_delete_user(request: Request) @L542  _Delete an account (but not your own)._
- health_check() @L570  _Heartbeat endpoint for the watchdog service._
- hub_health_check_last() @L576  _Dashboard payload from the last hub health review: findings, filed issues, host_
- health_dashboard_page(request: Request) @L585
- hub_health_check_run() @L590  _Run the hub health review now (ignores the interval) and file issues._
- llm_diag_run(request: Request) @L600  _Dry-run the model picker for every requirement preset and report which_
- _toggle_pause_committed() @L650  _Flip the pause state: commit the flag to disk first, then publish it in memory._
- toggle_pause() @L664  _Pause or resume AppBuilder's automatic work._
- toggle_blackout() @L676  _Turn blackout (triage-only) mode on or off._
- pr_review_override_preview(repo: str, number: int) @L684  _Return the reviewed findings and identity for a human override._
- pr_review_override(request: Request) @L708  _Record an explicit, head-bound human override without merging the PR._
- pr_review_approve(request: Request) @L778  _Human 'Approve' for a pre-reviewed PR (from the PRs Reviewed list). Adds a_
- pr_review_merge(request: Request) @L848  _Human 'Merge to Main' for a reviewed PR — merges it on GitHub now (the_
- pr_review_deny(request: Request) @L888  _Human 'Deny' for a reviewed PR — closes it on GitHub (no merge) + labels it_
- _promotable_repos(cfg) @L976  _(repos, default) — the repos the promotion controls may target._
- promote_repos() @L998  _Repos the promotion buttons can target: everything AppBuilder already_
- promote_branch(request: Request) @L1018  _Dispatch promote.yml for one repo to OPEN a promotion PR._
- pr_review_reprocess(request: Request) @L1173  _Human 'Reprocess' for a reviewed PR — immediately re-runs the full_
- pr_review_acknowledge_local_hold(request: Request) @L1209  _Clear a specific PR hold only after an operator confirms the request stopped._
- pr_review_fix(request: Request) @L1258  _Human 'Fix' for a reviewed PR — the ONLY trigger for this; AppBuilder never_
- dashboard(request: Request) @L1296  _Show the dashboard with recent issues and the sorted PR reviews._
- _mission(config=None) @L1344  _mission_control.build() over the live state and the caches the workers keep_
- mission_control_summary() @L1370  _The dashboard's Mission Control data: KPIs, what needs a person (with why),_
- mission_control_working(request: Request) @L1377  _The Working on now section as an HTML fragment; the dashboard swaps it in every…_
- _duration_str(seconds) @L1383  _Format seconds as "Xh Ym Zs"._
- _current_step(stream) @L1389  _Last non-blank line of a task's streamed reasoning, trimmed for display._
- get_task_details(task_id: str=None) @L1404  _Return one task's full details, or a short summary of every active task._
- get_models() @L1461  _Fetches available models from both configured LLM providers._
- fetch_models_live(request: Request) @L1488  _Fetch available models for a provider._
- scheduler_status() @L1520  _Return the scheduler's current status._
- _hub_connection_diag() @L1526  _Hub-connection + mTLS cert state from the running HubAgentClient (module_
- _endpoint_perf_rows(config) @L1541  _Per-endpoint perf + availability for the Diagnostics providers table and_
- _llm_tps_table() @L1584  _Per-model generation throughput, fastest first._
- _llm_tps_avg(model) @L1611  _Mean tok/s over the recent generations recorded for *model*._
- _system_stats() @L1629  _Live host + process + LLM telemetry for the Diagnostics page. Never raises —_
- module_repo_map_suggest() @L1764  _Suggest module_repo_map entries from the repos already being monitored._
- system_stats() @L1834  _Host/process/LLM telemetry for the Diagnostics → System panel._
- diagnostics() @L1840  _Surfaces running-vs-disk-vs-origin versions, stale-code state, per-provider_
- _request_claude_install() @L1931  _Ask ab-watchdog to install the Claude Code CLI for the service user._
- claude_cli_install() @L1953  _Trigger the Claude Code CLI install (delegated to the privileged watchdog)._
- claude_cli_install_status() @L1966  _Progress of a delegated Claude Code install (written by the watchdog)._
- _claude_bin_rt() @L1976  _Resolved absolute path to the ``claude`` CLI for the subprocess calls below._
- claude_cli_status() @L1999  _Check whether the local claude CLI is installed and authenticated._
- claude_cli_auth_start() @L2037  _Start 'claude auth login' as a background process and capture the OAuth URL._
- claude_cli_auth_poll() @L2189  _Check whether the background auth process has completed._
- claude_cli_auth_submit_code(request: Request) @L2278  _Send an authorization code to the waiting 'claude auth login' process via stdin._
- toggle_model(request: Request) @L2339  _Toggles a model's enabled status in the configuration._
- log_entry(line, module='') @L2374  _Split one "TS - logger - LEVEL - msg" log line for the log viewer._
- group_log_lines(lines) @L2392  _Turn log lines (oldest first) into viewer entries, newest first._
- get_logs(request: Request) @L2414  _Show the last 100 lines of AppBuilder's own log, newest first._
- get_hub_logs_page(request: Request) @L2449  _Show the Hub logs page from the local mirror._
- hub_logs_raw() @L2497  _Return the raw Hub logs (via the authenticated agent) for debugging._
- _log_analysis_window_min() @L2536  _Configured log-analysis window / precompute interval in minutes (Settings →_
- _parse_log_ts(line) @L2547  _Parse the leading 'YYYY-MM-DD HH:MM:SS' of a log line, or None._
- _window_lines_since(lines, minutes, get_text=lambda x: x, newest_first=False) @L2556  _Keep only lines within the last `minutes`. `lines` may be strings or dicts_
- _collect_logs_for_analysis(source, window_minutes=None) @L2586  _Return (title, text) of recent logs for `source` ('self' | 'hub'). With_
- _run_log_analysis(source, window_minutes=None, precomputed=False) @L2623  _Read the current logs and ask AppBuilder's own LLM whether anything is wrong,_
- _log_analysis_busy() @L2660  _True if the system is doing LLM-heavy work (a fix build/review/triage/chat) —_
- log_health_worker() @L2671  _When AppBuilder is idle, pre-compute a health snapshot of the last N minutes of…_
- log_analysis_run(request: Request) @L2713  _Kick off an LLM analysis of the current logs. Body: {"source": "self"|"hub"}._
- log_analysis_status() @L2749  _Current log-analysis state: running flag, the live partial (LLM tokens streamed_
- _fetch_github_repos_sync(token: str) -> list @L2829  _Best-effort list of the configured token's accessible GitHub repos_
- ensure_config_defaults(config) @L2862  _Ensure runtime defaults for config options including PR auto-remediation._
- settings_page(request: Request) @L2925  _Show the settings page with current values and defaults filled in._
- diagnostics_page(request: Request) @L3375  _Diagnostics view — versions, stale-code state, per-provider status, and_
- release_management_page(request: Request) @L3385  _Release Management view — the dev -> qa -> main promotion controls._
- save_settings(request: Request) @L3400  _Save the settings form into the config._
- save_llm_credential(request: Request) @L4161  _Save or update a provider credential in the vault._
- delete_llm_credential(request: Request) @L4184  _Deconfigure a provider: drop its stored credential (api_key + base_url)_
- _copilot_poll_loop(device_code, interval, provider) @L4221  _SERVER-SIDE device-flow poll: after the user authorizes in GitHub, poll for the_
- copilot_device_start() @L4289  _Begin GitHub Copilot OAuth device flow: get a device+user code and kick off a_
- copilot_status() @L4317  _Progress of the in-flight Copilot device-flow auth (polled by the UI)._
- copilot_signout(request: Request) @L4323  _Clear a stored Copilot authorization: drop the credential (GitHub token) + any_
- copilot_models(provider: str='copilot') @L4356  _List models available to this Copilot subscription (for the model dropdown)._
- _public_llm_entry(entry: dict) -> dict @L4382  _Expose endpoint metadata and key presence without returning the stored key._
- _refresh_llm_endpoints() @L4387  _Kick an immediate re-probe of the configured LLM endpoints._
- create_llm_entry(request: Request) @L4406  _Create a new named provider/model entry._
- update_llm_entry(entry_id: str, request: Request) @L4440  _Update an existing named provider/model entry._
- delete_llm_entry(entry_id: str) @L4481  _Delete a named endpoint entry._
- test_llm_entry(entry_id: str) @L4504  _Send ONE real prompt to a single configured entry and report whether it_
- get_llm_config() @L4557  _Return current vault credentials (keys redacted) and entries (keys redacted)._
- get_console_accounts() @L4576  _Get available usernames from vault and current console account selection._
- save_console_accounts(request: Request) @L4596  _Save selected console account usernames and push to LM hub._
- local_llm_setup(request: Request) @L4634  _Kick off the one-click local (CPU-only) LLM setup in the background._
- local_llm_status() @L4664  _Whether a setup is running + the last-run summary + detected core count._
- local_llm_models(base_url: str='') @L4674  _List the models on an ollama endpoint (defaults to the local server)._
- local_llm_pull(request: Request) @L4686  _Pull a model in the background. Body: {model, base_url?}. Poll progress via_
- local_llm_delete(request: Request) @L4707  _Delete a model. Body: {model, base_url?}._
- clear_history() @L4726  _Clears all processed issues and resets success/failure counters._
- **class _IssueActionBusy** @L4731 `(RuntimeError)`
    _Abort a history mutation before writing when one of its issues is claimed._
- _issue_busy_response(issue_ids, *, message=None) @L4735  _Report refused operator work without pretending it was queued or applied._
- _run_issue_action(issue_id, operation, *args, busy_message=None) @L4743  _Own the whole synchronous operator workflow, even if its HTTP await is cancelle…_
- _clear_issue_history(close_on_github) @L4754  _Reserve committed-current rows through clearing and any background dismissals._
- _history_failure(error, external='') @L4816  _Report failed local persistence without concealing completed external actions._
- _close_issue_on_github(issue_id: str) @L4823  _Close one issue on GitHub with the ``ab-dismissed`` label + an_
- _close_issue_on_github_with_retry(issue_id: str) @L4877  _Runs _close_issue_on_github with up to _DISMISS_MAX_RETRIES attempts_
- delete_issue(request: Request) @L4906  _Remove an issue from local history immediately; close it on GitHub in a_
- _delete_issue_and_close(issue_id) @L4928  _Transfer an admitted dismissal's claim through its background retries._
- reevaluate_feature(request: Request) @L4979  _Re-queue a parked feature request for classification on the next_
- dismiss_status(issue_id: str) @L5025  _Polled by the WebUI after a Dismiss click to learn when the background_
- _... +28 more top-level defs (use --max-defs)_

### `tests/test_sandbox_backend` -- `tests/test_sandbox_backend.py`

_LOC~1230 · funcs 147 · classes 1 · methods 1 · lambdas 16 · calls 517 · fan-in 0 · fan-out 0_

- _load() @L54
- **class FakeCompleted** @L82
- fake_subprocess(monkeypatch) @L88  _Replaces the `subprocess` module that the functions import locally._
- test_bwrap_is_preferred_over_docker(fake_subprocess) @L123
- test_docker_used_when_bwrap_absent(fake_subprocess) @L128
- test_no_backend_returns_none(fake_subprocess) @L133
- test_network_available_by_default_to_match_ci() @L140  _A verifier that disagrees with CI about a green commit is worse than none:_
- test_network_can_be_severed() @L147
- test_resolver_bound_only_when_network_enabled() @L152  _/etc/resolv.conf is a symlink into systemd-resolved's runtime dir._
- test_tmpfs_is_explicitly_sized() @L160  _The tmpfs default is half of RAM; on a 1 GB host that is too small for_
- test_usr_is_read_only_and_repo_is_writable() @L168
- test_usrmerge_dirs_are_symlinked_not_bound() @L175
- test_all_namespaces_unshared() @L185
- test_venv_bin_is_prepended_to_path() @L191
- test_path_has_no_venv_when_absent() @L197
- test_command_runs_under_shell_last() @L203
- test_chdir_is_the_repo() @L208
- test_fails_closed_with_no_backend(fake_subprocess, tmp_path) @L215
- test_no_backend_never_executes_the_command(fake_subprocess, tmp_path) @L222
- test_bwrap_backend_invokes_bwrap(fake_subprocess, tmp_path) @L229
- test_bwrap_run_has_a_timeout(fake_subprocess, tmp_path) @L237
- test_install_gets_a_longer_timeout_than_tests(tmp_path) @L243  _A cold multi-component venv downloads far more than a test run executes._
- test_existing_venv_is_placed_on_path(fake_subprocess, tmp_path) @L261
- test_unreadable_cwd_is_an_error_not_a_host_run(fake_subprocess) @L270
- test_sandbox_exception_is_captured(fake_subprocess, tmp_path) @L276
- test_docker_fallback_can_sever_network(fake_subprocess, tmp_path, monkeypatch) @L284
- test_nonroot_docker_refuses_when_network_isolation_requested(fake_subprocess, tmp_path, monkeypatch) @L292  _The privileged helper has no network-isolation argument._
- test_infra_failure_is_distinguished_from_test_failure() @L303
- test_real_test_failure_is_not_infra() @L308  _A test suite exiting 127 on its own must not be excused as infra._
- test_passing_result_is_not_infra() @L314
- test_sandbox_timeout_is_infra_not_a_test_failure() @L318  _A blown wall-clock budget is capacity, not a defect the model can fix._
- test_a_suite_exiting_124_on_its_own_is_not_infra() @L324
- test_timeout_is_reported_with_the_timeout_rc(fake_subprocess, tmp_path) @L329
- test_venv_is_excluded_from_git() @L342
- test_exclude_is_idempotent() @L350
- test_exclude_preserves_existing_entries() @L359
- test_exclude_never_raises_on_a_bad_path() @L371
- _invoke_prepare(tmp_path, files, results=None) @L377  _Runs prepare_environment with a stubbed runner._
- _capture_prepare(tmp_path, files) @L402  _Runs prepare_environment with a stubbed runner, returning (cmd, network)._
- test_install_phase_gets_network(tmp_path) @L407
- test_python_install_builds_a_venv(tmp_path) @L412
- test_pytest_is_always_installed(tmp_path) @L418  _verify_fix runs pytest; a repo that does not pin it must still verify._
- test_component_requirements_are_found_without_a_root_file(tmp_path) @L424  _lm has no root requirements.txt — only per-component ones._
- test_requirement_installs_are_non_fatal(tmp_path) @L432  _A transient index failure must not gate the merge (as in CI)._
- test_pytest_install_is_fatal(tmp_path) @L438  _Unlike the repo's own deps, a missing test runner cannot be tolerated._
- test_venv_and_vendor_dirs_are_not_scanned(tmp_path) @L444
- test_requirement_scan_is_sorted_and_relative(tmp_path) @L452
- test_prepare_excludes_venv_from_git(tmp_path) @L461
- test_node_project_still_uses_npm(tmp_path) @L467
- test_unknown_project_installs_nothing(tmp_path) @L472
- _smoke_repo(tmp_path, with_script=True) @L478  _A Python repo with a CI workflow; with_script simulates the helper clone._
- _run_with(fn_name, results, *args) @L492
- test_prepare_fetches_smoke_helpers_then_runs_its_setup(tmp_path) @L507
- test_failed_smoke_setup_is_infra_not_a_code_defect(tmp_path) @L519
- test_verify_runs_the_smoke_test_first(tmp_path) @L527
- test_a_configured_per_repo_command_wins_over_the_smoke_test(tmp_path) @L535
- test_isolated_verification_disables_network(tmp_path, configured) @L544  _Both the fleet smoke test and configured test command must be isolated._
- test_isolated_verification_rejects_external_qa(tmp_path) @L560  _External QA cannot prove the submitted code stayed off the network._
- test_isolated_verification_rejects_external_qa_repository(tmp_path, monkeypatch) @L568  _An environment-configured QA repository is also an external path._
- test_a_failed_per_repo_run_names_its_failures_on_the_logged_line(tmp_path, monkeypatch) @L576  _The log scanner reads only the ERROR line, so the failures must be on it (ab#54…_
- test_a_failed_smoke_run_names_its_failures_on_the_logged_line(tmp_path, monkeypatch) @L595
- test_smoke_failure_is_fed_back_as_a_test_failure(tmp_path) @L606
- test_smoke_setup_problem_is_infra(tmp_path) @L614
- test_without_the_smoke_script_verify_uses_the_detected_command(tmp_path) @L621
- _git_repo(tmp_path) @L632
- test_test_artifacts_are_reverted(tmp_path) @L643  _lm's agent tests rewrite pxmx_agent_cache.json during the run._
- test_the_fix_itself_is_never_reverted(tmp_path) @L652  _Only paths clean BEFORE verification may be reverted._
- test_untracked_artifacts_are_removed(tmp_path) @L663
- test_new_untracked_files_from_the_fix_survive(tmp_path) @L674  _A fix that ADDS a file must keep it._
- test_unreadable_state_is_a_no_op(tmp_path) @L683
- test_worktree_state_on_a_non_repo_is_none(tmp_path) @L690
- test_clearenv_is_set(tmp_path) @L699  _Without --clearenv the jail inherits GITHUB_TOKEN and the LLM keys._
- test_clearenv_precedes_every_setenv(tmp_path) @L705  _bwrap applies options in argv order, so a --clearenv after a --setenv_
- test_service_environment_does_not_reach_the_sandbox(monkeypatch, tmp_path) @L713
- test_etc_is_not_bound_wholesale(tmp_path) @L723  _/etc holds /etc/ab/config.json (GITHUB_TOKEN + hub secrets), /etc/shadow_
- test_ab_config_is_never_exposed(tmp_path) @L733  _/etc/ab/config.json is the single highest-value secret on the host._
- test_host_credential_files_are_not_allowlisted(tmp_path) @L741
- test_etc_allowlist_keeps_name_and_tls_resolution(tmp_path) @L747  _Dropping these would break DNS or TLS inside the jail, which looks like_
- test_allowlisted_etc_entries_use_ro_bind_try(tmp_path) @L756  _An entry absent on a given host must not abort the whole jail._
- test_installed_but_unusable_bwrap_falls_back_to_docker(fake_subprocess) @L766  _bwrap --version succeeding proves only that the binary exists; a host_
- test_unusable_bwrap_with_no_docker_is_no_backend(fake_subprocess) @L773
- test_bwrap_usable_probe_actually_starts_a_jail(fake_subprocess) @L778
- _symlinks(argv) @L785
- test_probe_builds_the_same_rootfs_as_the_real_jail(fake_subprocess, tmp_path) @L789  _The probe must not be able to fail for a reason the real jail would not._
- test_probe_provides_a_dynamic_loader(fake_subprocess) @L805
- test_bwrap_startup_failure_is_infra_not_a_test_failure(fake_subprocess, tmp_path) @L813  _bwrap exits non-zero with a `bwrap:` diagnostic when it cannot build the_
- test_real_test_failure_is_not_mistaken_for_a_bwrap_startup_failure(fake_subprocess, tmp_path) @L826
- test_docker_timeout_is_infra_like_the_bwrap_path(fake_subprocess, tmp_path, monkeypatch) @L839  _The Docker fallback used to swallow TimeoutExpired in its generic_
- test_infra_predicate_matches_the_prefix() @L857
- test_infra_predicate_rejects_ordinary_test_output() @L862
- test_prepare_reports_infra_failure_without_raising(tmp_path) @L868  _Raising would land in each caller's broad `except Exception`, which_
- test_failed_venv_or_pytest_install_is_infra(tmp_path) @L878  _The chain is &&-joined and ends with the pytest install, so a non-zero_
- test_optional_bootstrap_failure_is_not_fatal(tmp_path) @L887  _Many fleet repos have a Makefile with no `install` target (make exits_
- test_optional_bootstrap_still_reports_a_broken_sandbox(tmp_path) @L895
- test_successful_prepare_returns_none(tmp_path) @L902
- test_repo_with_no_dependency_file_returns_none(tmp_path) @L907
- _state_from(records, tmp_path, monkeypatch) @L914
- test_worktree_state_handles_paths_with_spaces(tmp_path, monkeypatch) @L921  _Default porcelain QUOTES such a path; -z never does, so a quoted name_
- test_worktree_state_handles_renames(tmp_path, monkeypatch) @L928  _A rename emits TWO -z records; consuming only the first would treat the_
- test_worktree_state_uses_z(tmp_path, monkeypatch) @L936
- _spoke(tmp_path, body='from core.src.base_spoke import BaseSpoke\n') @L955
- test_spoke_importing_base_spoke_needs_core(tmp_path) @L961
- test_bare_base_spoke_import_is_detected(tmp_path) @L965
- test_repo_that_owns_base_spoke_does_not_need_a_checkout(tmp_path) @L969  _lm itself contains core/src/base_spoke.py; cloning lm into lm would be_
- test_already_provisioned_repo_is_not_recloned(tmp_path) @L978
- test_standalone_repo_does_not_need_core(tmp_path) @L984
- test_prepare_checks_out_lm_core_for_a_spoke(tmp_path) @L989
- test_failed_core_checkout_is_infra_not_a_code_defect(tmp_path) @L998
- test_non_spoke_repo_skips_the_checkout(tmp_path) @L1005
- test_core_checkout_is_on_pythonpath(tmp_path) @L1011  _Checking lm out is useless unless the test run can import it; its CI_
- test_pythonpath_is_wired_through_the_real_entry_point(fake_subprocess, tmp_path) @L1024
- test_no_pythonpath_when_there_is_no_core_checkout(fake_subprocess, tmp_path) @L1032
- test_core_checkout_is_excluded_from_commits(tmp_path) @L1038  _The fixer stages with `git add -A`; a whole lm checkout riding into the_
- test_core_checkout_requirements_are_not_installed(tmp_path) @L1048  __lm is a dependency checkout, not part of the repo under test._
- _reset_bwrap_cache() @L1059  _The proven-usable flag is module state; isolate it between tests._
- _probe_calls(calls) @L1066
- test_probe_runs_once_not_on_every_sandbox_call(fake_subprocess, tmp_path) @L1070  _run_sandboxed_command selects a backend every time; re-probing on each_
- test_a_transient_probe_failure_does_not_stick(fake_subprocess, tmp_path) @L1079  _A timeout on a loaded 1 vCPU host must not permanently disable the_
- test_probe_timeout_is_not_a_permanent_verdict(fake_subprocess, tmp_path) @L1095
- fake_proc_status(monkeypatch) @L1126  _Serve a chosen /proc/self/status; other opens are untouched._
- _... +11 more top-level defs (use --max-defs)_

### `llm_client` -- `llm_client.py`

_LOC~4404 · funcs 112 · classes 6 · methods 1 · lambdas 0 · calls 1304 · fan-in 25 · fan-out 14_

- _chat_defaults() @L98  _Lazily resolve CHAT_CONFIG_DEFAULTS. llm_client is imported *before*_
- _normalize_lmstudio_url(base_url) @L110  _Normalize an LM Studio base URL to a full ``http://<host>:<port>/v1`` form._
- _is_lmstudio(provider) @L152  _True for any LM Studio provider (``lmstudio``, ``lmstudio2``, ...)._
- _is_ollama(provider) @L165  _True for any Ollama provider (``ollama``, ``ollama2``, ...)._
- _is_ollama_cloud(provider) @L190  _True for the hosted Ollama Cloud provider slot._
- _ollama_base_url(provider, base_url) @L203  _Resolve the endpoint for an Ollama slot: an explicit per-entry ``base_url``_
- claude_bin(config=None) @L232  _Resolve the ``claude`` executable, or None when it genuinely isn't installed._
- claude_bin_or_raise(config=None) @L260  _``claude_bin`` but raising the operator-facing error when unresolved._
- _is_copilot(provider) @L274  _True for any GitHub Copilot provider (``copilot``, ``copilot2``, …)._
- _copilot_headers(bearer) @L280  _Headers the Copilot API requires (it rejects requests without the editor +_
- **class CopilotTokenRateLimited** @L294 `(Exception)`
    _The Copilot token exchange answered 429: the account is alive but throttled._
- _copilot_api_token(gh_token) @L298  _Exchange the stored GitHub OAuth token for a short-lived Copilot API token,_
- _is_lm_pool(provider) @L336  _True for the LM worker-pool provider (``lm_pool``)._
- _provider_is_nokey(provider) @L344  _True when ``provider`` authenticates without an API key: claude_cli (session_
- _provider_configured(provider, key, model) @L357  _A provider is usable when it has a model, and either an API key or is a no-key_
- _record_provider_result(n, status, reason='') @L366  _Record the last failover outcome for provider slot n._
- _find_claude_cli_slot(config) @L384  _Return the first usable claude_cli slot (1-4), or None._
- _live_models(provider, api_key, base_url) @L428  _Model names this provider/account can actually serve, or None if unknown._
- _routed_model_dead(provider, model) -> bool @L470  _True if this (provider, model) has already returned 404 when routed to._
- _mark_routed_model_dead(provider, model) -> None @L479  _Remember that this (provider, model) returned 404._
- _get_provider_config(n, config) @L488  _Return (provider, api_key, model, base_url) for slot n._
- _get_provider_rpm(n, config) @L523  _Return RPM cap for slot n, from vault entry or legacy LLM_RPM_N key._
- _parse_retry_after(retry_after_header, backoff_base, backoff_max, attempt) @L535  _Parse a Retry-After header into a wait time in seconds._
- _gemini_type(v) @L577  _Collapse a JSON-Schema `type` to what Gemini accepts: a single string._
- _sanitize_gemini_schema(node) @L591  _Return a copy of a JSON-Schema node keeping only Gemini-accepted fields._
- _tool_spec(t) @L627  _Normalize one tool entry to its flat {name, description, parameters} spec._
- _tools_to_openai(tools) @L644  _Convert either tool-schema shape (see _tool_spec) to OpenAI function-calling fo…_
- _tools_to_anthropic(tools) @L655  _Convert either tool-schema shape (see _tool_spec) to Anthropic tool format._
- _tools_to_responses(tools) @L665  _Convert either tool-schema shape (see _tool_spec) to Responses API format._
- _responses_tool_calls(data) @L681  _Tool calls from a Responses API body, in this codebase's internal shape._
- _to_openai_messages(messages) @L709  _Adapt internal messages for the OpenAI API (normalises tool roles and tool_call…_
- _to_anthropic_messages(messages) @L742  _Convert internal messages to Anthropic format. Returns (system_str, messages_li…_
- _to_google_contents(messages) @L805  _Convert internal messages to Google Gemini contents format. Returns (system_tex…_
- validate_llm_config_on_startup() @L845  _Validates that at least one LLM provider is fully configured._
- **class LLMCreditExhausted** @L877 `(Exception)`
    _Raised immediately (no retry) when a provider signals billing/credit exhaustion._
- **class LlmHumanEscalationNeeded** @L888 `(Exception)`
    _Raised by _call_llm_with_requirements instead of silently falling to the_
- _is_credit_exhaustion(status_code, body_text, provider) @L910  _Return True if the HTTP error indicates billing/quota exhaustion, not just rate…_
- openrouter_free_first_enabled(config) @L995  _True unless the operator explicitly disabled OpenRouter :free-first routing._
- _openrouter_free_max_attempts(config) @L1000  _Maximum OpenRouter :free candidates tried per call before falling back to LM wo…_
- _is_openrouter_account_402(ce) @L1008  _True when an OpenRouter LLMCreditExhausted signals an account-wide HTTP 402._
- _is_openrouter_free_model(provider, model, caps=None) @L1019  _True when (provider, model) is an OpenRouter free-tier model._
- _openrouter_free_cooldown_s(err_str='') @L1029  _Short bounded cooldown for an exhausted OpenRouter :free model (Retry-After or …_
- _provider_credit_cb_trip(n, reason, duration_s=None, cause='credit', provider=None) @L1042  _Put slot n into cooldown (credit exhaustion or a rate-limit storm), unless the …_
- _provider_credit_cb_remaining(n, provider=None) @L1083  _Seconds remaining on credit/rate-limit cooldown for provider n (0 if clear)._
- _provider_credit_cb_snapshot() @L1108  _Cooldown state for every slot, for the dashboard._
- _any_provider_available(config) @L1129  _Return (available: bool, soonest_free_s: float)._
- _llm_cb_wait(provider=None) @L1208  _Honour the global cooldown — but ONLY for the provider that caused it._
- _llm_cb_trip(wait_time, reason='429', kind='rate_limit', provider=None) @L1248  _Trip the global breaker. ``kind`` is 'rate_limit' (provider said 429/5xx) or_
- _llm_cb_reset() @L1290  _Clear the consecutive failure counters after a successful request._
- _llm_cb_snapshot() @L1305  _Current state of the global breaker, for the dashboard._
- _get_category_semaphore(pool_name) @L1336  _Get (or create) the concurrency semaphore for a pool, sized from LLM_MAX_CONCUR…_
- _reset_llm_semaphore() @L1354  _Drop every cached per-category concurrency semaphore so each is rebuilt_
- _redact_secrets(text, headers=None) @L1371  _Remove request credentials from a provider error body._
- _llm_retry_post(endpoint, payload, headers, config, stream=False, provider='openai') @L1388  _POST to endpoint with retry/backoff. Returns the response object on success._
- _response_format_from_schema(json_schema) @L1555  _Translate a JSON-Schema dict into an OpenAI-compatible ``response_format``._
- _is_uninformative_4xx_body(body) @L1609  _True when a 4xx body tells us nothing we can attribute the failure to._
- _post_maybe_structured(endpoint, payload, headers, config, stream, provider, json_schema) @L1640  _POST via _llm_retry_post, asking for schema-constrained output when a_
- _request_openai(model, api_key, base_url, messages, tools, effective_stream, task_id, config, provider_name='openai', extra_headers=None, usage_out=None, json_schema=None) @L1699  _Call an OpenAI-compatible endpoint. Returns text string or tool-call dict._
- _usage_from_openai_json(data, usage_out) @L1798  _Shared by _request_openai and _request_copilot (identical response_
- _request_anthropic(model, api_key, base_url, messages, tools, effective_stream, task_id, config, usage_out=None) @L1820  _Call the Anthropic Messages API. Returns text string or tool-call dict._
- _request_google(model, api_key, base_url, messages, tools, effective_stream, task_id, config, usage_out=None) @L1939  _Call the Google Gemini API. Returns text string or tool-call dict._
- _record_ollama_tps(model, payload) @L2008  _Record one generation's tokens/sec from an Ollama response._
- _usage_from_ollama_payload(payload, usage_out) @L2059  _Shared by both _request_ollama return paths. Ollama's eval_count_
- _request_ollama(model, api_key, base_url, messages, tools, effective_stream, task_id, config, provider='ollama', usage_out=None) @L2085  _Call an Ollama-compatible API (local or Ollama Cloud). Uses /api/chat natively._
- _request_claude_cli(model, messages, task_id, config, repo_checkout_path=None, json_schema=None, enable_native_tools=False, search_model=None, profile='readonly', extra_add_dirs=None, usage_out=None) @L2200  _Call the local `claude` CLI in non-interactive print mode._
- _copilot_model_endpoints(bearer, model) @L2386  _Endpoints `model` supports, or None when the catalogue can't be read._
- _copilot_wants_responses_api(bearer, model) @L2419  _True only when the catalogue positively says chat/completions is gone and_
- _to_responses_input(messages) @L2429  _Adapt internal messages to the Responses API. Returns (instructions, items)._
- _responses_output_text(data) @L2497  _Assistant text from a Responses API body._
- _usage_from_responses_json(data, usage_out) @L2522  _Responses spells the usage counters differently from chat/completions_
- _request_copilot_responses(model, bearer, base, messages, config, usage_out=None, json_schema=None, tools=None) @L2543  _Call the Copilot Responses API for models that no longer serve chat/completions._
- _request_copilot(model, api_key, base_url, messages, tools, effective_stream, task_id, config, usage_out=None, json_schema=None) @L2591  _Call the GitHub Copilot chat API (OpenAI-compatible). api_key is the stored Git…_
- _call_provider(provider, model, api_key, base_url, messages, tools, effective_stream, task_id, config, repo_checkout_path=None, json_schema=None, enable_native_tools=False, search_model=None, profile='readonly', extra_add_dirs=None, usage_out=None) @L2691  _Dispatch to the correct provider implementation._
- _get_llm_perf_store() @L2777  _Load the perf store once, thread-safely._
- get_llm_perf_snapshot() @L2787  _{ModelKey: {"n", "tps", "latency_ms"}} — the read side model_selection's_
- _model_key(provider, base_url, model) @L2793  _Normalized (provider, base_url, model) key for health and perf tracking._
- _is_unsupported_model_error(err_str) @L2853  _True when the provider blamed the model itself, not the request._
- _record_llm_success(key) @L2860  _Reset an entry's health after a successful call._
- _record_llm_failure(key, exc) @L2868  _Record a failed call and set a cooldown when warranted._
- _entry_is_unhealthy(key) @L2897  _The single source of truth for "unhealthy" — shared by_
- get_llm_entry_health(provider, base_url, model) @L2930  _Public accessor for the Settings UI. Returns_
- _call_provider_wrapper(provider, model, api_key, base_url, messages, tools, effective_stream, task_id, config, usage_out, **kwargs) @L2948  _Wrapper function for threading-based timeout in Python 3.9 compatibility._
- _call_provider_timed(provider, model, api_key, base_url, messages, tools, effective_stream, task_id, config, **kwargs) @L2968  _Wraps _call_provider with wire-latency timing + usage capture, then_
- _endpoint_key(provider, base_url) @L3092  _Normalized (provider, base_url) key for account-wide cooldowns._
- _cb_trip(cb_dict, cb_key, reason, duration_s, cause, provider) @L3109  _Start a credit or rate-limit cooldown for a key and log it._
- _cb_remaining(cb_dict, cb_key) @L3129  _Seconds left on a key's cooldown, or 0._
- _model_lock(key) @L3143  _Lazily-created per-ModelKey lock — layer 3 of the plan's 3-layer_
- _iter_configured_endpoints(config) @L3158  _Every endpoint AppBuilder knows about, read LIVE on every call (never_
- _min_capability_rank(config) @L3215  _The configured capability floor, or 0 (off) when unset or invalid._
- _apply_capability_floor(candidates, config) @L3229  _Filters an _enumerate_candidates() list down to only those meeting the_
- _enumerate_candidates(config) @L3253  _Every USABLE endpoint as plain dicts for model_selection.select_model_
- _configured_entries(config) @L3302  _Endpoint configuration status, before cooldown or capability filtering._
- _is_tool_unsupported_400(err_str) @L3321  _True when `err_str` looks like a 400 caused by the tools payload._
- _try_candidate(candidate, messages, tools, effective_stream, task_id, config, **kwargs) @L3335  _The requirements= path's per-candidate attempt. Covers credit_
- _call_llm_with_requirements(reqs, prompt, system_prompt, messages, tools, stream, task_id, config, repo_checkout_path=None, json_schema=None, enable_native_tools=False, search_model=None, profile='readonly', extra_add_dirs=None, batch_kind=None, batch_context=None, used_model_out=None) @L3425  _call_llm's requirements= branch. select_model() ranks every candidate;_
- _fit_lm_prompt(prompt) @L3672  _Keep a prompt within the hub's size limit by dropping its middle (head and tail…_
- _lm_hub_request(task, prompt=None, response_format=None, request_scope=None, *, task_id=None, on_progress=None, chat=None) @L3685  _Send one LLM_COMPLETE job, distinguishing no hub from an unknown dispatch outco…_
- _lm_chat_messages(messages) @L3775  _Normalize internal messages to the hub's strict chat contract._
- _request_lm_pool(model, messages, *, task_id=None, tools=None) @L3832  _Run a chat on the LM worker pool; ``model`` is the pool task._
- **class LmPoolUnavailable** @L3886 `(Exception)`
    _The LM pool could not run a pool-only task; AB must not fall back to cloud._
- **class LmPoolDispatchUnknown** @L3890 `(LmPoolUnavailable)`
    _A dispatched local request may still be running and must not be replayed automa…_
- **class LmPoolDeferred** @L3894 `(LmPoolUnavailable)`
    _No eligible local capacity was available; the caller can queue this work._
- lm_pool_only(config) @L3898  _True (the default) when LM-routed tasks must run on the pool and never fall to …_
- _lm_try(target, prompt, response_format=None, request_scope=None, *, task_id=None) @L3903  _One hub attempt: (text, code); text is None on any miss._
- lm_complete(lm_task, prompt, system_prompt, config, defer_local=False, *, response_format=None, repo_checkout_path=None, profile='readonly', checkpoint=None, resume_state=None, request_scope=None, task_id=None) @L3929  _Run a local job, optionally using guarded checkout tools._
- _openrouter_free_sort_key(candidate) @L4003  _Order OpenRouter :free candidates: Nemotron first (highest capability rank),_
- openrouter_free_candidates(config, exclude_models=(), requirements=None) @L4018  _Return available OpenRouter free-tier candidates ordered Nemotron-first._
- try_openrouter_free(prompt, system_prompt, config, *, messages=None, tools=None, task_id=None, used_model_out=None, exclude_models=(), requirements=None, repo_checkout_path=None, enable_native_tools=False, profile='readonly', json_schema=None, stream=False) @L4048  _Try OpenRouter :free (Nemotron-first), rotating on exhaustion/429 until_
- call_llm(prompt, system_prompt='You are a helpful AI assistant.', task_id=None, messages=None, tools=None, stream=None, repo_checkout_path=None, json_schema=None, enable_native_tools=False, search_model=None, profile='readonly', extra_add_dirs=None, requirements=None, batch_kind=None, batch_context=None, used_model_out=None, config=None, lm_task=None, defer_local=False) @L4099  _Generic LLM caller. Routing is capability/cost-aware: the required_
- is_llm_cooldown_error(e) -> bool @L4166  _True if this exception is the 'every LLM provider is cooling down / rate-_
- is_llm_auth_error(e) -> bool @L4184  _True when an LLM call failed on CREDENTIALS or PERMISSIONS -- a provider_
- analyze_logs(log_text, title='logs', task_id=None, requirements=None) @L4221  _Ask the configured LLM whether anything is wrong in `log_text`, what it means,_
- parse_log_verdict(text) @L4270  _Split an analyze_logs result into (verdict, cleaned_text). verdict is one of_
- _diag_reqs(kwargs, overrides=None) @L4308  _Build an LlmRequirements from a preset's kwargs, applying any UI_
- llm_diag(preset=None, overrides=None, config=None) @L4337  _Dry-run the model picker for one or every requirement preset and report_

### `tests/test_review_ladder` -- `tests/test_review_ladder.py`

_LOC~1917 · funcs 137 · classes 2 · methods 4 · lambdas 247 · calls 777 · fan-in 0 · fan-out 8_

- **class _NoLog** @L38
    _Silent logger stub._
- _load(enumerate_fn, policy_data) @L44  _Extract ladder helpers into a namespace with a fake enumerator and policy._
- _cand(model, available=True) @L87  _Create a fake candidate dict._
- ns(tmp_path, monkeypatch) @L106  _Namespace with the review policy and standard candidates._
- _seats() @L121  _One cheap filter seat followed by the frontier seat._
- _runner(answers) @L127  _A fake review_one that answers per seat name and records who was asked._
- test_filter_reject_skips_frontier(ns) @L138  _A filter Reject ends the panel; the frontier model is never called._
- test_frontier_below_threshold_rejects(ns) @L146  _A filter Approve at 0.99 cannot pass; a frontier Approve at 0.85 is a Reject._
- test_frontier_approve_passes(ns) @L157  _A frontier Approve at 0.92 passes with the frontier's own confidence._
- test_failed_filter_queues_before_frontier(ns) @L167  _A filter that gives no vote queues for retry; the frontier is never paid for._
- test_escalated_filter_queues_before_frontier(ns, verdict) @L179  _A filter seat answered by an escalated model is no valid local vote: queue, no …_
- test_frontier_without_own_verdict_falls_back_to_filters(ns, frontier_answer) @L194  _No frontier vote (or an escalated answer) with the filters at/above the bar:_
- test_frontier_without_own_verdict_queues_when_filters_below_bar(ns, frontier_answer) @L212  _Filters below the bar cannot carry the fix: a missing frontier verdict still qu…_
- test_knob_off_returns_none(ns, monkeypatch) @L225  _REVIEW_MODEL_LADDER=False -> _review_ladder returns None._
- test_frontier_claude_builder(ns, monkeypatch) @L235  _Builder contains 'claude' -> use anthropic_author (gpt-5.6-sol)._
- test_frontier_other_builder(ns, monkeypatch) @L244  _Builder NOT containing 'claude' -> use other_author (claude-opus-5.5)._
- test_frontier_not_available(ns, monkeypatch, tmp_path) @L256  _When no candidate matches the frontier model, _review_ladder returns None._
- test_review_policy_returns_dict(ns, monkeypatch) @L286  __review_policy returns the review dict from the policy file._
- test_resolve_builder(ns, monkeypatch) @L297  __resolve_builder returns (excluded_set, builder_model)._
- test_pass_confidence_never_below_floor(ns, tmp_path, monkeypatch, value, expected) @L308  _A policy pass_confidence below 0.90 is raised to 0.90; a malformed one disables…_
- test_frontier_unusable_falls_back_to_panel(tmp_path, monkeypatch, builder, cands) @L326  _The builder never reviews itself and the other vendor is never swapped in._
- test_pr_fix_names_its_builder_to_the_ladder(ns, builder, frontier) @L341  _fix_one_pr passes the fix's model key, so the other vendor reviews it._
- test_lm_passes_are_the_only_filter_seats(ns) @L350  _Qwen then DeepSeek are the only filters: the policy's cheap cloud ladder ids ar…_
- test_nonlocal_cheap_filters_and_openrouter_never_become_seats_or_frontier(tmp_path, monkeypatch) @L359  _OpenRouter :free and nonlocal cheap models are not filters; an OpenRouter front…_
- test_lm_filter_reject_never_reaches_the_frontier(ns) @L381  _A Qwen Reject goes back to the coder without paying for DeepSeek or the frontie…_
- test_frontier_findings_go_to_the_local_coder_first(ns) @L391  _A frontier reject sends the findings to the local coder once; a filter_
- test_issue_retry_remembers_frontier_builder(monkeypatch, provider, expected) @L408  _Frontier feedback goes to the local coder only when a cloud coder wrote the fix._
- test_apply_ai_fix_tries_lm_before_the_cloud_when_local_first() @L461  _apply_ai_fix asks lm_complete('fix') first only when local_first is set._
- test_settings_override_the_policy_frontier_and_bar(ns) @L471  _Settings values replace the policy file's; blanks keep it; the bar never drops …_
- test_fallback_review_uses_local_filter_without_counting_its_vote(monkeypatch, local_vote, cloud_vote, expected, calls) @L491  _A local filter can reject, but cannot influence the fallback panel's decision._
- test_fallback_without_frontier_does_not_run_local_as_a_panel(monkeypatch) @L535  _A local approval cannot fill an absent allowlisted panel._
- test_custom_local_review_mapping_reaches_hub(monkeypatch) @L548  _A configured review task is sent to the hub without remapping it._
- test_ladder_disabled_does_not_add_local_filters(monkeypatch) @L563  _The ladder switch does not bypass the LM seats: both run before the cloud revie…_
- test_local_review_control_signal_stops_before_frontier(monkeypatch, error, status) @L590
- test_reviewer_does_not_retry_local_control_signal(monkeypatch, error) @L613
- test_unconfigured_local_review_filter_fails_before_cloud(monkeypatch) @L631
- test_unconfigured_local_triage_and_file_selection_fail_open(monkeypatch, tmp_path) @L658
- test_feature_guardrails_do_not_treat_local_wait_as_rejection(monkeypatch, status) @L676
- test_issue_capacity_wait_preserves_fix_and_resumes_review(monkeypatch) @L694
- test_issue_triage_local_signal_is_persisted_without_a_fix_attempt(monkeypatch, error, status, expected_retries) @L783
- test_interrupted_issue_run_is_held_without_redispatch(monkeypatch) @L811
- **class _HoldLog** @L833
    _Records warnings so tests can check each notification failure is logged._
- _hold_issue(**overrides) @L845  _A fake GitHub issue that records labels and comments._
- _run_issue_with_fake_pool(monkeypatch, records, issue, apply_fn=None, review=None, config=None, parse=None, reset=None, preserve_cloud_attempts=False) @L857  _Drive process_single_issue through clone, fix, review and persistence stubs._
- test_issue_partial_fix_retries_without_review(monkeypatch) @L906  _A partially applied fix is rejected before the review panel is called._
- test_issue_invalid_json_retry_receives_safe_decoder_location(monkeypatch) @L932  _A malformed response gives the next attempt a useful parser location._
- test_issue_partial_fix_stops_if_reset_fails(monkeypatch) @L956  _A dirty checkout must not be used for another attempt._
- test_issue_free_only_loop_terminates_cleanly(monkeypatch) @L979  _End-to-end issue fix loop stops cleanly when every attempt is answered by a fre…_
- test_issue_persists_cloud_attempts_across_scans_and_derives_provider_from_key(monkeypatch) @L1007  _Automatic rescans honor saved cloud_attempts; key fallback preserves free provi…_
- test_plain_pool_failure_does_not_authorize_cloud(monkeypatch, code) @L1090
- test_issue_cloud_coding_requires_two_completed_stagnant_failures(monkeypatch) @L1109  _The actual issue loop authorizes cloud from review evidence, not its final-atte…_
- test_capacity_and_unknown_dispatch_are_retried_not_frozen(monkeypatch, error, status, notified) @L1133  _A pool signal during fix generation routes the issue to a retryable_
- test_dispatch_retry_budget_exhaustion_escalates_to_human(monkeypatch, error, status, notified) @L1160  _Once an unknown dispatch's bounded retry budget is spent the issue is_
- test_dispatch_retry_boundary_stays_retryable_at_the_budget(monkeypatch) @L1187  _Budget=5 means five retries: the attempt landing exactly on the budget_
- test_reconcilable_unknown_dispatch_does_not_spend_the_budget(monkeypatch) @L1205  _An unknown outcome that local_requests still tracks is reconcilable: it_
- test_bare_pool_unavailable_during_triage_is_retried_not_frozen(monkeypatch) @L1227  _A bare LmPoolUnavailable raised outside the coding loop (here: the_
- test_bare_pool_unavailable_from_review_stays_retryable(monkeypatch) @L1258  _A review-stage local_unavailable signal (a bare LmPoolUnavailable) is_
- test_interrupted_run_hold_is_notified_after_persist(monkeypatch) @L1285
- test_human_hold_notification_logs_each_failure_without_leaking(monkeypatch) @L1308
- test_human_hold_comment_is_fixed_text_and_actionable(monkeypatch) @L1331
- test_human_hold_label_creation_does_not_log_secrets(monkeypatch) @L1351
- test_real_fix_path_does_not_spend_cloud_on_pool_misses(monkeypatch, code) @L1370  _The real generation loop never treats pool transport/config failures as stagnat…_
- test_verifier_file_identification_propagates_pool_signal(monkeypatch, tmp_path, error) @L1403  _A pool signal from file identification is not a 'not resolved' verdict: it prop…_
- test_verifier_call_llm_propagates_pool_signal(monkeypatch, tmp_path, error) @L1418  _The verifier's call_llm may be an uncertain dispatch; it must not fail open to …_
- test_verifier_ordinary_failure_still_fails_open(monkeypatch, tmp_path) @L1438  _An ordinary provider error still returns no verdict, so the normal path continu…_
- test_landed_fix_precheck_signal_holds_without_fix_generation(monkeypatch, tmp_path, error, status) @L1459  _A pool signal inside the landed-fix pre-check reaches the outer handler and rou…_
- _stub_review_fix(monkeypatch, config, ladder, seen, behaviours) @L1511  _Wire fix_engine.review_fix to a fake panel; ``behaviours`` maps model -> vote/e…_
- test_both_lm_seats_run_before_the_cloud_reviewer(monkeypatch, ladder) @L1540  _Ladder or fallback, Qwen then DeepSeek vote before the frontier, which still de…_
- test_first_lm_seat_no_verdict_or_reject_never_calls_cloud(monkeypatch, ladder, first, expected_seen, status) @L1555  _No verdict queues with an explicit reason; a Reject returns its critique; neith…_
- test_second_lm_seat_failure_never_calls_cloud(monkeypatch, ladder) @L1569  _Every preceding LM seat needs a valid vote: a DeepSeek failure blocks the cloud…_
- test_lm_busy_unknown_unavailable_keep_their_status_without_cloud(monkeypatch, ladder, error, status) @L1584  _Busy, unknown-dispatch and unavailable pool signals keep distinct statuses and …_
- test_missing_lm_review_mapping_blocks_without_cloud(monkeypatch, ladder, mapping) @L1596  _No mapped review/review_deep task: local_unavailable, never a cloud approval._
- _real_vote_review_fix(monkeypatch, ladder, local_reply) @L1605  _review_fix wired to the REAL _reviewer_vote; the first LM seat replies ``local_…_
- test_invalid_local_confidence_queues_before_cloud(monkeypatch, ladder, confidence, verdict) @L1634  _A local filter with a missing/non-numeric/NaN/infinite/out-of-range confidence …_
- test_valid_local_approve_confidence_still_reaches_cloud(monkeypatch, ladder, confidence) @L1645  _Zero, fractional, percent-style and numeric-string confidences stay accepted._
- test_valid_local_reject_with_zero_confidence_is_a_reject(monkeypatch, ladder) @L1654  _A well-formed Reject (even at confidence 0) still ends the pass with its critiq…_
- test_invalid_local_confidence_keeps_pool_exception_statuses(monkeypatch, ladder) @L1664  _The confidence check must not swallow a distinct LM pool signal raised by the r…_
- test_frontier_below_bar_still_rejects_after_lm_approval(monkeypatch) @L1679  _LM approvals never lower the frontier bar: a 0.85 cloud Approve is a Reject._
- test_reviewer_vote_never_escalates_to_openrouter(monkeypatch) @L1688  _A failed review call retries on a non-OpenRouter cloud model, or the same seat._
- test_openai_compatible_openrouter_url_is_classified(ns, url) @L1730  _provider=openai with an OpenRouter base_url is OpenRouter; the host match is ca…_
- test_non_openrouter_url_is_not_classified(ns, url) @L1737  _Suffix spoofs, path mentions and ordinary endpoints are not OpenRouter._
- test_ladder_frontier_skips_openai_compatible_openrouter(tmp_path, monkeypatch, url, expected) @L1744  _The frontier is never an OpenAI-compatible OpenRouter endpoint; a normal OpenAI…_
- test_retry_escalation_skips_openai_compatible_openrouter(monkeypatch, url, retried_on) @L1759  _A failed local review escalates only to a non-OpenRouter cloud model (control: …_
- test_review_filter_override_is_gone_from_ui_config_and_save() @L1790  _The obsolete REVIEW_LADDER_MODELS field is not rendered, defaulted or saved; th…_
- test_spend_gate_hold_seconds(monkeypatch) @L1807  _Hold seconds only when the gate is closed AND a reviewer-eligible candidate is …_
- test_review_fix_holds_when_spend_gate_closed(monkeypatch) @L1838  _The panel's only reviewer-eligible candidate is gate-blocked: HOLD, not queue._
- test_spend_gate_hold_parks_and_resumes_the_fix(monkeypatch) @L1856  _A held review parks the fix as awaiting_spend_gate; when the gate reopens the_

### `tests/test_pr_panel_receipts` -- `tests/test_pr_panel_receipts.py`

_LOC~1318 · funcs 75 · classes 9 · methods 20 · lambdas 26 · calls 758 · fan-in 0 · fan-out 8_

- **class FakePR** @L27
    _The few PR attributes the review helpers read._
- **class FakeHub** @L35
    _Counts dispatches and status queries; a lost dispatch raises after it is sent._
- **class Saves** @L67
    _Fake save_pr_reviews: keeps a deep copy per successful save; raises when ``fail…_
- journal(tmp_path, monkeypatch) @L82  _Isolate the request journal to a temp file._
- store(monkeypatch) @L89  _Isolate pr_reviews in memory and replace the disk save with a recording fake._
- panel_review(monkeypatch) @L99  _Route fix_engine.review_fix through the real journal; record each call's scope …_
- _use_hub(monkeypatch, hub) @L127  _Make the status and dispatch path reach this fake hub (None means no hub)._
- _skeptical(pr) @L132  _Runner for panel 1 under the given scope._
- _state_logic(pr) @L138  _Runner for panel 2 under the given scope._
- _rec() @L144  _The in-memory pr_reviews record for the test PR._
- _record(review, review2=None, strict=True) @L149  _Persist a review result for the test PR through the real record_pr_review._
- test_both_panels_receive_a_scope_and_the_identity_prompt_line(store, journal, panel_review, monkeypatch) @L155  _Each advisory panel runs under its fixed scope, and its brief opens with the ex…_
- test_identity_changes_beyond_the_prompt_cap_and_invalidates_the_checkpoint(store, journal, panel_review, monkeypatch) @L169  _A tail-only body edit past any truncation point changes the identity and forces…_
- test_crash_after_network_before_owner_save_recovers_from_status_only(store, journal, panel_review, monkeypatch) @L186  _A result that reached the journal but not the owner is reused by status, with n…_
- test_crash_after_owner_save_before_consume_reuses_the_aggregate(store, journal, panel_review, monkeypatch) @L206  _The checkpoint is saved first; a crash before consume leaves it reusable and co…_
- test_cached_terminal_response_is_served_with_the_hub_gone(store, journal, panel_review, monkeypatch) @L236  _A checkpointed panel answers without the hub, and its receipts are consumed._
- test_disk_failure_does_not_consume_publish_or_approve(store, journal, panel_review, monkeypatch) @L250  _A failed checkpoint consumes nothing; a failed strict record publishes no appro…_
- test_partial_panel1_complete_and_panel2_capacity_resumes_without_panel1_inference(store, journal, panel_review, monkeypatch) @L272  _Panel 1 is checkpointed; panel 2 queues on capacity; the next pass runs only pa…_
- test_unknown_hold_never_replays_and_force_does_not_bypass_it(store, journal, panel_review, monkeypatch) @L294  _An unknown panel persists the exact hold and blocks, whatever head or panel is …_
- test_running_or_unavailable_blocks_without_writing_a_hold(store, journal, panel_review, monkeypatch, status) @L311  _A running or unreachable panel blocks dispatch and writes no hold._
- test_comment_failure_after_checkpoint_keeps_the_result(store, journal, panel_review, monkeypatch) @L324  _A comment failure after the checkpoint leaves the result recoverable, with no r…_
- test_review_claim_is_released_on_error_and_refuses_a_second_holder(journal, monkeypatch) @L338  _The review claim is released even when the body raises, and a busy claim is ref…_
- test_ordinary_hold_is_acknowledged_by_exact_request_id_and_keeps_fix_holds(store, journal, panel_review, monkeypatch) @L351  _The UI's marker is the exact request ID; acknowledgement clears only that scope…_
- test_fix_hold_is_never_overwritten_by_an_ordinary_hold(store, journal, panel_review, monkeypatch) @L376  _A fix's own hold stays put; an ordinary unknown still blocks dispatch without r…_
- test_ack_failure_keeps_hold_and_retry_succeeds(store, journal, panel_review, monkeypatch) @L392  _A failed save during acknowledgement restores the hold; the retry clears it._
- test_acknowledging_one_panel_leaves_the_other_panel_blocking(store, journal, panel_review, monkeypatch) @L411  _After panel 1 is acknowledged, a still-unknown panel 2 is held again by the nex…_
- test_strict_record_failure_restores_memory_and_legacy_record_stays_best_effort(store, journal, monkeypatch) @L429  _A strict record restores the prior state and raises; the legacy call still logs…_
- test_panel_checkpoints_survive_partial_records_and_drop_when_both_panels_are_final(store, journal, monkeypatch) @L441  _A partial record keeps the completed panel's checkpoint; a final record drops c…_
- **class FakeComment** @L460
    _A review comment whose edit can be made to fail._
- **class ReviewPR** @L474
    _The PR attributes _review_one reads, with a comment that can fail to post._
- **class FakeRepo** @L499
    _The repo attributes _review_one reads._
- **class Harness** @L509
    _Stubs every external edge of _review_one except panels, receipts and the record._
- _claim_free() @L556  _True when the per-PR review claim is free (it is taken and released to find out…_
- harness(store, journal, panel_review, monkeypatch) @L566  _A _review_one harness with a fake panel and a counting hub; returns (harness, h…_
- test_force_never_discards_a_staged_aggregate(store, journal, panel_review, monkeypatch) @L574  _A forced scan reuses the staged panel result; once the final record drops it, f…_
- test_review_one_partial_panel1_done_panel2_capacity_resumes_without_panel1_inference(harness, force) @L596  _Panel 1 completes, panel 2 lacks capacity; the next scan (even forced) runs onl…_
- journal_empty() @L611  _True when neither ordinary panel has any journal row left._
- test_review_one_lost_response_unknown_running_unavailable_then_done_completes_without_replay(harness, monkeypatch, lost) @L617  _A lost response goes unknown, running, unreachable, then done; the review finis…_
- test_review_one_cached_terminal_result_before_owner_save_needs_no_status_or_dispatch(harness, store, fail_dispatch) @L648  _A result the journal holds but the owner never saved is reused, for either pane…_
- test_review_one_unresolved_request_is_not_bypassed_by_force_head_or_body(harness, force, change, status) @L668  _An unresolved request blocks the scan whatever changed: no dispatch, no comment…_
- test_review_one_done_status_resumes_even_after_a_head_or_body_edit(harness, change) @L688  _A terminal result found by status lets the review finish; the stale row of the …_
- test_staged_panels_are_invalidated_when_the_diff_base_changes(harness, field) @L711  _A retarget or base advance changes the reviewed diff even with the same head an…_
- _queue_panel2(monkeypatch) @L724  _Make panel 2 always queue for retry, and return the list that counts each real …_
- test_exhausted_panel2_retries_stop_polling_and_force_resumes_only_panel2(harness, monkeypatch, terminal_row) @L737  _Once panel 2 uses its automatic retries, polls stop re-running it; force runs p…_
- test_exhausted_queue_reruns_when_the_reviewed_input_changes(harness, monkeypatch, change) @L760  _A new head, description or base invalidates the exhausted cache: panel 2 runs o…_
- test_panel1_queue_exhaustion_resets_when_the_base_changes(harness, monkeypatch, field) @L781  _Panel 1 that keeps queuing stops at the retry ceiling; a changed base earns one…_
- test_completed_review_is_reused_until_any_reviewed_input_changes(harness, field) @L816  _A completed review is cached while its inputs hold; editing any of them reruns …_
- test_legacy_record_without_identity_is_reviewed_once_then_cached(harness) @L838  _A record saved before review_identity existed reruns exactly once, then caches …_
- test_review_one_comment_failure_keeps_the_aggregate_and_the_next_scan_does_not_reinfer(harness, mode) @L852  _A comment create or edit failure leaves the staged aggregate; the next scan pos…_
- test_review_one_final_record_failure_consumes_nothing_more_and_cannot_remediate_or_merge(harness, store) @L872  _A failed final save keeps the checkpoints, publishes no approval and acts on no…_
- test_review_one_holds_the_claim_through_comment_and_record_and_frees_it_before_remediation(harness) @L887  _The claim is held while the comment posts and the record saves, and free before…_
- test_review_one_claim_busy_defers_without_any_dispatch(harness) @L897  _A scan that finds the review claim taken defers; it dispatches nothing and rele…_
- test_review_one_marker_ack_for_one_panel_keeps_the_other_unknown_panel_held(harness) @L911  _Acknowledging panel 1's marker leaves panel 2's unknown request holding the PR._
- _unknown_hold(hub, monkeypatch, pr, panel=1) @L933  _Lose panel ``panel``'s dispatch, report it unknown and return its persisted ord…_
- test_hold_clears_durably_when_status_later_proves_the_request_done(store, journal, panel_review, monkeypatch) @L944  _A hold made while the request was unknown is cleared by status alone once it is…_
- test_hold_stays_when_running_unavailable_unknown_or_the_request_vanished(store, journal, panel_review, monkeypatch) @L959  _Only explicit terminal proof clears an ordinary hold; a vanished row, running o…_
- test_a_human_hold_naming_no_tracked_request_stays_held(store, journal, monkeypatch) @L977  _An old hold whose scope names this PR's panel but has no journal row is never a…_
- test_clearing_panel1_hold_still_blocks_on_panel2_unknown_and_holds_it(store, journal, panel_review, monkeypatch) @L986  _Both panels are reconciled: panel 1 done clears its hold, panel 2 unknown then …_
- test_persisting_a_review_hold_keeps_a_fix_in_flight_marker(store, journal, panel_review, monkeypatch) @L1005  _The ordinary hold writes only local_hold; a fix's in-flight marker is left exac…_
- **class HookLock** @L1022
    _A task-state lock that runs a hook the instant it is released after an armed sa…_
- test_strict_rollback_happens_inside_the_lock_and_never_erases_another_pr(store, monkeypatch) @L1043  _No other writer can see an unsaved approval or have its durable write erased by…_
- test_strict_rollback_restores_an_evicted_record_and_legacy_stays_best_effort(store, monkeypatch) @L1070  _A strict failure restores every mutated or evicted entry; the legacy call keeps…_
- test_records_with_staged_panel_receipts_are_never_evicted(store, monkeypatch) @L1083  _A low cap and another PR's save evict a plain record, never one holding a stage…_
- **class ByIdHub** @L1101
    _Answers status per exact request ID (default ``unknown``); counts every dispatc…_
- _rid(n) @L1119  _A valid, ordered request ID._
- _put(scope, rid, payload=None, **extra) @L1124  _Write one journal row directly, keyed exactly as complete() keys it._
- test_wrapped_unknown_reply_is_never_cached_as_a_result_and_holds_without_replay(store, journal, panel_review, monkeypatch) @L1135  _A fresh dispatch answered 'done' + dispatch_outcome_unknown stays unresolved an…_
- test_legacy_cached_unknown_result_is_unresolved_held_and_never_replayed(store, journal, monkeypatch) @L1165  _A row an older build cached with an unknown envelope reads as unresolved, with …_
- test_late_authoritative_completion_recovers_a_cached_unknown_without_dispatch(store, journal, monkeypatch) @L1187  _When status later proves a real result, the hold clears and that result is repl…_
- test_known_running_sibling_blocks_acknowledgement_and_is_never_discarded(store, journal, monkeypatch) @L1200  _Unknown + running in one scope reports running: the ack is refused and both row…_
- test_acknowledgement_removes_only_the_marker_and_keeps_results_and_other_unknowns(store, journal, monkeypatch) @L1224  _Mixed scope: the marker row goes; a confirmed result and another unknown row st…_
- test_ack_save_failure_in_a_mixed_scope_retries_safely(store, journal, monkeypatch) @L1247  _The marker row is removed, the hold save fails; the retry clears only the hold,…_
- test_cached_unknown_in_one_panel_never_touches_the_sibling_panel(store, journal, monkeypatch) @L1266  _Panel 2's confirmed result survives panel 1's acknowledgement and is reused wit…_
- test_unreadable_journal_fails_closed_for_preflight_and_acknowledgement(store, journal, monkeypatch) @L1279  _A corrupt journal holds the PR and refuses acknowledgement; it is never read as…_
- test_fix_scope_unknown_envelope_is_not_done_and_never_replays(journal) @L1295  _A pr-fix / issue scope with a wrapped unknown stays unknown for status and is n…_
- test_review_one_does_not_count_an_unknown_cached_row_as_settled(harness, monkeypatch) @L1305  _Even past preflight, an unknown envelope row keeps the prior unknown status hel…_

### `workers` -- `workers.py`

_LOC~3131 · funcs 79 · classes 0 · methods 0 · lambdas 4 · calls 1112 · fan-in 18 · fan-out 14_

- _ollama_model_present(resp, model) @L79  _True if `model` appears in an Ollama /api/tags response._
- _check_provider_online(n, config) @L108  _Ping legacy provider slot n and return True if reachable._
- _status_probe(status) @L115  _Probe result for an HTTP status: None for 429 (alive but rate-limited), else wh…_
- _probe_endpoint_online(provider, api_key, model, base_url, label='endpoint') @L120  _Ping a single (provider, model, base_url) endpoint._
- _check_entries_online(config) @L262  _Probe every ENABLED routable endpoint (llm_entries + legacy env slots,_
- refresh_llm_endpoints_async() @L319  _Re-probe endpoints and refresh ``state["llm_endpoints_online"]`` now._
- connectivity_worker() @L346  _Periodic check to verify all configured LLM providers are reachable._
- heartbeat_worker() @L403  _Every 5 seconds, record which providers are configured and which model is activ…_
- _trigger_spoke_updates(config) @L465  _Trigger updates across the Hub, its spokes, and its agents after a fix push._
- _upd_summary(d) @L518  _Compact one-line summary of a Hub update-method result dict._
- _derive_ws_url(http_url) @L537  _Derive a Hub WebSocket URL from an HTTP Hub URL._
- _hub_agent_on_status(status, message) @L557  _Callback: the agent client updated its connection/approval status._
- _hub_agent_on_connection(connected) @L571  _Callback: the LIVE hub socket came up (True) or dropped (False). Distinct_
- _persist_config_key(key, value) @L581  _Callback helper: upsert a single key into config.json (agent-managed secrets)._
- _hub_agent_on_secret(secret) @L594  _Callback: the Hub pushed a (possibly empty) session secret._
- _hub_agent_on_hub_secret(hub_secret) @L600  _Callback: the Hub pushed its (rotated) identity secret for mutual auth._
- _hub_agent_on_recovery_psk(psk) @L606  _Callback: the Hub pushed its durable recovery PSK (survives secret rotations)._
- _get_hub_agent_client() @L612  _Return the running Hub agent singleton, or None if not started._
- _start_hub_agent() @L622  _Start the Hub agent at app startup if a Hub WebSocket URL is configured._
- _wait_for_spokes_online(config, min_count=1, timeout=90) @L668  _Poll until at least min_count spokes appear online, then return their IDs._
- check_for_updates(*, manual=False) @L717  _Checks GitHub for new versions, performs pre-flight syntax checks, and signals …_
- _requirements_changed(self_repo, old_commit, new_commit) @L922  _True if requirements.txt differs between the two commits (best-effort:_
- _sync_dependencies(timeout=600) @L936  _Install requirements.txt into the venv this process is running from._
- updater_worker() @L978  _Dedicated worker to check for updates every 5 minutes._
- _log_restart_event(kind, message, ok=True) @L1005  _Append a bounded entry to state["restart_log"] for the Diagnostics panel._
- _watchdog_active() @L1023  _True if ab-watchdog.service is active (so a delegated restart request_
- _request_watchdog_restart() @L1036  _Ask ab-watchdog (the unrestricted privileged arm) to restart us, by_
- _spawn_restart() @L1055  _Restart ab, robust to the cap-locked service._
- _exit_for_systemd_restart() @L1088  _Last-resort restart: flush logs, then hard-exit. ab.service is_
- restart_worker() @L1105  _Applies a pending restart independent of scan-cycle completion and paused state._
- _github_issue_status(gh_current, issue_id, repos) @L1195  _"closed", "ops-alert" or "open" for a "owner/repo:number" id. A 404_
- sync_github_issue_state(gh_current, limit=GITHUB_SYNC_PER_CYCLE, shared=None) @L1214  _Check up to ``limit`` waiting records against GitHub, least recently_
- failed_retry_decision(rec, config, now=None) @L1275  _"retry", "needs_human" or "wait" for a failed/non-actionable record._
- _hand_to_human(issue, rec) @L1321  _Comment on a failed issue with a short summary of why, then label it ab-needs-h…_
- requeue_stale_holds(processed, any_llm_online, config, limit=3) @L1345  _Hand issues held with "no configured model meets" back to the bounded retry lan…_
- _clear_needs_human_label(gh, issue_id) @L1383  _Remove the stale ab-needs-human label from a requeued issue ("owner/repo:N"), b…_
- close_ghost_issues(repo_obj, any_llm_online) @L1393  _Close open log-detected issues that are ghosts (see log_scan.ghost_reason), wit…_
- _update_record(issue_id, processed, **fields) @L1431  _Set fields on an issue's record in both the saved and the cycle's store._
- _retry_failed_issue(issue, issue_id, processed, config) @L1449  _True when a failed/non-actionable issue is due a re-run this cycle (see_
- _count_retry(issue_id, processed, config) @L1460  _Charge one automatic retry to an issue that is being dispatched._
- _pr_on_deployed_branch(repo, pr, config) @L1490  _True when merged PR *pr* has reached the repo's deployed branch._
- close_shipped_features(gh_current, config, limit=SHIPPED_CHECK_PER_CYCLE, shared=None) @L1500  _Close the issue of every built feature whose PR is on the deployed_
- _fix_record_identity(rec) @L1568  _The decision-identifying fields of a processed record, for a compare-and-set._
- close_merged_ai_fixes(gh_current, config, limit=SHIPPED_CHECK_PER_CYCLE, shared=None) @L1573  _Close open GitHub issues for merged AI Fix PRs and reconcile resolved zombies._
- _can_attempt_local_issue(config) @L1770  _Local hub tasks are independent of the cloud-provider cooldown gate._
- scan_repo_issues(gh_current, config, processed) @L1779  _Phase: Scan monitored repos for issues and attempt fixes concurrently._
- resolve_self_diagnosis_repo(config) @L2005  _Resolves the target repository for self-diagnosis issues._
- _file_inode(path) @L2039  _Returns the inode of a file, or None if it cannot be stat'd._
- load_self_scan_offset() @L2047  _Returns (offset, inode) of the last self-scan read position, or (None, None)._
- save_self_scan_offset(offset, inode) @L2057  _Persists the last-read byte offset and inode for incremental self-scans._
- scan_self_logs(gh_current, config) @L2075  _Scans AppBuilder's own logs and creates GitHub issues for internal errors._
- _is_triage_only() @L2276  _Return True when AppBuilder should analyse issues but not push any fix commits._
- _schedule_check(config) @L2286  _Return the current scheduler status._
- run_scan_cycle() @L2369  _Performs a single complete cycle of: Auth -> Label Discovery -> Prod Verificati…_
- _startup_grace_remaining() @L2484  _Seconds left in the post-boot grace window (0 once elapsed / disabled). During_
- _ollama_answers(base, timeout=4) @L2500  _True if the ollama server responds on /api/tags right now._
- preload_ollama_models(config) @L2509  _Load each local ensemble model into ollama memory (with keep_alive) so the first_
- model_preload_worker() @L2562  _One-shot: after the startup grace (so ollama is up), warm all ensemble models i…_
- poller_worker() @L2611  _Run scan cycles forever, waiting for start-up grace and model preload first._
- pr_review_fast_worker() @L2673  _Review new promotion-PR heads every ``pr_review_fast_interval_s`` seconds._
- _retry_lane_due(processed, now=None, threshold_s=3600) @L2703  _(issue_id, age_seconds) pairs whose review-retry timer has expired, oldest firs…_
- retry_lane_pass(processed, max_resume=3) @L2730  _Resume up to ``max_resume`` due queued fixes; return how many were resumed._
- retry_lane_worker() @L2751  _Resume fixes queued for review retry the moment their 1-hour timer expires._
- promote_scheduler_worker() @L2794  _Open promotion PRs on a fixed cadence (dev->qa and, if enabled, qa->main)._
- _model_fetch_reason(e) @L2828  _Reduce a requests/HTTP exception to a short, UI-displayable reason._
- _fetch_models_for_provider(provider, api_key, base_url) @L2848  _Fetch available model names from a provider's API using live credentials._
- _diag_origin_head() @L3029  _Best-effort origin HEAD from locally-cached remote refs (no network fetch)._
- _diag_origin_version() @L3051  _Best-effort VERSION file content at origin HEAD (no network fetch)._

### `tests/test_promote_routes` -- `tests/test_promote_routes.py`

_LOC~697 · funcs 59 · classes 9 · methods 16 · lambdas 3 · calls 204 · fan-in 0 · fan-out 0_

- _extract(name, src) @L40
- **class _NoLog** @L48
- **class _Req** @L60
- **class _JSONResponse** @L70
- **class _Workflow** @L76
- **class _Repo** @L89
- **class _Github** @L99
- _load(workflow=None, token='tok', config=None, repos=None) @L116  _Build a namespace and return (promote_branch, workflow, logger, ns)._
- _run(coro) @L153  _Run a coroutine on a private event loop._
- _call(payload, **kw) @L175
- test_each_button_dispatches_its_own_route(source, target) @L185
- test_normal_routes_omit_the_target_input(source, target) @L196  _The sibling repos' promote.yml still declares only `source`, and GitHub_
- test_override_sends_the_explicit_target_input() @L207  _dev->main is not derivable from `source` alone, so it must be explicit._
- test_dispatch_uses_the_repo_default_branch_as_ref() @L214  _The workflow file's logic must be read from the default branch — a_
- test_dev_to_main_is_flagged_as_override() @L226
- test_normal_routes_are_not_flagged_as_override(source, target) @L233
- test_success_message_states_it_does_not_merge() @L239  _The UI copy must never imply a merge — these buttons only open PRs._
- test_github_api_exception_surfaces_as_error() @L249
- test_create_dispatch_returning_false_is_an_error_not_a_success() @L258  _PyGithub returns False (no exception) when GitHub rejects a dispatch._
- test_missing_token_is_rejected_before_any_dispatch() @L269
- test_missing_repo_is_rejected_before_any_dispatch() @L276
- test_malformed_body_is_a_400() @L282
- test_disallowed_routes_are_rejected_without_dispatching(source, target) @L301
- test_promote_routes_allowlist_is_exactly_the_three_known_routes() @L308
- _branch_flow_allowlists() @L320
- test_main_allowlist_is_exactly_qa_and_the_two_promote_branches() @L330  _Pins the ONE deliberate widening. promote/dev-to-main is the override;_
- test_qa_allowlist_is_exactly_dev_the_promote_branch_and_the_backmerge() @L337  _backmerge/main-to-qa is the one addition, and it cannot skip a step: it_
- test_nothing_is_ever_backmerged_into_main() @L344
- test_main_allowlist_uses_exact_names_not_globs() @L350
- test_dev_itself_is_still_rejected_into_main() @L356
- _promote_yml() @L364  _lm's shared promote-reusable.yml: the route allowlist and the logic._
- _promote_caller() @L370  _ab's own promote.yml: the triggers and the dispatch inputs._
- _dispatch_inputs(doc) @L376
- test_promote_yml_declares_the_target_input_the_override_needs() @L384
- _route_allowlist_step() @L392  _The step whose bash `case` allowlists the promotion routes._
- test_promote_yml_route_allowlist_matches_the_endpoint() @L410  _The endpoint, promote.yml and branch-flow.yml are three independent_
- test_promote_yml_case_pattern_has_no_shell_redirection() @L421  _A case pattern like `dev->qa` is a bash SYNTAX error ('>' is parsed as a_
- _index_html() @L436
- _release_view_block(text) @L440  _The markup between `{% if view == 'release' %}` and its `{% endif %}`._
- test_each_promote_button_exists_exactly_once(btn_id) @L448  _A stale duplicate left behind in the footer would give two elements the_
- test_promote_buttons_live_in_the_release_view(btn_id) @L456
- test_repo_selector_lives_in_the_release_view() @L461  _loadPromoteRepos() early-returns when #promote-repo is absent, so a_
- test_confirmation_uses_the_in_page_modal_not_native_dialogs() @L474
- test_override_confirmation_still_requires_typing_promote() @L486  _The dev->main override must stay behind a typed confirmation._
- test_normal_hops_promote_without_a_confirmation() @L494  _dev->qa and qa->main are reversible (they only OPEN a PR), so they fire_
- test_footer_actions_menu_does_not_carry_the_promotion_controls() @L507  _Promotion controls remain on Release, not in global actions._
- test_release_route_is_registered_and_renders_the_release_view() @L516
- test_top_nav_links_to_release_management() @L523
- **class _FanWorkflow** @L532 `(_Workflow)`
    _Workflow stub that records the repo each dispatch was aimed at and can_
- _all_payload(source='dev', target='qa') @L556
- test_all_repos_dispatches_every_promotable_repo_exactly_once() @L561
- test_all_repos_still_honours_the_route_allowlist() @L570  _The sentinel must not become a way around PROMOTE_ROUTES._
- test_one_repo_failing_does_not_abort_the_rest() @L578  _A half-applied promotion is the divergence these buttons exist to_
- test_a_repo_without_promote_yml_is_skipped_not_failed() @L591  _GitHub answers 404 for a repo with no promote.yml (lbockenstedt/amt is_
- test_all_repos_reports_error_when_every_repo_fails() @L611
- test_all_repos_with_no_configured_repos_is_a_400_not_a_silent_success() @L619
- test_dev_to_main_override_across_all_repos_surfaces_the_rejections() @L626  _promote.yml only declares the `target` input in this repo; GitHub_
- test_single_repo_response_shape_is_unchanged_by_the_fan_out() @L639  _The fan-out must not alter the single-repo contract the UI relies on._
- _index_html() @L650
- test_repo_dropdown_offers_an_all_repositories_option() @L654
- test_all_repositories_is_selected_by_default_from_the_server_default() @L660
- test_confirmations_name_all_repositories_rather_than_a_single_repo() @L665  _The typed override confirmation must not say a single repo name when_
- test_a_partial_fan_out_is_not_reported_as_success() @L674
- test_fan_out_does_not_open_one_browser_tab_per_repo() @L679
- test_get_repos_route_defaults_to_the_all_sentinel() @L684  _The GET must hand back the sentinel as the default, otherwise the_
- test_get_and_post_share_one_repo_list_helper() @L692  _Two copies of the repo list would let 'All' cover a different set than_

### `pr_review` -- `pr_review.py`

_LOC~3823 · funcs 65 · classes 1 · methods 4 · lambdas 6 · calls 1117 · fan-in 15 · fan-out 36_

- _basename(path) @L110  _Return the file name part of a path._
- _fleet_findings(repo, files, head_sha, head_ref, config) @L115  _Fleet code rules on the PR diff, plus the whole-file rules (``node_
- check_parity(repo_full_name, changed) @L135  _Deterministic dual-copy/parity findings for a PR's changed-file set._
- _summarize_changes(pr, files, config, repo=None) @L302  _Plain-language 'what changed' summary of the PR diff, via the LLM._
- _panel_objects_to_description(critique) @L432  _True when the panel's objection is about the PR's OWN description._
- _regenerate_pr_description(pr, files, critique, config, repo=None) @L457  _Ask the LLM for a corrected PR description that matches the diff._
- _apply_batched_pr_summary(context, text) @L539  _batch.py result handler for kind='pr_summary' (register_handler call_
- _extract_summary(body) @L611  _Recover a previously-generated 'What changed' summary from an existing_
- _pr_diff_text(files) @L640  _Assemble a unified-diff-ish text from a PR's changed files for the review_
- _merge_only_context(pr) @L655  _Context block for a PR whose commits are ALL merge commits — i.e. the PR_
- _promotion_route(pr) @L727  _``(source, target)`` when ``pr`` is a promotion PR as promote.yml opens_
- _promotion_note(route) @L749  _The opening of panel 1's brief for a promotion PR, in place of the_
- skeptical_issue_body(pr) @L770  _The review brief panel 1 (the skeptical panel) judges a PR against: title,_
- _skeptical_review(pr, files, config, repo=None, head_sha=None, gh=None, undefined_verified=None, scope=None) @L831  _Run the cross-provider skeptical reviewer panel on the PR diff — the SAME_
- state_logic_issue_body(pr) @L908  _The review brief panel 2 (state-logic review) judges a PR against: the two_
- _state_panel_after(review, pr, files, config, repo=None, head_sha=None, runner=None) @L954  _Panel 2 runs only once panel 1 Approves, to save its tokens: a PR panel 1_
- _state_logic_review(pr, files, config, repo=None, head_sha=None, scope=None) @L975  _Second, narrower skeptical-panel pass focused specifically on the bug_
- _norm_conf_pct(value) @L1036  _Confidence as a "58%" string, or None when it isn't a usable number._
- _reviewer_blocks(review) @L1056  _[(name, verdict|None, confidence|None, critique)] for one panel result._
- _structure_critique(text) @L1093  _(preamble, [points]) — turn one reviewer's prose into readable parts._
- _render_review_body(review, header, blurb) @L1129  _Shared renderer for both advisory panels._
- _render_state_panel(review) @L1247  _Render the state-logic panel section (empty list when no review) — same_
- _render_panel(review) @L1259  _Render the advisory skeptical-panel section (empty list when no review)._
- _render_route(base_ref, head_ref, default_branch='') @L1269  _The "where is this PR going" line._
- _desc_digest(pr) @L1295  _Short digest of a PR's title+body. The skeptical panel judges the_
- _desc_is_current(body, digest) @L1305  _True when an existing review comment still matches the PR description._
- _render(findings, head_sha, summary='', review=None, state_review=None, base_ref='', head_ref='', default_branch='', desc_digest='') @L1318  _Build the full review comment: markers, route, summary, findings and panels._
- _find_marker_comment(pr) @L1363  _Return our existing review comment on the PR, or None._
- _twin_open_pr_touches(gh, twin_repo, twin_path, since=None) @L1380  _Does an OPEN PR in `twin_repo` modify `twin_path` — OR did a RECENTLY_
- _twin_path_exists(gh, twin_repo, twin_path) @L1444  _Does ``twin_path`` exist in ``twin_repo``? True / False / None (unknown)._
- _resolve_cross_repo_twins(gh, findings, since=None) @L1464  _Verify each cross-repo twin advisory against the OTHER repo._
- _automerge_decision(rec, changed_paths, config, pr_meta, state_flags=None, changed_files=None) @L1531  _Pure function — the SINGLE choke point for whether the skeptical-review_
- _automerge_note(reason, cleared) @L1895  _The single markdown line telling a reader of the PR comment what the_
- _update_automerge_comment(pr, key, note) @L1905  _Best-effort: put `note` in AppBuilder's pre-review comment — replacing the_
- _maybe_auto_merge(gh, repo, pr, config) @L1930  _Called immediately after record_pr_review inside _review_one, so it_
- _maybe_auto_remediate(gh, repo, pr, config) @L2135  _Best-effort; returns True only when a remediation commit was actually_
- local_review_desc(title, body) @L2155  _Digest of the title and body a local review judged (scripts/local_review.py_
- _reject_local_review(pr, why) @L2170  _Log why a local review attestation on ``pr`` is not used; the panels run as usu…_
- _local_review_author_ok(pr, repo) @L2175  _Why ``pr``'s author may not attest, or "" when they may._
- _local_review_base_open(repo, base) @L2204  _"" when GitHub shows ``base`` unprotected, else why the marker is refused._
- _local_review_merge_base_ok(repo, base, head_sha, merge_base) @L2218  _"" when GitHub's merge base of ``base`` and the head is the attested_
- _attested_panel(panel) @L2229  _A panel's attested (confidence, seats) when it is a valid Approve, else None._
- _local_review(pr, head_sha, config, repo, force=False) @L2241  _(review, state_review) from a local review attested in the PR body, or None._
- _attestation_still_holds(prior, pr, head_sha, config, repo) @L2320  _False when the cached panel results came from a local review attestation_
- _review_one(gh, repo, pr, config, force=False) @L2330  _force=True (the "Reprocess" button) bypasses the already-current cache_
- reprocess_one_pr(repo_full_name, number, config=None) @L2621  _Entry point for the UI's per-PR "Reprocess" button (routes.py_
- _pool_status(exc) @L2651  _Map a LmPoolUnavailable exception to its durable status string._
- **class _FixMarker** @L2661
    _The durable in-flight marker of one PR fix (see pr_local_hold)._
- fix_pr_description(repo_full_name, number, config=None, used_model_out=None) @L2712  _Repair a PR's description, serialised on the shared ``pr-fix`` claim._
- _fix_pr_description_locked(repo_full_name, number, config=None, used_model_out=None) @L2733  _Repair a PR's DESCRIPTION when that is what the panel is objecting to._
- _rework_brief(rounds) @L2864  _The fix-prompt section for a consolidated rework (pr_remediate, once_
- fix_one_pr(repo_full_name, number, config=None, requirements=None, used_model_out=None, rework=False, automatic=False) @L2892  _Run a PR fix from the UI's Fix button or automatic remediation:_
- scan_open_prs(gh, config) @L3583  _Poll open PRs on monitored repos and post a parity pre-review on each._
- _scan_repos(gh, config, repos) @L3605  _Review every open PR in ``repos``, then run the housekeeping passes._
- _is_promotion_pr(pr) @L3660  _True when ``pr`` is a dev->qa or qa->main promotion PR (by head branch)._
- _head_already_reviewed(repo_name, pr) @L3666  _True when the PR's current head AND current description already have a_
- scan_promotion_prs(gh, config) @L3684  _Fast lane: review open promotion PRs whose current head is not reviewed yet._
- _backfill_pr_review_refs(gh, limit=_REFS_BACKFILL_PER_CYCLE) @L3747  _Fill in base_ref/head_ref on reviewed-PR records that predate those_
- _reconcile_closed_prs(gh, seen_open) @L3785  _Refresh the PRs-Reviewed list against GitHub so it never shows stale_

### `tests/test_reviewed_head_merge` -- `tests/test_reviewed_head_merge.py`

_LOC~900 · funcs 75 · classes 12 · methods 16 · lambdas 61 · calls 429 · fan-in 0 · fan-out 1_

- **class GithubException** @L17 `(Exception)`
    _Minimal PyGithub exception used by the real merge handlers._
- **class Logger** @L24
    _Discard logging from the extracted functions._
- extract(path, names, ns) @L31  _Compile selected real definitions, without importing the live app._
- **class PR** @L41
    _Programmable GitHub PR with a count of API attempts._
- **class Env** @L63
    _Real state and merge functions sharing synthetic in-memory records._
- test_matching_approval_is_bound_to_github_sha() @L100
- test_stale_or_missing_head_is_never_merged(reviewed, current) @L108
- test_unapproved_matching_head_is_not_merged() @L115
- test_old_auto_decision_cannot_merge_newly_reviewed_and_approved_head() @L121
- test_race_at_api_requires_new_review_before_recovery(updated_head, status_code, message) @L130
- test_concurrent_merge_wins_over_head_movement() @L141
- test_conflict_recovery_needs_review_and_never_merges_again() @L152
- test_unmerged_response_refreshes_without_false_success(concurrent) @L163
- test_approval_cas_and_legacy_revoke() @L177
- override_env() @L187  _Bind the production override snapshot and grant to an isolated record._
- install_override_gate(monkeypatch, env) @L197  _Run the actual gate against isolated state and claims._
- test_override_is_bound_to_the_complete_review_and_saved() @L218
- test_stale_override_never_grants(change) @L230
- test_empty_findings_list_hashed_deterministically() @L244  _A record with findings=[] produces a stable fingerprint that changes when findi…_
- test_override_storage_failure_rolls_back() @L265
- test_ordinary_approval_cannot_replace_human_override() @L275
- test_override_merge_requires_unchanged_review_inputs(monkeypatch) @L284
- test_stale_override_merge_does_not_revoke_newer_approval(monkeypatch) @L297
- test_override_rescan_retains_only_identical_review(changed) @L314
- test_staged_override_is_revoked_when_the_pending_panel_finishes() @L332
- test_override_route_requires_current_review_audit_and_session(monkeypatch, scenario) @L353
- test_override_preview_requires_settled_review(monkeypatch, scenario) @L410
- test_override_claim_is_released_after_exception(monkeypatch) @L435
- test_override_rejects_unsettled_work(monkeypatch, block) @L447
- test_override_rejects_all_deferred_work(monkeypatch, field, status) @L466
- test_staged_review_is_visible_bound_and_may_be_overridden(monkeypatch) @L473
- test_override_merge_defers_while_review_or_fix_claim_is_held(monkeypatch) @L487
- test_override_merge_rechecks_the_granted_review(monkeypatch, change) @L500
- test_disabling_override_prevents_using_a_previous_grant(monkeypatch) @L517
- test_override_added_during_ordinary_merge_is_not_merged_without_claim(monkeypatch) @L529
- test_auto_merge_with_its_existing_fix_claim_acquires_only_review_claim(monkeypatch) @L546
- test_ordinary_merge_excludes_override_grants_until_github_returns(monkeypatch) @L560
- test_failed_approval_persistence_does_not_leave_memory_approved() @L576
- real_review_store(env, path) @L586  _Bind the real config-store writer to an isolated on-disk path._
- test_real_store_write_failure_fails_closed(tmp_path, approved) @L595  _A real caught file I/O failure must not grant or restore approval._
- test_real_store_success_persists_grant_and_revoke(tmp_path, approved) @L618  _A successful real writer persists the requested approval state._
- test_failed_reapproval_restores_previous_approved_state(tmp_path) @L628  _A redundant failed grant preserves the previously approved snapshot._
- test_failed_old_head_write_cannot_overwrite_concurrent_new_review(tmp_path, approved) @L640  _Rollback or failed revocation cannot clobber a later review under the same lock._
- test_old_head_cas_does_not_write_or_change_newer_approval(tmp_path, approved) @L671  _A stale grant or revoke is rejected without touching disk or newer approval._
- test_failed_review_update_reports_failure_and_keeps_merge_milestone(tmp_path) @L680  _An already-completed merge keeps its independent lifetime milestone._
- test_failed_review_record_write_keeps_moved_head_unapproved(tmp_path) @L694  _Failed persistence of a new head must not revive the old head's approval._
- test_human_approval_real_write_failure_reports_storage_unavailable(tmp_path) @L706  _The human path must not misreport a failed disk write as a moved head._
- test_auto_approval_real_write_failure_logs_storage_and_never_merges(tmp_path, monkeypatch) @L731  _The auto path defers specifically for storage, never for a head mismatch._
- test_stale_invalidation_does_not_clear_new_review(old) @L765
- test_head_moved_while_handling_merge_preserves_new_approval() @L771
- test_conflict_push_leaves_new_review_approval_intact_and_scannable() @L782
- test_changed_recovered_head_remains_eligible_for_scanner() @L793
- test_terminal_pr_precedes_head_guard(merged, state, status) @L807
- test_human_inflight_approval_cannot_approve_new_review() @L814
- test_human_github_head_mismatch_invalidates_only_old_approval() @L833
- test_human_matching_review_is_approved() @L848
- test_human_head_mismatch_preserves_newer_approval() @L863
- test_stale_or_missing_rendered_head_cannot_approve(head) @L882

### `tests/test_sim_session` -- `tests/test_sim_session.py`

_LOC~685 · funcs 48 · classes 4 · methods 8 · lambdas 6 · calls 323 · fan-in 0 · fan-out 1_

- _reply_with_spec(text, spec) @L30
- test_extract_spec_strips_block_and_parses_last() @L36
- test_extract_spec_bad_json_keeps_none() @L47
- test_extract_spec_no_block() @L52
- test_spec_is_ready_requires_completeness() @L56
- test_normalize_spec_intent_and_repo_prefixed_paths() @L69
- test_path_allowlist(repo, path, ok) @L98
- test_spec_problems_scope() @L102
- test_build_command_is_read_only_and_resumes() @L129
- test_event_from_cli_mapping() @L141
- test_resolve_repos_prefers_explicit_and_filters_defaults() @L164
- test_copilot_token_prefers_override_then_copilot_cred() @L170
- test_issue_body_has_feature_marker_and_scopes_touchpoints() @L178
- test_normalize_spec_client_ip() @L194
- test_create_needs_client_ip_answer() @L201
- test_issue_body_states_client_ip_and_quarantine_instruction() @L214
- **class _Issue** @L255
- **class _Repo** @L265
- **class _GH** @L276
- **class _Skills** @L284
- mgr(tmp_path) @L295
- _wait_idle(m, sid, owner, timeout=20) @L311
- test_session_flow_start_reply_submit(mgr) @L324
- test_ownership_is_enforced(mgr) @L372
- test_cli_failure_surfaces_error(mgr) @L384
- test_sessions_persist_and_interrupted_turns_recover(mgr, tmp_path) @L391
- test_status_reports_missing_prereqs(tmp_path) @L403
- test_handle_command_shapes(mgr) @L413
- test_prompt_states_scope_and_allowlist(mgr) @L428
- test_submit_blocked_for_out_of_scope_spec(mgr) @L438
- test_explain_session_never_submits(mgr) @L452
- test_guardrail_findings_fed_back_to_agent(mgr) @L465
- test_known_simulations_from_workspace(mgr) @L481
- _probs(**kw) @L503
- test_modify_requires_confirmation() @L507
- test_modify_requires_diagnosis() @L512
- test_modify_working_sim_needs_override_reason() @L516
- test_modify_verified_broken_is_submittable() @L524
- test_prompt_has_modify_protocol(mgr) @L529
- _ready_session(mgr, spec) @L536
- test_modify_submit_blocked_until_protocol_done(mgr) @L544
- test_modify_submit_dedicated_labelled_issue_with_audit(mgr) @L553
- test_create_submit_records_user_and_duplicate_of(mgr) @L578
- _ui_probs(**kw) @L599
- test_ui_spec_submittable_without_duplicate_or_confirmation() @L603
- test_ui_spec_outside_ui_surface_blocked(repo, path) @L616
- test_ui_spec_needs_both_sim_views_twins() @L621
- test_ui_submit_unlabelled_and_titled_simulations_ui(mgr) @L627
- _rm_probs(**kw) @L644
- test_remove_requires_confirmation_reason_and_existing_target() @L648
- test_remove_submit_dedicated_labelled_issue_with_audit(mgr) @L658
- test_prompt_covers_ui_and_remove(mgr) @L680

### `tests/test_review_thrash_rework` -- `tests/test_review_thrash_rework.py`

_LOC~812 · funcs 52 · classes 7 · methods 12 · lambdas 2 · calls 389 · fan-in 0 · fan-out 7_

- test_a_small_gain_is_not_progress_but_a_real_one_is() @L39  _+0.005 is noise; 0.03 (float-rounded) is progress; one more approving_
- test_the_knobs_default_and_clamp() @L52  _Defaults live in one place; a bad value falls back, a wild one is clamped._
- test_upsert_replaces_by_key_and_keeps_the_newest() @L69
- test_a_rework_always_carries_the_head_being_fixed() @L77  _History holds only scored heads, each critique capped. The head being_
- **class _PR** @L100
    _An open PR at head ``sha`` that changes one code file._
- **class _Repo** @L117
- **class _Fix** @L121
    _A fix_fn that records each call's keyword arguments, and reports_
- _cand(model, key=None, **fields) @L135  _A configured model as llm_client._enumerate_candidates lists it, with_
- _configure(monkeypatch, *cands) @L145  _Make ``cands`` the configured models._
- _models(monkeypatch) @L152  _The configured models: an Opus-class one, an ordinary one and a_
- pr_state(monkeypatch) @L160  _Install one denied PR record with three scored rounds; returns it_
- test_the_attempt_cap_runs_one_rework_instead_of_handing_off(pr_state) @L171  _Strict 3-turn cloud cap: rework runs inside the 3-turn ceiling (e.g. on stall at_
- test_after_the_rework_the_cap_hands_off_saying_so(pr_state) @L194
- test_rework_limit_zero_hands_off_at_the_cap_as_before(pr_state) @L204
- test_only_a_rework_gets_the_top_tier(pr_state) @L213  _The floor comes from the rework, not from the critique or the deficit._
- test_a_rework_runs_on_the_opus_pool_whatever_the_attempt_count(pr_state) @L223  _From the first attempt on, a rework's pool is the Opus-class models,_
- test_a_rework_never_falls_back_to_a_premium_model(pr_state, monkeypatch, models, failed) @L242  _With only premium models left (none other configured, or the others_
- _real_keys(monkeypatch, *models) @L262  _Configure ``models`` with ModelKey tuples, as llm_client lists them_
- _pick(reqs, cands, first) @L270  _The model the real picker chooses under ``reqs``. ``first`` is in a_
- test_a_rework_never_reruns_a_model_that_already_failed(pr_state, monkeypatch) @L279  _Opus failed to produce a point fix, so pr_remediate recorded its name_
- test_a_rework_is_not_spent_on_a_model_the_fix_floor_bars(pr_state, monkeypatch) @L291  _Opus failed; of the rest, the fix allowlist (pr_fix_model_allowlist)_
- test_a_rework_that_did_no_work_is_given_back(pr_state, msg) @L306  _Lock contention and a barren reply are not a rework; the next scan_
- test_a_given_back_rework_is_announced_once_across_a_rescan(pr_state, monkeypatch) @L319  _Every scan rebuilds the record (record_pr_review). The notice stamp_
- test_a_stall_at_the_cap_never_hands_off_an_unused_premium_turn(pr_state, monkeypatch) @L342  _On the final allowed cloud turn (2/3) with the premium turn unused, a_
- test_a_rework_whose_models_cannot_be_listed_is_deferred_not_handed_off(pr_state, monkeypatch) @L360  _Models that cannot be listed say nothing about the rework pool_
- test_a_rework_no_model_can_run_is_not_counted(pr_state, monkeypatch, fields, config) @L388  _The pool is judged as the picker judges it at call time. Opus and gpt_
- test_a_rework_whose_models_are_cooling_down_is_deferred(pr_state, monkeypatch, models, who, reason) @L413  _A model in a timed cooldown will be back, so a rework only it can run_
- test_a_deferred_rework_waits_a_bounded_time(pr_state, monkeypatch) @L428  _A cooldown can re-arm on every retry, so a deferred rework waits at_
- test_a_rework_waits_for_a_cooling_opus_model(pr_state, monkeypatch) @L468  _A rework prefers the Opus-class models, as the last ordinary turn_
- test_a_rework_does_not_wait_for_a_model_removed_until_restart(pr_state, monkeypatch) @L487  _Opus removed until restart (dead_model) will not come back by_
- test_a_rework_with_no_model_at_call_time_is_given_back_within_the_barren_allowance(pr_state) @L500  _The pool can empty between judging it and the call_
- test_a_rework_judged_on_a_stale_record_is_not_taken_twice(pr_state) @L516  _maybe_auto_remediate judges the rework before auto_remediate_pr holds_
- test_a_second_worker_cannot_take_or_give_back_a_running_rework(pr_state) @L526  _Two workers judge the rework before either reserves it. The second one_
- test_a_rejected_rework_is_spent_so_it_never_loops(pr_state) @L569  _Rule 10.3: a rework the panel rejected changed nothing; it is not run_
- test_a_promotion_pr_is_never_reworked(pr_state) @L581
- remediate_calls(monkeypatch) @L590  _maybe_auto_remediate's calls to auto_remediate_pr, by keyword arguments._
- test_a_stall_runs_a_rework_once_per_head(pr_state, remediate_calls) @L598  _Thrash with budget left is a rework, not a skip; a re-scan of the head_
- test_progress_resumes_ordinary_remediation(pr_state, remediate_calls) @L613
- test_a_stall_after_the_rework_hands_off_saying_so(pr_state, remediate_calls) @L619
- test_rework_limit_zero_skips_a_stall_as_before(pr_state, remediate_calls) @L627
- test_a_rework_still_respects_every_containment_gate(pr_state, remediate_calls, fields, config) @L642  _Guardrail latch, kill switch, target met, exhausted latch: thrash never_
- test_a_rework_still_to_run_holds_the_merge(pr_state, monkeypatch) @L650  _remediation_pending holds auto-merge while a consolidated rework is_
- _files(*paths) @L687  _The PR's changed files as pr.get_files() lists them._
- test_a_docs_only_pr_is_never_held_for_remediation_that_skips_it(pr_state, stalls) @L694  _maybe_auto_remediate never fixes a docs-only PR_
- **class ReworkHarness** @L709 `(Harness)`
    _The fix_one_pr harness with a review_history on the PR record, which_
- test_the_rework_prompt_carries_every_round() @L734  _Every round's critiques from both panels, oldest first, with the score_
- test_the_rework_prompt_gives_a_scored_head_its_full_critique() @L756  _The head being fixed is the last scored round, whose stored critique_
- test_an_ordinary_fix_prompt_is_unchanged() @L777
- test_a_rework_is_of_the_code_not_the_description() @L784  _A description objection diverts an ordinary fix to fix_pr_description;_
- **class _NoModelHarness** @L793 `(ReworkHarness)`
    _A rework whose picker finds no model it may use._
- test_a_rework_with_no_model_stops_at_once_and_says_so() @L804  _fix_one_pr returns fix_failures.NO_MODEL on the first escalation,_

### `tests/test_processed_transactions` -- `tests/test_processed_transactions.py`

_LOC~1124 · funcs 96 · classes 2 · methods 3 · lambdas 109 · calls 746 · fan-in 0 · fan-out 9_

- history(tmp_path, monkeypatch) @L29  _Use the imported production store and publisher, never an in-memory saver._
- seed(data) @L39  _Seed through the actual transaction so counters and feed start committed._
- assert_view() @L47  _Check all derived buckets against the actual committed history._
- test_write_only_lock_negative_control_loses_an_acknowledged_record(history) @L62  _Legacy full replacements still demonstrate why serializing only saves fails._
- test_concurrent_updates_keep_cross_records_fields_and_increments(history) @L72
- test_publication_is_inside_transaction_lock_and_cannot_regress(history, monkeypatch) @L92
- test_corrupt_authority_blocks_mutator_raw_clear_and_view_refresh(history, bad, location) @L121
- test_unreadable_primary_is_not_treated_as_missing(history, monkeypatch) @L147
- test_cwd_authority_is_preserved_when_primary_fails_then_migrates(history, monkeypatch) @L159
- test_existing_primary_failure_never_writes_ignored_fallback(history, monkeypatch) @L177
- test_both_missing_and_both_write_failures_propagate(history, monkeypatch) @L191
- test_callback_serialization_replace_failures_leave_disk_and_view(history, monkeypatch) @L203
- test_noop_validates_without_writing_and_snapshot_results_are_detached(history, monkeypatch) @L222
- test_legacy_list_and_optional_record_fields_remain_supported(history) @L235
- test_real_field_patch_replacement_retry_delete_and_clear(history) @L245
- test_worker_network_window_cannot_replay_or_resurrect(history) @L265
- test_shipped_observation_is_not_applied_to_a_different_pr(history, monkeypatch) @L284
- test_verification_rechecks_existing_status_and_timer(history, monkeypatch, change) @L297
- request(issue_id) @L327  _Minimal async route request._
- test_async_failed_local_commit_has_no_background_side_effect(history, monkeypatch, route) @L335
- test_external_success_then_local_failure_is_truthful_and_does_not_dispatch(history, monkeypatch, route) @L347
- test_operator_action_cannot_change_an_actively_published_issue(history, monkeypatch, route) @L370  _A visible publication still being completed must not lose an operator action._
- test_batch_claims_are_atomic_across_numeric_and_case_aliases() @L402  _Competing batches cannot partially claim or bypass the same GitHub identity._
- operator_remote(monkeypatch) @L430  _Use a stateful fake GitHub issue for actual operator-route workflows._
- test_operator_alias_cannot_bypass_the_active_pipeline_claim(history, operator_remote, route) @L450  _The actual route must conflict with the scanner's canonical numeric identity._
- test_reopen_releases_its_action_claim_before_the_new_fix_starts(history, monkeypatch, operator_remote) @L463  _A successfully admitted Reopen cannot reject its own immediate re-fix._
- test_reopen_thread_failure_retains_the_recorded_intent_without_a_claim(history, monkeypatch, operator_remote) @L484  _Failure to queue after the reopen must report its real partial outcome._
- test_actual_publication_wait_rejects_resolve_until_all_completion_writes_finish(history, monkeypatch, operator_remote, failure) @L501  _Pause the actual publication tail at fan-out, then sign off after its release._
- test_cancelled_resolve_keeps_its_claim_until_the_sync_workflow_finishes(history, monkeypatch, operator_remote) @L538  _Disconnecting an HTTP waiter must not admit a conflicting operator action._
- test_operator_remote_failure_and_deleted_issue_release_the_claim(history, monkeypatch, operator_remote, route, error, status) @L583  _Every remote failure exit must allow a later operator attempt._
- test_operator_missing_token_releases_the_claim(history, monkeypatch, route) @L599  _Pre-network validation failure cannot strand an admitted action._
- test_dismissal_thread_failure_reports_the_partial_clear_and_releases_all_claims(history, monkeypatch, route, failure) @L613  _Failed ownership transfer must not leave an accepted-looking background job._
- test_bulk_failed_write_releases_the_current_batch_without_clearing_it(history, monkeypatch, route) @L637  _Real persistence failure rolls back every reversible admission reservation._
- test_busy_bulk_action_does_not_partially_claim_or_clear_the_other_rows(history, route) @L661  _One active row refuses the whole operation without releasing its owner._
- test_dismissal_owns_the_issue_through_every_background_retry(history, monkeypatch, exhausted) @L683  _A removed history row cannot be re-fixed while its GitHub close is running._
- test_bulk_background_close_keeps_alias_claims_until_its_last_effect(history, monkeypatch, failed) @L721  _Fresh raw row IDs stay scoped while duplicate identities release only once._
- test_bulk_clear_background_ids_are_the_committed_removed_set(history, monkeypatch) @L745
- test_pipeline_nonactionable_keeps_fresh_budget_and_handoff(history, monkeypatch) @L759
- test_pipeline_storage_failure_is_not_rewritten_or_sent_to_another_model(history, monkeypatch) @L776
- test_actual_pipeline_replacements_use_fresh_retained_fields(history, name, status) @L798  _Run the actual nested callbacks, not approximations of their record formats._
- test_feature_early_storage_failures_keep_tuple_contract_and_stop_dispatch(history, monkeypatch, path) @L829  _Both early build exits precede the normal build try/except._
- test_already_fixed_external_close_then_storage_failure_returns_false(history) @L848
- test_real_build_error_and_failed_failure_recording_are_both_reported(history, monkeypatch) @L860
- test_full_feature_path_reports_known_pr_when_final_disk_commit_fails(history, monkeypatch, caplog, existing) @L873  _Run the full production build with fake external I/O and real failed history I/…_
- test_actual_fix_publication_tail_preserves_known_outcome_on_disk_failure(history, monkeypatch, caplog, kind) @L943  _Run actual publication/record/outer-handler statements, not a copied callback._
- owned_sources(root) @L1046  _Use Git ownership, not directory recursion into CI dependency checkouts._
- assert_history_writers(root) @L1061  _Reject alternate history writers and stale application-view publication._
- test_source_guard_no_raw_production_savers_or_stale_view_publication() @L1096
- test_source_guard_ignores_nested_untracked_foreign_checkout_but_catches_owned(tmp_path) @L1100  _A CI dependency clone must never enlarge the owning repository's guard._

### `tests/test_docs_prs_not_gated` -- `tests/test_docs_prs_not_gated.py`

_LOC~473 · funcs 46 · classes 2 · methods 2 · lambdas 1 · calls 188 · fan-in 0 · fan-out 4_

- decide() @L35
- _cfg(**over) @L50
- _rec(**over) @L65
- _meta(**over) @L73
- _files(*paths) @L80
- test_docs_pr_merges_despite_panel_rejection(decide) @L98
- test_docs_pr_merges_despite_low_confidence(decide) @L105
- test_docs_pr_merges_when_panel_could_not_run(decide) @L111  _If the panel's opinion isn't a gate for docs, its absence isn't either._
- test_recognised_doc_shapes_bypass(decide, paths) @L121
- test_reason_explains_why_it_cleared(decide) @L127
- test_mixed_docs_and_code_is_still_gated(decide) @L136  _One .py alongside the .md means behaviour may change — full gate._
- test_code_only_pr_is_still_gated(decide) @L144
- test_absent_changed_files_does_not_bypass(decide) @L151  _A caller with only path strings cannot prove docs-only — fail closed._
- test_empty_changed_files_does_not_bypass(decide) @L159
- test_bypass_can_be_turned_off(decide) @L164
- test_operator_removing_docs_from_allowlist_restores_the_gate(decide) @L172  _feature_automerge_allowlist is the operator's narrowing control; dropping_
- test_docs_pr_into_main_is_still_refused(decide) @L185  _Merges into the release branch are owner-only, at any confidence._
- test_docs_pr_with_a_secret_is_still_blocked(decide) @L194  _Tier-1 findings catch a credential committed into a .md — docs bypass_
- test_docs_pr_with_tier1_warning_is_still_blocked(decide) @L203
- test_docs_pr_under_release_lock_is_still_held(decide) @L208
- test_docs_pr_touching_a_boundary_is_still_blocked(decide) @L215
- test_structural_gates_still_apply_to_docs(decide, meta_over, expected) @L232
- test_paused_and_blackout_still_apply_to_docs(decide, flags) @L240
- test_kill_switches_still_apply_to_docs(decide, kill) @L247
- test_already_merged_docs_pr_is_idempotent(decide) @L253
- test_docs_bypass_refuses_when_record_is_for_a_different_head(decide) @L264  _rec["errors"]/["warnings"] being 0 is indistinguishable from "Tier-1_
- test_docs_bypass_refuses_when_no_record_exists_yet(decide) @L274  _The empty-dict rec a caller falls back to (no record at all) must not_
- test_docs_bypass_still_clears_when_head_matches(decide) @L282
- test_docs_bypass_freshness_check_is_a_noop_without_head_sha(decide) @L288  _Callers that don't pass pr_meta["head_sha"] (e.g. older/other call_
- test_docs_bypass_reason_is_honest_when_panel_could_not_run(decide) @L296  _Don't claim "reviewed" in the merge reason when the panel(s) never_
- test_docs_bypass_reason_names_the_one_panel_that_ran_when_panel_2_waits(decide) @L307  _A panel 2 waiting on panel 1's Approve did not review the diff either;_
- test_docs_bypass_reason_still_says_reviewed_when_panel_ran(decide) @L316
- test_awaiting_local_from_an_older_head_does_not_block_the_new_head(decide) @L327  _The race: the record was rebuilt at head B, then a remediation at head A_
- test_awaiting_local_without_origin_fails_closed_even_when_rec_head_differs(decide) @L336  _An unknown origin is never guessed from rec.head: the record may have been_
- test_a_durable_local_hold_or_in_flight_marker_refuses_the_merge(decide, marker) @L347  _A durable marker means a local fix may still be running or is unacknowledged._
- test_awaiting_local_with_origin_equal_to_the_head_still_holds(decide) @L355
- test_local_wait_with_unknown_current_head_fails_safe(decide, status) @L364  _No current head means no proof the wait is stale: refuse._
- test_unknown_or_unavailable_dispatch_holds_at_a_different_head(decide, status) @L374  _Unknown dispatch and local_unavailable are not undispatched waits, so a_
- **class _PR** @L388
- **class _Repo** @L401
- remediate_calls(monkeypatch) @L406
- test_docs_only_pr_is_not_remediated(remediate_calls) @L421
- test_code_pr_is_still_remediated(remediate_calls) @L429
- test_mixed_pr_is_still_remediated(remediate_calls) @L435
- test_docs_skip_can_be_turned_off(remediate_calls) @L442
- test_unreadable_files_fall_through_to_remediation(remediate_calls) @L449  _The docs check is an optimisation, not a gate — if it can't run, behave_
- test_existing_remediation_guards_still_win(remediate_calls, monkeypatch) @L457
- test_a_stalled_pr_is_not_remediated(remediate_calls, monkeypatch) @L466

### `tests/test_mission_control` -- `tests/test_mission_control.py`

_LOC~614 · funcs 47 · classes 0 · methods 0 · lambdas 14 · calls 280 · fan-in 0 · fan-out 6_

- _ago(hours, iso=True) @L18
- _pr(number, hours=1, **kw) @L23
- test_open_prs_split_between_a_person_and_appbuilder() @L28
- test_unresolved_local_pr_request_needs_operator(field) @L61
- test_dashboard_renders_local_hold_action(monkeypatch) @L68  _The operator can identify and acknowledge an unresolved request._
- test_issues_route_by_status_and_only_recent_finishes_count() @L83
- test_failed_qa_shows_the_headline_not_the_test_log() @L115
- test_incomplete_publication_shows_its_actual_phase_and_completion_error() @L122  _A published fix shows its true phase; a completion error is appended._
- test_dashboard_exposes_unknown_pr_artifacts_without_claiming_an_applied_fix(monkeypatch) @L130  _Render the new phase through the real template and keep remote errors escaped._
- test_dashboard_renders_attention_with_actions_and_api(monkeypatch) @L149
- test_self_clearing_holds_match_the_wording_pr_review_writes() @L172
- test_first_merge_or_deny_stamps_outcome_at(monkeypatch) @L178
- test_exhausted_panel_retries_wait_on_a_person_and_requester_questions_stay_in_flight() @L191
- test_approving_a_pr_swaps_in_a_delegated_merge_button() @L213
- test_re_evaluate_accepts_a_feature_waiting_on_its_requester(monkeypatch) @L221
- test_a_later_hold_beats_an_old_auto_merge_approval_and_off_switches_read_as_review() @L234
- test_not_applicable_holds_match_the_wording_pr_review_writes() @L249
- test_release_lock_blackout_and_approved_improving_are_appbuilders() @L255
- _states(steps) @L270
- tasks(monkeypatch) @L275  _A clean active_tasks store for the progress hooks._
- test_fix_task_before_the_panels_marks_triage_done_and_fix_current(tasks) @L281
- test_tests_after_review_keep_the_review_step_done(tasks) @L292
- test_a_retry_attempt_forgets_the_steps_the_last_attempt_failed(tasks) @L300
- test_a_task_with_no_recorded_stage_takes_it_from_its_phase_name() @L309
- test_single_repo_pr_scan_shows_the_pr_without_a_repo_counter(tasks) @L316
- test_now_line_joins_the_scan_scope_and_falls_back_to_the_model_stream() @L331
- test_model_chain_lists_each_model_once_in_order(tasks) @L338
- test_a_new_subject_starts_a_fresh_stage_and_model_history(tasks) @L346
- test_ci_checks_seen_are_cached_for_the_dashboard(monkeypatch) @L354
- test_ci_since_is_kept_while_its_state_is_unchanged(monkeypatch) @L364
- test_time_in_state_restarts_when_ci_changes_the_now_line() @L377
- test_tests_step_tells_unread_ci_from_no_checks_and_from_passed(ci, state) @L394
- test_each_open_pr_state_maps_to_its_step_and_now_text(pr, ci, step, now_text) @L421
- test_each_issue_in_flight_maps_to_its_step_and_now_text(status, step, now_text) @L436
- test_a_fix_committed_without_a_pr_never_shows_a_pr_step(tasks) @L444
- test_running_items_and_finished_prs_are_not_in_flight() @L452
- test_time_in_state_resets_only_when_the_state_changes() @L459
- test_kpis_compare_weeks_and_take_the_median_fix_time() @L479
- test_attention_labels_fit_the_state() @L496
- test_ci_chip_is_green_only_when_every_check_passed(ci, chip) @L525
- test_promotion_lanes_show_the_open_promotion_and_the_last_one() @L529
- test_promotion_prs_are_found_by_their_promote_branch(head, base, route) @L557
- test_next_poll_pill_text() @L561
- test_in_progress_counts_running_in_flight_and_needs_you_apart(subject, running, waiting) @L572
- _function(path, func) @L582  _(ast node, source) of function `func` in `path` (pr_review and fix_engine canno…_
- test_fix_engine_records_pr_only_when_a_pr_is_opened() @L590
- test_a_cached_pr_rescan_records_the_review_and_pr_stages() @L606

### `tests/test_panel_allowlist` -- `tests/test_panel_allowlist.py`

_LOC~526 · funcs 45 · classes 8 · methods 12 · lambdas 14 · calls 235 · fan-in 0 · fan-out 0_

- **class _NoLog** @L37
- **class _RecLog** @L42
- **class _AiSpendOpen** @L53
    _ai_spend stub: the spend gate is open, so no review ever holds._
- _load_fix_engine(extra_ns=None) @L65
- _cand(provider, model, tier='cheap', max_complexity='large') @L81
- _production() @L91
- **class _FakeLlm** @L102
- _engine(candidates, **extra) @L142
- _models(panel) @L149
- test_model_allowed_true(model) @L157
- test_model_allowed_false(model) @L165
- test_model_allowed_empty_patterns_is_false() @L170
- test_is_local_provider_true(provider) @L176
- test_is_local_provider_false(provider) @L181
- test_panel_allowlist_parsing() @L186
- test_default_allowlist_seats_only_opus_no_backfill() @L198
- test_second_allowlisted_model_joins_panel() @L203
- test_empty_allowlist_keeps_legacy_picker() @L209
- test_custom_allowlist_seats_only_that_model() @L216
- test_local_candidates_are_never_auto_backfilled() @L223
- test_local_candidate_is_selectable_when_explicitly_allowlisted(provider) @L240
- test_panel_does_not_infer_local_opt_in_from_model_patterns(config) @L255  _Default, disabled and wildcard policies do not explicitly select local seats._
- test_local_backfill_does_not_run_when_frontier_alone_reaches_minimum() @L263
- test_no_local_candidates_leaves_panel_short_no_crash() @L275
- test_short_panel_with_only_local_candidates_seats_none() @L286
- _fallback_mix() @L300
- test_cloud_frontier_fallback_returns_non_local_allowlisted_candidate() @L308
- test_cloud_frontier_fallback_none_when_all_allowlisted_excluded() @L314
- test_cloud_frontier_fallback_none_when_no_allowlisted_candidate_exists() @L320
- test_cloud_frontier_fallback_none_when_allowlist_empty() @L325
- test_reviewer_vote_fallback_only_when_allowed(allow_fallback, expect_models, escalated) @L335  _A ladder seat (allow_fallback=False) retries its own model, never another one._
- test_openrouter_is_never_seated_or_used_as_cloud_fallback() @L358  _OpenRouter models are not reviewers: not picked (allowlisted or not) and not an…_
- test_openai_compatible_openrouter_url_is_not_a_reviewer(url, seated) @L375  _provider=openai with an OpenRouter base_url is not seated or used as fallback; …_
- _boom(*a, **k) @L386
- test_review_fix_no_allowlisted_model_queues_for_retry() @L390
- test_review_fix_empty_allowlist_never_uses_unpinned_default_reviewer() @L398  _No panel and no allowlist: an unpinned Default Reviewer could land on_
- test_review_fix_holds_when_spend_gate_closed() @L408  _The only allowlisted candidate is gate-blocked: review_fix HOLDs (the gate_
- test_review_fix_success_reports_panel_models() @L430
- test_reviewer_name_includes_model_and_round_trips_tag_regex() @L443
- test_reviewer_name_without_model_uses_provider() @L452
- _load_pr_review() @L457
- _review(**extra) @L469
- test_single_reviewer_notice_rendered_only_for_panel_of_one() @L477
- test_a_partial_panel_names_its_failed_reviewers_in_the_comment() @L486  _review_fix drops a failed seat from `reviews`; the comment must still_
- test_a_panel_that_must_retry_still_names_every_seat_in_the_comment() @L507  _A partial panel that is not unanimous returns queue_for_retry; its_

### `tests/test_escalation_titles` -- `tests/test_escalation_titles.py`

_LOC~636 · funcs 43 · classes 21 · methods 36 · lambdas 9 · calls 245 · fan-in 0 · fan-out 0_

- _summary_fn() @L13
- test_skips_boilerplate_headers() @L33
- test_strips_markdown_from_problem_line() @L37
- test_empty_analysis() @L42
- test_rule_lines_are_skipped() @L46
- _recent_fn() @L51
- test_post_deploy_watch_lists_recent_commits_on_the_deployed_branch() @L61
- _fns(*names) @L81
- test_same_fault_in_two_slices_gets_the_same_signature() @L101  _The sentinel's prose differs on every run (lm#1800, #1802, #1809, ...);_
- test_slice_without_errors_has_no_signature() @L109
- test_operational_faults_are_recognised() @L114
- test_code_faults_still_go_to_the_fixer() @L131
- test_operational_faults_found_beyond_the_masked_title() @L141  _The 90-char masked title hides "403" and cuts "timed out"; the raw first_
- test_slow_response_findings_are_ops_but_call_rate_and_slow_pages_go_to_the_fixer() @L161  _A slow or timing-out command is a slow remote agent (owner rule): ops-alert, no…_
- test_code_faults_stay_with_the_fixer_on_all_inputs() @L176
- **class _Label** @L185
- **class _Issue** @L190
- _filer(issue) @L208  _file_escalated_issue wired to fakes that return ``issue`` as the dedup match._
- test_operational_match_on_an_existing_issue_moves_it_to_ops_alert() @L234  _lm#1739/lm#1826 kept automated-fix after an operational repeat, so the_
- test_operational_findings_are_dismissed_unless_the_switch_is_off() @L254  _An environment fault (netbox#292) is closed and suppressed, not left open for t…_
- test_dismiss_ops_alert_closes_only_issues_ab_marked_as_ops() @L264
- test_performance_repeat_on_an_ops_alert_issue_moves_it_to_the_fixer() @L328
- test_slow_findings_switch_off_sends_a_slow_command_repeat_to_the_fixer() @L340  _slow_findings_to_ops=False: a repeat of a slow-command finding sitting in ops-a…_
- test_performance_repeat_keeps_a_no_code_change_handoff_in_ops_alert() @L352
- _handoff(monkeypatch, issue, ensured=None, created=True) @L361
- test_no_code_change_handoff_creates_the_label_and_marks_the_issue(monkeypatch) @L371
- test_no_code_change_handoff_is_false_when_the_label_cannot_be_added(monkeypatch) @L380
- test_no_code_change_handoff_fails_when_the_label_cannot_be_created(monkeypatch) @L390
- test_no_code_change_handoff_is_true_when_a_landed_write_raised(monkeypatch) @L397
- test_no_code_change_handoff_is_true_while_ops_alert_is_on_even_if_the_fixer_label_stays(monkeypatch) @L408
- test_no_code_change_handoff_keeps_an_operators_newer_body(monkeypatch) @L418
- test_no_code_change_handoff_is_false_when_the_marker_is_gone_at_the_reread(monkeypatch) @L429
- test_no_code_change_handoff_is_false_when_the_lane_cannot_be_reread(monkeypatch) @L437
- test_no_code_change_handoff_writes_nothing_else_when_the_marker_write_fails(monkeypatch) @L445
- test_reclassify_moves_only_ab_filed_performance_findings() @L455  _Old ops-alert performance findings that never recur (lm#1929) still reach the f…_
- test_reclassify_moves_by_design_findings_from_the_fixer_to_ops() @L493
- **class _FakeIssue** @L540
    _A GitHub issue whose writes can fail before or after they land (add_fail/close_…_
- _dismiss(issue) @L574
- test_dismiss_no_code_change_labels_and_closes() @L580
- test_dismiss_outcome_is_read_back_from_github_state() @L586
- test_dismiss_rolls_back_when_the_read_back_fails() @L605
- test_dismiss_keeps_the_label_when_the_close_may_have_landed() @L617
- test_dismiss_leaves_an_issue_a_person_already_closed() @L633

### `tests/test_premium_escalation` -- `tests/test_premium_escalation.py`

_LOC~427 · funcs 44 · classes 1 · methods 1 · lambdas 2 · calls 146 · fan-in 0 · fan-out 2_

- **class _Reqs** @L24
- _fake_fix_engine(monkeypatch, premium_models=('claude-fable-5.1', 'gpt-6-astra')) @L34  _Stand in for fix_engine, which cannot be imported in the test env._
- _resolve(model, config=None) @L60
- test_premium_models_are_not_priced_as_cheap(model) @L67  _The regression that matters: falling through to the copilot "*" rule_
- test_astra_outranks_the_generic_gpt6_rule() @L75
- test_premium_ranks_above_opus() @L80  _prefer_capable must reach for these ahead of Opus, not behind it._
- test_rules_are_seeded_into_an_already_persisted_registry() @L87  _A config with its own model_registry never reads DEFAULT_MODEL_RULES,_
- test_seeding_is_idempotent_and_never_overrides_an_operator_rule() @L96
- test_ordinary_turn_excludes_premium(monkeypatch) @L114
- test_opus_last_turn_still_excludes_premium(monkeypatch) @L122  _The Opus rung must not become a back door into the premium tier._
- test_premium_turn_narrows_to_premium(monkeypatch) @L130
- test_premium_turn_does_not_also_apply_the_opus_narrowing(monkeypatch) @L139  _Applying both would exclude every premium model and empty the pool._
- test_tried_model_is_still_excluded_on_a_premium_turn(monkeypatch) @L148
- test_broken_fix_engine_does_not_stop_the_retry(monkeypatch) @L155
- test_premium_budget_defaults_to_one() @L173
- test_premium_budget_is_clamped(raw, expected) @L180
- test_premium_turn_available_only_until_the_budget_is_spent() @L184
- test_premium_turn_can_be_disabled() @L191
- test_premium_turn_tolerates_a_junk_counter() @L196
- test_exhausted_gate_grants_the_premium_turn_then_stops() @L201  _Premium escalation is available inside the 3-turn cap (turn 3/3) and stops hard…_
- test_record_pr_review_source_carries_the_counter() @L220  _Source-level guard: record_pr_review REBUILDS the record from a fixed_
- _auto_remediate_source() @L236  _Source of the work auto_remediate_pr runs: _remediate, which it calls_
- test_every_record_write_persists_the_counter() @L246
- test_charge_is_keyed_on_the_model_actually_used() @L252
- test_premium_turn_is_gated_on_the_ordinary_budget_being_spent() @L257
- test_premium_flag_reaches_the_requirements_builder() @L265
- test_can_remediate_gate_honours_the_premium_turn() @L270
- _fix_engine_ns() @L287  _fix_engine cannot be imported here (it pulls in main.py), so lift the_
- _save(pairs, base_config=None) @L312
- test_premium_budget_is_saved_from_the_form() @L319
- test_premium_budget_can_be_switched_off_from_the_form() @L324
- test_premium_budget_is_clamped_on_save(raw, expected) @L333  _A typo here is a bill, not a bug -- the form must not persist it._
- test_premium_allowlist_is_saved_from_the_checkboxes() @L339
- test_premium_allowlist_accepts_globs_from_the_text_field() @L346
- test_premium_allowlist_merges_and_dedupes_both_inputs() @L351
- test_clearing_every_box_disables_the_reservation_deliberately() @L357  _Empty is a real, reachable choice -- but only reachable deliberately,_
- test_saved_allowlist_is_what_fix_engine_reads() @L365  _Pin the key: a form that writes a name the policy never reads would_
- test_defaults_cover_the_models_the_operator_called_top_tier() @L375
- test_settings_get_pre_ticks_the_effective_allowlist() @L383  _The GET must render defaults ticked. Without it, saving any unrelated_
- test_the_fix_floor_admits_the_premium_tier() @L397  _Regression: _premium_fix_exclusions(want_premium=True) keeps every_
- test_an_operator_named_premium_model_is_admitted_to_write() @L411  _Settings lets the operator name ANY model premium; the write bar must_
- test_widening_the_write_bar_does_not_widen_the_panel() @L420

### `az_console` -- `az_console.py`

_LOC~1081 · funcs 41 · classes 0 · methods 0 · lambdas 0 · calls 254 · fan-in 7 · fan-out 0_

- vet_az_args(argv, allow_mutation=False) @L64  _Vet an `az` argv (WITHOUT the leading 'az'). Returns (ok, reason)._
- _unquoted_chars(cmd) @L192  _The characters of cmd that bash sees outside single or double quotes_
- _glob_words(cmd) @L211  _The shell words of cmd (raw text) that hold an unquoted glob character_
- _glob_word_ok(word) @L246  _True if an unquoted glob word is a quote-free path under an open root._
- _secret_component(part) @L256  _True if one path component looks like it names a secret._
- _read_path_ok(path, open_only=False) @L263  _(ok, reason) for a path a content reader would print as root._
- _vet_read_operands(binary, args, open_only=False) @L297  _Check every path a content reader is given, as an operand or as an_
- _long_opt_hits(tok, names) @L318  _True if tok is a GNU long option equal to, or abbreviating, one of names._
- _short_cluster(tok) @L328  _Letters of a single-dash option cluster (`-tlnp` -> 'tlnp'), else ''._
- _refuse_opt(binary, tok, what) @L335  _Standard refusal for an option that is not allowed in read-only mode._
- _fetch_target_ok(tok) @L351  _True if a curl URL argument points at loopback. Anything else can_
- _vet_fetch_targets(binary, targets) @L357  _Every URL must be loopback, and there must be at least one._
- _vet_curl(binary, args) @L378  _curl: allowlisted flags only, loopback URLs only._
- _vet_container(binary, args) @L416  _docker: a read-only subcommand first, no global options (-H points the_
- _vet_env(binary, args) @L438  _env: only a bare print of the environment. Any other option can run a_
- _vet_systemctl(binary, args) @L461  _systemctl: allowlisted options, and the verb (first positional) must_
- _vet_service(binary, args) @L493  _service: exactly `service <name> status` or `service --status-all`._
- _vet_journalctl(binary, args) @L511  _journalctl: refuse the options that change the journal or write a file._
- _vet_sort(binary, args) @L519  _sort: refuse -o (write), -T (temp files), --compress-program (exec) and_
- _vet_uniq(binary, args) @L530  _uniq: a second file operand is an OUTPUT file, so allow at most one._
- _vet_grep(binary, args) @L558  _grep/egrep: a recursive search only under the open roots, since it would_
- _vet_files0(binary, args) @L573  _du/wc: --files0-from reads file names from a file and echoes them in_
- _vet_ip(binary, args) @L590  _ip: `ip [opts] <object> [show|list|get …]`. Refuses add/del/set/flush,_
- _vet_date(binary, args) @L615  _date: print-only options. -s sets the clock and -f prints another_
- _vet_hostname(binary, args) @L638  _hostname: print options only. A bare name or -F sets the hostname._
- _vet_ss(binary, args) @L646  _ss: refuse -K (kills sockets), -D (writes a file) and -F (reads one)._
- _ps_value_ok(kind, val) @L678  _True if a ps option value always parses: a field list (an optional_
- _ps_strict_parse(args) @L692  _Parse ps args with the strict SysV grammar. Returns (letters, kinds,_
- _vet_ps(binary, args) @L736  _ps: refuse anything that could print process environments (see above)._
- _vet_dig(binary, args) @L766  _dig: refuse -f (batch file, echoed in errors) and -k (reads a key file),_
- _vet_ping(binary, args) @L782  _ping: allowlisted flags and bounded -c/-W/-w/-s/-t values only._
- _vet_find(binary, args) @L809  _find: refuse actions that run commands, write files or echo a file._
- vet_shell_command(cmd, allow_mutation=False) @L832  _Vet a shell command to run ON an LM VM. Returns (ok, reason). In_
- azure_enabled(config) @L936  _Return True when the operator has enabled chat access to Azure._
- _login_helper(config) @L941  _Return the path of the secretless az login helper (configurable)._
- _resource_group(config) @L946  _Return the name of the Azure resource group holding the LM servers (default "LM…_
- _ensure_login(config, timeout=60) @L951  _Run the secretless login helper so the subsequent az call has a valid SP_
- _cap(text, limit=12000) @L972  _Return text capped at limit characters, marking when it was truncated._
- run_az(argv, config, timeout=120) @L979  _Run a vetted `az` control-plane command. `argv` is the arg list AFTER_
- resize_vm(vm, size, config, timeout=900) @L1012  _Resize one LM VM (Platform Auto Scale's only change). It is a separate_
- run_server_shell(vm, cmd, config, timeout=180) @L1039  _Run a vetted shell command ON one LM VM via `az vm run-command invoke`._

### `fleet_checks` -- `fleet_checks.py`

_LOC~1036 · funcs 43 · classes 0 · methods 0 · lambdas 15 · calls 562 · fan-in 5 · fan-out 0_

- _added(patch) @L84  _Added lines of a unified diff, without the '+' marker._
- _new_side(patch) @L94  _The new-file view of each hunk: (is_added, text) for '+' and ' ' lines._
- _f(level, title, detail) @L108  _Build one finding._
- _short(repo_full_name) @L113  _'owner/lm' -> 'lm'._
- _live(files) @L118  _Changed, non-removed files (capped)._
- _parse(text) @L125  _ast.parse without SyntaxWarnings (e.g. a bad escape in the scanned file)_
- check_vault_secrets(files, repo_full_name='', vault_repos=('lm',)) @L135  _A new secret field must go through the Credential Vault (hub repos)._
- check_storage_format(files) @L194  _JSON (or variants) only: no SQLite/ORM; YAML/CSV/XML need a reason._
- check_dependencies(files) @L230  _Fewest dependencies, and no npm anywhere._
- check_hardcoded(files) @L249  _No lab hostnames or lab IPs in source._
- check_docstrings(files) @L266  _Every new Python function gets a docstring._
- check_ssrf(files) @L305  _Outbound URLs taken from a request must pass safe_external_url._
- check_tenant_scope(files, repo_full_name='', scoped_repos=('lm',)) @L321  _New hub routes must be tenant-scoped or admin-guarded._
- check_js_syntax(items) @L344  _``node --check`` each (path, text) pair; skipped when node is missing._
- _removed(patch) @L374  _Removed lines of a unified diff, without the '-' marker._
- _added_rows(patch) @L380  _(new-file line number, text) of each added line in a unified diff._
- _added_linenos(patch) @L396  _New-file line numbers of the added lines in a unified diff._
- check_webui_ratchet(files, repo_full_name='') @L409  _lm WebUI: no net new escapeHtml calls, inline handlers or window globals._
- _in_attribute(prefix) @L435  _True when the text before a match leaves an attribute value open (x="..., x='..…_
- check_ui_uuids(files) @L444  _WebUI text shows human names, never UUIDs/ids (attributes and URLs are fine)._
- check_first_pick(files) @L473  _No 'first site / first tenant' fallbacks (tenant leaks); first-spoke picks get …_
- check_secret_logging(files) @L509  _Log calls must not print secret values._
- check_async_blocking(items) @L543  _No blocking calls added directly inside ``async def`` (items: path, text, added…_
- check_full_files(files, fetch) @L582  _Rules that need whole files at the new revision: node --check and_
- _repo_defs(repo_path) @L593  _{normalised body dump: [(path, name)]} for every function in the repo (>= 4 sta…_
- check_copies_and_dead_code(repo_path, files) @L618  _Worktree only: new functions that copy an existing one, or that nothing calls._
- check_js_comments(files) @L665  _Every new WebUI/JS function has a comment (// or JSDoc) just above it._
- check_step_comments(files) @L696  _New Python functions longer than ~15 code lines have at least one step comment._
- check_docs_updated(files) @L747  _User-visible additions (new routes, new WebUI pages, new form fields) come with…_
- _docstring_lines(text) @L781  _Line numbers inside the docstrings of Python source (none if it doesn't parse)._
- _code_lines(name, patch, text=None) @L796  _How many added lines are code: not blank, not a comment and, in Python,_
- check_change_scope(files, head_ref=None, fetch=None) @L812  _A note when a change is over the review scope budget: source files that_
- check_fleet_rules(files, repo_full_name='', head_ref=None, config=None) @L842  _Run every diff rule; returns findings (never raises)._
- local_diff_files(repo_path, base=None) @L869  _File-like objects for a worktree's uncommitted changes (incl. new files),_
- check_worktree(repo_path, repo_full_name='', config=None, base=None, head_ref=None) @L893  _All rules on a local worktree's uncommitted changes (or the commits since_
- gate(repo_path, repo_full_name, config) @L922  _Correction feedback for a worktree's blocking rule breaches._
- rules_text() @L936  _The fleet rules for prompts: ``.github/fleet-rules.md``, the copy that_
- rules_digest(max_chars=0) @L950  _A short form of the fleet rules for small local coders: section headings_
- blocking(findings) @L990  _Findings that must be fixed before AB pushes (errors and warnings)._
- as_feedback(findings) @L995  _Render findings as correction feedback for the model._
- main(argv=None) @L1001  _CI entry point: run every rule on the commits since --base, print GitHub_

### `log_scan` -- `log_scan.py`

_LOC~2360 · funcs 43 · classes 0 · methods 0 · lambdas 3 · calls 733 · fan-in 11 · fan-out 3_

- _log_ts(entry) @L47  _The leading timestamp of a log entry's line, or "" if it has none (used to sort…_
- _module_log_path(module) @L54  _Path of the mirror file for a module, with the name made filesystem-safe._
- _persist_hub_logs(raw_logs) @L63  _Append each pulled line to ``<HUB_LOG_DIR>/<module>.log``, skipping_
- _count_lines(path) @L126  _Count the lines in a file by reading it in 1 MB binary chunks._
- _tail_lines(path, n) @L133  _Last n lines of path, reading only the end of the file._
- _prune_stale_hub_logs(now=None) @L153  _Delete mirror files not written for HUB_LOG_STALE_DAYS (spokes that were_
- _mirror_contains(snippet) @L174  _Whether snippet (case-insensitive) appears in any hub-log mirror file._
- sync_hub_logs() @L202  _Pull hub logs once via GET_LOGS, PERSIST them to local per-module files_
- get_hub_logs(max_per_module=None, fold=False) @L232  _Read hub logs from the LOCAL sync mirror_
- hub_log_line_count() @L285  _Total lines across the mirror, without decoding them._
- get_hub_state() @L301  _Fetches the current state of the hub for verification._
- _explicit_log_level(text) @L442  _Return the severity a log line explicitly declares, or None if it declares none._
- filter_error_logs(logs) @L472  _Scrubs raw logs down to error-relevant entries before sending to the LLM._
- _json_string_spans(text) @L564  _(start, end) index pairs of every JSON string literal in *text*._
- _first_json_array_of_objects(text) @L584  _Find the first JSON array in *text* where all elements are dicts._
- analyze_logs_for_errors(logs) @L628  _Uses LLM to identify actionable errors in aggregated logs._
- verify_production_fixes(gh_current, processed) @L729  _Verify issues that were 'fixed' but are awaiting log confirmation._
- _approved_at_epoch() @L856  _Epoch seconds of the agent's last (re)approval, or None if never_
- _record_hb_suppression(reason) @L870  _Stash the current heartbeat-triage suppression reason in state so the_
- scan_heartbeats(gh_current, config, hub_logs) @L887  _Triage modules whose per-module heartbeat log line is missing or stale._
- scan_bugs(gh_current, config, hub_logs) @L1156  _File GitHub issues for user-submitted "File a Bug" reports._
- _safe_json_field(json_str, field) @L1518  _Parse a JSON string and return one field, or '' on any failure._
- _bug_report_fix_context(issue_body) @L1535  _Pull a "File a Bug" report's full artifacts from the hub as fix context._
- _module_log_fix_context(issue_body) @L1608  _Append the source module's related logs to an auto-filed error issue's_
- _escalation_summary_line(analysis) @L1690  _First line of the hub sentinel's analysis that describes the actual_
- _mask_ids(text) @L1704  _Text with UUIDs, hex ids, IPs and numbers replaced by '#', so two_
- _slice_signature(log_slice) @L1712  _The most frequent ERROR/CRITICAL message in the log slice, with the_
- is_performance_finding(title, slow_to_ops=True) @L1760  _True when an escalation's title is a health-check performance finding. With_
- is_operational_fault(title, slow_to_ops=True) @L1768  _True when an escalation's title names an environment fault (see_
- escalation_is_operational(summary, log_slice, analysis, verdict, slow_to_ops=True) @L1777  _True when the title, the first raw ERROR/CRITICAL log line, or (for_
- ghost_reason(body, any_llm_online) @L1804  _Why an open log-detected issue is a ghost, or "" when it is not one._
- _mark_ops_alert(issue) @L1832  _Put an existing issue in the ops-alert lane: add the label, drop_
- mark_no_code_change(issue) @L1857  _Put an issue the coder judged to have no code cause in the ops lane. The ops-al…_
- dismiss_no_code_change(issue) @L1906  _Close an issue the coder judged to have no code cause and label it ab-dismissed…_
- dismiss_ops_alert(issue) @L1962  _Close an ops-alert issue AB filed (an environment fault, not a code bug) with t…_
- _unmark_ops_alert(issue) @L2012  _Send an issue back to the fixer: drop ops-alert, add automated-fix. An_
- reclassify_ops_alerts(repo_obj, slow_to_ops=True, dismiss_ops=False) @L2037  _Move open ops-alert issues that are performance findings to the fixer._
- recent_deploy_changes(repo_obj, config=None, now=None) @L2071  _Post-deploy watch: commits that reached the deployed branch in the last_
- file_escalated_issue(module, log_slice, analysis, verdict='escalate', config=None) @L2092  _Tier-2 deep-triage entry point. The LM hub's per-module log sentinel flagged a_
- scan_hub_logs(gh_current, config) @L2172  _Phase: Scan Hub for new errors and create GitHub issues._

### `tests/test_pr_local_hold` -- `tests/test_pr_local_hold.py`

_LOC~513 · funcs 44 · classes 2 · methods 5 · lambdas 13 · calls 197 · fan-in 0 · fan-out 7_

- **class Saves** @L27
    _Fake save_pr_reviews: records a deep copy per successful save, raises when told…_
- store(monkeypatch) @L42  _Patch app_state with one PR record at head A and return (state, saves)._
- rec(st) @L51  _Return the live in-memory PR record._
- test_begin_refuses_a_missing_record(store) @L56  _A PR with no review record cannot start a fix, and nothing is saved._
- test_begin_refuses_while_a_hold_or_fix_is_pending(store, marker_key) @L66  _A pending hold or in-flight fix blocks a second fix, and nothing is saved._
- test_begin_persists_the_marker_before_returning_its_id(store) @L75  _The id is returned only after the marker is on disk, so both match._
- test_begin_save_failure_keeps_marker_in_memory_and_returns_no_id(store) @L82  _A failed save raises with the original error chained, and still blocks a second…_
- test_begin_uses_the_explicit_head_not_the_stored_record(store) @L94  _The marker and deferred status carry the fetched head B, not the stored head A._
- test_begin_stores_empty_head_when_none_is_given(store) @L105  _A missing fetched head is stored as an empty string._
- test_known_success_clears_the_marker_and_persists(store) @L112  _finish with status None removes the in-flight marker and saves the cleared stat…_
- test_retry_replaces_old_capacity_wait_with_marker(store) @L122  _A completed retry must not leave the previous wait blocking the PR._
- test_unknown_outcome_sets_a_hold_from_the_marker(store) @L133  _dispatch_outcome_unknown moves the marker into local_hold and clears in-flight._
- test_unknown_outcome_survives_a_failed_save(store) @L143  _If the outcome save fails, the hold stays in memory and the marker is restored._
- test_finish_with_a_wrong_id_changes_nothing(store) @L155  _A stale or foreign marker id cannot finish someone else's fix._
- test_finish_rejects_an_unknown_status_without_saving(store) @L168  _An unknown status is a plain ValueError and nothing is saved._
- test_acknowledge_clears_the_hold_and_persists(store) @L179  _Acknowledging the hold's own id clears both fields and saves the clean record._
- test_acknowledge_with_a_wrong_id_changes_nothing(store) @L190  _A wrong id is refused and leaves the hold in place._
- test_acknowledge_refuses_conflicting_markers(store) @L202  _A stale acknowledgement must never clear a newer in-flight fix._
- test_acknowledge_save_failure_restores_the_hold(store) @L212  _If the ack save fails, both hold and in-flight markers are restored and the err…_
- test_snapshot_returns_a_copy_of_the_hold(store) @L226  _Mutating a snapshot of the hold cannot change the stored hold._
- test_snapshot_of_an_in_flight_fix_is_a_copy_marked_unknown(store) @L238  _An in-flight fix reads back as unknown, and that copy cannot change the stored …_
- test_snapshot_is_none_when_nothing_is_pending(store) @L250  _No record, or no hold and no in-flight fix, gives None._
- test_review_rebuild_and_trimming_keep_unresolved_marker(store, monkeypatch, finish) @L259  _A rescan or a saturated review list must not allow replay after restart._
- test_acknowledgement_api_requires_attestation_and_exact_uncontended_marker(store, monkeypatch) @L272  _Only an authenticated, explicit acknowledgement may clear the right hold._
- test_acknowledgement_api_preserves_hold_on_save_failure(store, monkeypatch) @L295  _A failed disk write must not report success or drop the hold in memory._
- test_trim_keeps_unresolved_status_record_at_tiny_cap(store, monkeypatch, field, status) @L315  _At a tiny cap the oldest record with an unresolved status survives; an ordinary…_
- test_trim_evicts_ordinary_oldest_record_at_tiny_cap(store, monkeypatch) @L330  _Control: with no unresolved status, the oldest record is evicted as before._
- test_trim_keeps_all_protected_records_when_they_exceed_cap(store, monkeypatch, caplog) @L341  _Fail safe: protected records above the cap are all kept, and a warning is logge…_
- test_acknowledgement_api_requires_login(store, monkeypatch) @L355  _The hold cannot be cleared without the dashboard's authenticated session._
- **class _DescPR** @L375
    _A PR stand-in whose edit can run a hook, so a test controls the edit's outcome._
- desc(store, monkeypatch) @L396  _Wire the real description fix to the patched store and a fake GitHub PR._
- _run_desc(out=None) @L411  _Run the real _fix_pr_description_locked and return (ok, message)._
- test_description_marker_clears_only_after_the_edit_lands(desc) @L417  _A confirmed edit is counted against the head's budget, and only then is the mar…_
- test_edit_exception_keeps_marker_and_does_not_report_success(desc) @L429  _A timeout after the edit may have landed: the marker survives, nothing is repor…_
- test_failed_clear_after_a_confirmed_edit_reports_applied_but_held(desc) @L442  _A confirmed edit whose marker clear fails is reported as applied and held, neve…_
- test_no_usable_result_finalizes_the_marker_with_its_original_outcome(desc) @L455  _An empty regeneration is a known outcome: the marker clears and nothing is edit…_
- test_known_deferral_finalizes_as_awaiting_local(desc) @L465  _A known local deferral records its wait and clears the marker; it is not an unk…_
- test_unknown_generation_exception_keeps_the_marker(desc) @L479  _An exception before publication with an unknown outcome leaves the marker, and …_
- test_interrupt_during_generation_keeps_the_marker(desc) @L491  _A KeyboardInterrupt during generation is an unknown outcome: the marker is dura…_
- test_interrupt_during_pr_edit_keeps_the_marker_and_is_not_replayed(desc) @L503  _An interrupt while the edit is in flight may have landed: the marker stays dura…_

### `tests/test_worker_activity_receipts` -- `tests/test_worker_activity_receipts.py`

_LOC~541 · funcs 50 · classes 2 · methods 3 · lambdas 13 · calls 298 · fan-in 0 · fan-out 4_

- **class _PlainHub** @L23
    _Hub client without HUB_PROGRESS support: its first answer is ``first``, then ``…_
- **class _ProgressHub** @L34 `(_PlainHub)`
    _Hub client that accepts on_progress, so complete() may pass the callback on the…_
- isolated(monkeypatch, tmp_path) @L44  _Give each test an empty registry, a fake clock and a private journal file._
- _pool(hub) @L55  _An LM pool call shaped like _lm_hub_request: complete() keyed by the call's rec…_
- _running(**extra) @L66  _A hub status reply for a request that is still running._
- _executing(**extra) @L71  _A hub status reply carrying worker proof, with the age the test sets._
- _summary(owner=SCOPE) @L77  _Exact-owner summary over the current snapshot._
- _bind(token, scope=SCOPE, request_id=RID) @L82  _Bind one live observer to a receipt, as a journal write made during its pool ca…_
- _receipt(scope) @L88  _The journal's own request id for the one unresolved receipt of a scope (ids are…_
- test_observers_of_one_receipt_share_one_canonical_row_without_its_id() @L94  _Two observers of one receipt are one record, and its request id never reaches a…_
- test_distinct_request_ids_and_unbound_seats_stay_distinct() @L106  _Different receipts, and a call with no receipt, never merge._
- test_uncertain_observer_cannot_erase_another_observers_fresh_proof() @L117  _Non-positive or uncertain reports from one observer leave the other's fresh que…_
- test_last_observer_keeps_fresh_proof_at_its_original_time_then_it_expires() @L131  _Detaching keeps a fresh executing proof only until its original 90-second windo…_
- test_detaching_without_earlier_proof_is_unknown_never_zero() @L143  _An uncertain end with no valid proof reads as unknown, not as a stopped request._
- test_definitive_terminal_clears_every_alias_and_late_callbacks_cannot_revive_it() @L152  _A confirmed terminal clears the receipt for all observers; late tokens match no…_
- test_detached_rows_are_bounded_but_an_active_call_is_never_evicted() @L167  _Over 512 detached rows, mixed token and receipt keys evict only detached rows._
- test_cached_replay_needs_an_age_and_cannot_renew_its_first_expiry() @L182  _Polling the same fixed age again never moves expiry past the first observation'…_
- test_invalid_cached_callbacks_keep_an_earlier_fresh_proof() @L197  _A replay with no age, a bad age or a legacy assignment cannot overwrite fresh q…_
- test_cached_legacy_assignment_without_earlier_proof_is_unknown() @L211  _A cached reservation has no trustworthy assignment age, so it proves nothing._
- test_older_cached_status_cannot_replace_a_newer_observation() @L221  _A status dated before the held proof leaves the node and state unchanged._
- test_live_progress_resets_a_cached_expiry() @L232  _A newer live report starts a fresh window; cached replays before it cannot exte…_
- test_pool_keeps_cached_executing_proof_after_request_running_returns() @L244  _The real complete() path: a status reply's proof survives the pool's request_ru…_
- test_pool_keeps_scoped_queue_proof_after_request_running_returns() @L254  _A cached tenant-scoped queue position survives the same return path, with its c…_
- test_repeated_same_durable_status_is_one_request_and_cannot_renew_expiry() @L264  _Three polls of one receipt with the same fixed age: one row, and the window end…_
- test_terminal_status_through_complete_clears_the_observation() @L276  _A confirmed result from the journal clears the receipt's proof when the pool ca…_
- test_pool_owner_is_the_receipt_scope_even_when_the_task_subject_is_missing() @L287  _A PR-review call with no active subject is still attributed to its explicit rec…_
- test_unrecognized_pool_outcome_is_retained_not_cleared() @L294  _Only a definitive terminal clears; an unrecognized outcome stays uncertain._
- test_definitive_predicate_is_the_single_terminal_test() @L306  _Only confirmed terminal replies are definitive; running, unknown and inconclusi…_
- test_failed_journal_write_neither_binds_nor_clears(monkeypatch) @L316  _A write that does not persist changes no observation, in either direction._
- test_telemetry_fault_logs_and_keeps_the_journal_result(monkeypatch, caplog) @L351  _A registry fault is logged without its detail; the completion's result is retur…_
- test_telemetry_fault_outside_the_registry_never_changes_completion(monkeypatch) @L367  _Even an error raised by the observation hook itself leaves the completion's out…_
- test_knob_off_observes_nothing_even_with_a_journal(monkeypatch) @L379  _With the dashboard knob off, the pool records no row while the journal still wo…_
- test_binding_outside_an_enabled_pool_is_a_noop() @L388  _Non-journal callers and direct journal writes have no observer to bind._
- test_reconcile_terminal_clears_retained_proof_and_aliases() @L394  _A confirmed terminal from reconcile() clears retained proof and aliases without…_
- test_unresolved_fix_terminal_clears_retained_proof_and_aliases(monkeypatch) @L409  _The fix-admission check clears a confirmed issue receipt's proof and aliases th…_
- test_selection_paused_under_the_journal_lock_cannot_outlive_a_terminal_write(monkeypatch) @L426  _Deterministic race: a paused selection blocks the terminal writer, and the term…_
- test_bound_receipt_scope_overrides_a_provisional_owner_and_matches_exact_owners_only() @L490  _A bound receipt names its owner: the committed scope wins, and only that exact …_
- test_bind_fault_after_provisional_proof_leaves_no_duplicate_proof(monkeypatch) @L505  _A fault after a provisional row already held proof leaves one canonical row wit…_
- test_pool_bind_fault_keeps_one_receipt_row_and_no_suppressed_proof(monkeypatch) @L527  _Through the real pool: a bind fault leaves the receipt's one row, and the suppr…_

### `tests/test_backmerge` -- `tests/test_backmerge.py`

_LOC~488 · funcs 38 · classes 0 · methods 0 · lambdas 0 · calls 181 · fan-in 0 · fan-out 0_

- _wf() @L33
- _jobs() @L38
- test_triggered_by_a_push_to_main_or_qa() @L45  _qa is a source too, otherwise a fix committed onto `promote/dev-to-qa`_
- _edges() @L54
- test_back_merge_edges_are_exactly_the_downward_ones() @L58
- test_every_edge_points_downward_so_the_graph_cannot_cycle() @L62  _THE loop guard. The flow is dev -> qa -> main; a back-merge must always_
- test_dev_is_never_a_source_so_the_chain_terminates() @L71  _dev is the terminal node: main -> qa -> dev is the longest possible_
- test_every_trigger_branch_is_also_a_source() @L77  _A branch that triggers the workflow but is not a source would spawn_
- test_pairs_are_filtered_by_a_step_not_a_job_level_if() @L84  _The `matrix` context is NOT available in a job-level `if` (GitHub_
- test_never_writes_to_main() @L94  _The loop guard. The only trigger is a push to main, so anything here_
- test_opens_a_pr_and_merges_it_without_bypassing_anything() @L102  _The gap only closes when the PR lands, so this workflow does merge --_
- test_merge_is_gated_on_checks_rather_than_unconditional() @L115  _qa is check-gated so auto-merge covers it, but dev has no required_
- test_merge_step_runs_after_the_parked_run_is_released() @L128  _A PR opened with GITHUB_TOKEN has its checks parked as action_required._
- test_concurrency_is_job_level_so_the_matrix_is_visible() @L138  _Workflow-level `concurrency` is evaluated before the matrix expands, so_
- test_one_target_failing_still_offers_the_other() @L147
- test_parked_ci_run_is_released() @L151  _qa requires check-direction; a bot-authored PR's checks are parked as_
- _git(cwd, *args) @L161
- _repo(tmp_path) @L166  _A throwaway repo with main/qa/dev and a VERSION file, plus an `origin`_
- _run_script(repo, src, tgt, label, out_file) @L185
- test_backmerge_script_carries_a_direct_main_commit_down_to_qa(tmp_path) @L192  _The end-to-end behaviour the user asked for: commit straight to main,_
- test_backmerge_keeps_the_targets_own_version(tmp_path) @L211  _main's VERSION must not leak backwards -- qa stays on its own lineage._
- test_backmerge_is_a_noop_when_the_target_is_already_current(tmp_path) @L230  _Every promotion merge pushes main, so this runs constantly. It must not_
- test_backmerge_refuses_to_auto_resolve_a_real_conflict(tmp_path) @L241  _A conflicting back-merge must surface for a human, not be force-resolved_
- test_a_fix_made_during_a_qa_promotion_is_back_ported_to_dev(tmp_path) @L258  _THE case this edge exists for, end to end._
- test_qa_to_dev_keeps_devs_own_version(tmp_path) @L283  _qa's VERSION must not leak backwards any more than main's does._
- test_qa_to_dev_is_a_noop_when_dev_is_already_current(tmp_path) @L302  _Every dev -> qa promotion pushes qa, so this edge runs constantly and_
- _run_filter_step(tmp_path, source, target, pushed, make_target=True) @L316  _Run the real gating steps -- `filter` (does this pair apply to the_
- test_filter_step_runs_only_the_pairs_for_the_pushed_branch(tmp_path, source, target, pushed, expected) @L352
- test_filter_step_stands_down_when_the_target_branch_is_missing(tmp_path) @L358  _Not every fleet repo has all three branches._
- test_promote_direction_still_works_after_the_label_change(tmp_path) @L365  _promote.sh is shared with promote.yml; LABEL defaults to 'promote' and_
- test_noop_message_keeps_the_string_promotion_selftest_matches(tmp_path) @L385  _All 16 repos ship a promotion_selftest.sh that matches on the literal_
- _merge_step_script() @L426
- _run_merge_step(tmp_path, **env) @L431
- test_merge_step_stops_at_auto_merge_when_github_arms_it(tmp_path) @L451  _The qa path. Auto-merge is the whole mechanism -- the step must then do_
- test_merge_step_waits_for_running_checks_then_merges(tmp_path) @L460  _The dev path. The PR is mergeable the moment it opens, so without the_
- test_merge_step_refuses_to_merge_a_pr_with_failing_checks(tmp_path) @L470
- test_merge_step_does_not_touch_an_already_merged_pr(tmp_path) @L477
- test_merge_step_leaves_a_conflicted_pr_open_instead_of_failing_the_run(tmp_path) @L483  _A conflicting back-merge is a human's job. It must not fail the_

### `chat` -- `chat.py`

_LOC~1509 · funcs 40 · classes 0 · methods 0 · lambdas 2 · calls 499 · fan-in 3 · fan-out 5_

- _build_chat_context_index_uncached(config, gh=None) @L63  _Build the chat's "what AppBuilder manages" context text from scratch (no cache)._
- build_chat_context_index(config, gh=None) @L163  _Returns the cached chat context-index text, rebuilding if older than_
- _empty_chats_store() @L180  _Returns a fresh multi-conversation store with one untitled, active chat._
- _title_from_message(content) @L187  _Derives a short conversation title from the first user message._
- load_chats() @L194  _Returns the persisted multi-conversation store._
- save_chats(store) @L250  _Persists the whole multi-conversation store under _chat_lock._
- get_conversation(store, chat_id) @L260  _Returns the conversation dict for chat_id, or None if not found._
- append_chat_message(chat_id, msg) @L269  _Atomically appends a message to a conversation and persists the store._
- create_conversation() @L293  _Creates a new empty conversation, makes it active, and persists. Returns its id._
- rename_conversation(chat_id, title) @L312  _Renames a conversation. Returns True if found and updated._
- delete_conversation(chat_id) @L326  _Deletes a conversation and selects a new active one. Returns the new active id._
- set_active_chat(chat_id) @L341  _Sets the active conversation if chat_id exists. Returns True on success._
- _secret_denylist(config) @L361  _Builds the set of literal secret strings to redact from tool results._
- _redact_text(text, denylist) @L388  _Replace every known secret and any GitHub token pattern in text with ***REDACTE…_
- _sanitize_tool_result(obj, config) @L403  _Recursively redacts configured secrets + GitHub PAT patterns from a tool_
- _trunc(s, n) @L424  _Return s as a string cut to n characters, with a marker when it was cut._
- _tool_list_repos(gh, config, args) @L557  _Chat tool: list every managed repo with its trust flags and open monitored-issu…_
- _tool_list_issues(gh, config, args) @L584  _Chat tool: list issues in one repo, filtered by state and label, up to a limit._
- _tool_get_issue(gh, config, args) @L614  _Chat tool: fetch one issue's body, labels, state and up to 20 comments._
- _tool_list_repo_files(gh, config, args) @L647  _Chat tool: list file paths on a repo's default branch without cloning it._
- _tool_read_file(gh, config, args) @L679  _Chat tool: read a window of a file, by byte offset or centred on a regex match._
- _tool_get_processed_issues(gh, config, args) @L751  _Chat tool: summarise AppBuilder's processed-issue store, optionally for one rep…_
- _tool_get_recent_errors(gh, config, args) @L779  _Chat tool: return recent Hub errors plus error lines from AppBuilder's own log._
- positive_issue_number(value) @L812  _Return ``value`` as a positive issue number, or None if it is not one._
- _tool_propose_fix(gh, config, args) @L834  _Chat tool: prepare (but do not run) an automated fix that the user must confirm._
- _tool_azure_cli(gh, config, args) @L866  _Diagnose the live LM fleet with a read-only `az` command. argv is taken_
- _tool_server_shell(gh, config, args) @L892  _Run a read-only shell command ON one LM VM to verify functionality /_
- _set_chat_stream_status(chat_id, text) @L914  _Publishes an interim status string (e.g. '[calling tool: list_issues …]')_
- _finalize_chat_stream(chat_id, text) @L932  _Mark a chat stream as finished with its final text._
- _set_chat_stream_error(chat_id, message) @L941  _Mark a chat stream as finished with an error message._
- _register_fix_proposal(chat_id, descriptor, config) @L950  _Stores a fix-proposal confirmation token server-side (under _chat_lock)_
- _confirm_fix_marker(descriptor) @L970  _Renders the propose_fix descriptor as a fenced block the chat UI parses_
- _parse_text_tool_calls(text) @L987  _Some models (esp. via ollama) emit tool calls as ``<tool_call>{...}</tool_call>…_
- _run_chat_reply_simple(chat_id, config) @L1014  _Legacy single-turn chat path: used when CHAT_TOOLS_ENABLED is False (or as_
- _run_chat_reply_orchestrated(chat_id, config) @L1052  _Multi-agent chat path (ORCHESTRATOR_ENABLED): decompose the latest user_
- run_agent_loop(messages, config, gh, *, task_id, max_iter=6, max_result_chars=48000, status_cb=None, on_fix_proposal=None, tool_requirements=None, final_requirements=None) @L1146  _Core CHAT_TOOLS agent loop, decoupled from the chat store / SSE stream so_
- run_chat_reply(chat_id) @L1347  _Background worker that produces an LLM reply for one conversation turn._

### `config_store` -- `config_store.py`

_LOC~810 · funcs 34 · classes 4 · methods 0 · lambdas 0 · calls 175 · fan-in 24 · fan-out 1_

- _atomic_write_json(path, data, *, indent=2, chmod=None) @L113  _Write `data` as JSON to `path` atomically, creating its directory first._
- **class ConfigUnreadableError** @L164 `(RuntimeError)`
    _CONFIG_FILE exists with content AB cannot read or parse._
- **class ConfigConflictError** @L175 `(RuntimeError)`
    _A settings snapshot no longer matches the current config._
- _read_config_file(path, strict=False) @L187  _Return the parsed config at `path`, or None when it is missing._
- _read_persistent_config() @L213  _Return the parsed CONFIG_FILE, or None when it is missing or empty._
- read_autonomous_paused_at_startup() @L222  _Return whether automatic work must start paused, read before any worker thread …_
- set_autonomous_paused(paused) @L249  _Commit the Stop/Resume flag through a strict config transaction._
- _apply_config_defaults(config) @L265  _Fill missing defaults without sharing mutable values across snapshots._
- _remember_good_config(config) @L277  _Keep an independent, defaulted copy of a config that is on disk._
- save_config(config) @L283  _Saves configuration to persistent storage, falling back to local if needed._
- _save_config(config, existing) @L307  _Write under the caller's lock, using the validated primary to gate fallback._
- update_config(mutator, *, expected=None, strict=False) @L342  _Apply a synchronous, in-memory edit to the latest config and return its result._
- load_config() @L373  _Load settings from /etc/ab/config.json, else ./config.json, else built-in defau…_
- _config_view(config, read_fallback=True) @L408  _Default the primary, or use the cwd file and then built-in defaults._
- **class ProcessedStoreError** @L439 `(RuntimeError)`
    _History persistence failed; never retry a fix or report success for this._
- **class ProcessedUnreadableError** @L443 `(ProcessedStoreError)`
    _The authoritative history exists but cannot safely be read._
- _read_processed_file(path) @L452  _Read one history, preserving the legacy list-of-issue-ids conversion._
- _validate_processed(data) @L468  _Require records, not mandatory fields/statuses; older records remain valid._
- _read_processed_authority() @L474  _Return (fresh history, primary exists); only absence permits cwd authority._
- load_processed() @L485  _Return a detached advisory snapshot; degraded reads never authorize writes._
- _write_processed(processed, primary_exists) @L498  _Publish validated history, never falling back behind an existing primary._
- _update_processed(mutator) @L514  _Mutate fresh authority once; return its committed snapshot and callback result._
- save_processed(processed) @L534  _Legacy explicit replacement, not a safe stale-snapshot update API._
- load_pr_reviews() @L544  _Load the persisted PR pre-review store (keyed 'repo#number')._
- save_pr_reviews(pr_reviews) @L565  _Persist the PR pre-review store so merged/denied/approved survive restarts._
- load_pr_merge_ledger() @L580  _Load the lifetime merge ledger: ``{"merged": [key...],_
- save_pr_merge_ledger(ledger) @L605  _Persist the lifetime merge ledger. Sets are stored as sorted lists so the_
- load_llm_tps() @L616  _Warm-load the per-model tok/s samples measured before the last restart._
- save_llm_tps(llm_tps) @L654  _Persist the per-model tok/s samples._
- load_update_state() @L668  _Loads the update state for recovery._
- save_update_state(state) @L679  _Saves the update state for recovery._
- load_feature_publications() @L694  _Load unrecorded / pending feature publications for cross-cycle recovery._
- save_feature_publications(publications) @L708  _Atomically persist feature publications journal._
- record_feature_publication(issue_id: str, details: dict) @L719  _Record a publication in the journal for cross-cycle durability._
- clear_feature_publication(issue_id: str) @L726  _Clear an issue from the publication journal once terminal storage succeeds._
- get_version() @L734  _Return the contents of the VERSION file, or "Unknown" if it cannot be read._
- write_startup_stamp() @L744  _Record which commit this process actually booted on, plus start time / pid /_

### `tests/test_pr_fix_retry_feedback` -- `tests/test_pr_fix_retry_feedback.py`

_LOC~631 · funcs 35 · classes 8 · methods 25 · lambdas 24 · calls 180 · fan-in 0 · fan-out 2_

- _extract(path, funcs) @L25
- _extract_assigns(path, names) @L34  _Module-level constants the extracted functions close over (_extract_
- **class _Logger** @L45
- **class _Git** @L55
    _Stands in for repo_git.git — records reset/clean so we can prove each_
- **class _RepoGit** @L75
- **class _PR** @L87
- **class _Repo** @L101
- **class FakeHold** @L110
    _Stands in for pr_local_hold: records the marker calls, in memory only._
- **class Harness** @L137
    _Drives fix_one_pr with scripted per-attempt outcomes._
- _reject(critique='the fix ignores the null check') @L298
- test_failed_local_edit_rollback_aborts_before_retry() @L306  _A PR fix never retries or publishes from a checkout that could not be restored._
- test_panel_rejection_is_fed_into_the_next_attempt() @L325
- test_retry_after_rejection_resets_the_worktree() @L334  _Attempt 2 must start from the PR head, not from attempt 1's edits._
- test_repeated_rejection_stops_at_max_attempts() @L342
- test_pr_cloud_coding_requires_completed_local_stagnation() @L350  _PR retries use measured gate progress, not the last-attempt index._
- test_only_one_rejection_comment_is_posted() @L368  _Previously each click posted a comment; a retry loop must not spam the_
- test_nothing_is_pushed_when_every_attempt_is_rejected() @L376
- test_anchor_miss_feedback_tells_the_model_to_requote_the_file() @L386  _The old code said "AI generated invalid JSON format" even when the JSON_
- test_anchor_miss_message_is_not_mislabelled_as_invalid_json() @L400
- test_partial_fix_is_reset_and_retried_before_review() @L408  _A missing source edit cannot leave a test-only fix for the reviewer._
- test_each_parse_failure_gets_its_own_feedback(reason, expected) @L427
- test_parse_failure_then_success_pushes() @L433
- test_verification_failure_is_fed_back() @L444
- test_verification_failure_exhausts_and_reports() @L452
- test_first_attempt_success_costs_exactly_one_generation() @L465
- test_attempt_count_is_bounded(configured, expected) @L478
- test_panel_outage_does_not_burn_retries() @L484  _A queued/unavailable panel is an outage, not a bad fix — regenerating_
- test_description_objection_short_circuits_the_code_fix() @L506  _The real production stall: the panel said 'needs a PR-body edit, not_
- test_a_refused_description_fix_falls_through_to_the_code_fix() @L519  _If the description cannot be rewritten, the old behaviour must remain:_
- test_a_code_objection_never_touches_the_description() @L531
- test_pr_fix_passes_function_edit_guards() @L540  _The PR path hands parse_and_apply the knob and the shown code, as the issue pat…_
- _order(h) @L552  _Marker and push events in the order they happened (begin, push, finish)._
- test_marker_clears_only_after_the_push_lands() @L557  _The marker must cover the commit and push: it is cleared after the push, not be…_
- test_ambiguous_push_keeps_the_marker_and_does_not_report_success() @L569  _The remote accepts the push, then the call raises: publication happened, so the…_
- test_failed_clear_after_a_confirmed_push_reports_applied_but_held() @L582  _A confirmed push whose marker clear fails is reported as applied, held, and not…_
- test_fix_one_pr_free_only_loop_terminates_cleanly() @L595  _End-to-end PR fix loop terminates cleanly when every attempt is answered by a f…_
- test_fix_one_pr_unscored_failures_do_not_consume_cloud_attempts() @L617  _Unranked parse reasons increment unscored_errors separately without spending pa…_

### `tests/test_reviewer_verdict_parse` -- `tests/test_reviewer_verdict_parse.py`

_LOC~383 · funcs 36 · classes 3 · methods 4 · lambdas 1 · calls 143 · fan-in 0 · fan-out 0_

- **class _RecLog** @L36
- _extract(path, funcs, assigns=()) @L44
- **class _FakeLlmClient** @L56
    _Default llm_client stub: no candidates configured. Tests that need_
- fe() @L71
- test_plain_json(fe) @L94
- test_fenced_json(fe) @L98
- test_prose_then_json(fe) @L102
- test_prose_braces_before_json(fe) @L106
- test_critique_with_braces_and_quotes(fe) @L111
- test_first_object_without_verdict_is_skipped(fe) @L117
- test_repair_path_unescaped_quote(fe) @L122
- test_prose_only_braces_is_none(fe) @L132
- test_empty_and_none(fe) @L136
- test_verdict_without_confidence_is_returned(fe) @L141
- test_verdict_key_case_insensitive(fe) @L145
- _local_cand(key='local-1', model='qwen-local') @L155
- _cloud_cand(key='cloud-1', model='claude-opus-5') @L159
- _vote(fe, replies, reviewer=None, config=None) @L163  _Run _reviewer_vote with _run_reviewer_turn replaying `replies` (an Exception_
- test_vote_first_try(fe) @L183
- test_vote_normalises_percentage_confidence(fe) @L189
- test_vote_retries_once_after_prose(fe) @L194
- test_vote_prose_twice_is_counted_failure(fe) @L202
- test_vote_cooldown_error_not_retried(fe) @L210
- test_vote_local_hard_failure_escalates_to_cloud_and_succeeds(fe) @L218
- test_vote_local_hard_failure_escalation_also_fails(fe) @L233
- test_vote_local_hard_failure_no_cloud_fallback_retries_same_candidate(fe) @L245
- test_vote_non_local_hard_failure_no_fallback_retries_same_candidate(fe) @L257
- test_vote_cloud_hard_failure_escalates_to_other_cloud_candidate(fe) @L269
- test_vote_cloud_hard_failure_does_not_backfill_local(fe, provider) @L283
- test_vote_cooldown_on_local_reviewer_still_not_retried(fe) @L296
- test_cloud_frontier_fallback_excludes_seated_panel_keys(fe) @L310
- test_vote_local_hard_failure_excludes_seated_panel_keys_from_escalation(fe) @L321
- test_vote_first_attempt_json_decode_error_logs_warning_with_raw_snippet(fe) @L336
- test_truncate_diff_under_limit_unchanged(fe) @L346
- test_truncate_diff_cuts_on_line_boundary(fe) @L350
- test_truncate_diff_single_long_line(fe) @L360
- test_pr_diff_text_uses_new_marker(fe, monkeypatch) @L367

### `mission_control` -- `mission_control.py`

_LOC~817 · funcs 37 · classes 0 · methods 0 · lambdas 5 · calls 424 · fan-in 9 · fan-out 3_

- _when(value) @L65  _Parse an ISO or "YYYY-MM-DD HH:MM:SS" timestamp; None when missing or bad._
- _age(then, now) @L73  _Short age like "45m", "3h" or "2d"; "" when the time is unknown._
- _short(text, limit=220) @L85  _One line, cut to `limit` characters._
- _repo_and_number(key, sep) @L91  _("lm", "123") from "owner/lm:123" (issues) or "owner/lm#123" (PRs)._
- _issue_why(info) @L97  _Why an issue is waiting on a person, in one line._
- panel_chips(pr) @L117  _Panel verdict chips: [{"label", "ok"}]; a panel that did not run is left out._
- iso_utc(value) @L132  _A task start time as ISO 8601 in UTC with its offset._
- age_of(value, now=None) @L143  _Short age ("45m", "3h", "2d") of an ISO or "YYYY-MM-DD HH:MM:SS" timestamp._
- issue_chip(status) @L152  _(label, tone) of the one status chip on an All activity issue row._
- pr_chip(pr) @L164  _(filter_key, label, tone, why) of an All activity PR row._
- pr_filter_counts(pr_reviews) @L194  _How many PR rows each Pull requests filter chip shows, keyed by data-pr-state._
- _pr_state(pr) @L202  _Where an open PR stands: ("needs", label, why) or ("working", label, why)._
- stepper(current, done=(), unknown=None) @L252  _The six steps as [{"key", "label", "state"}]; state is done, current, todo,_
- _duration(seconds) @L280  _"45s", "12m", "2h 10m" or "3d 4h" for a time spent in a state._
- _until(next_at, now_ts) @L293  _"in 12m" until a unix time, or "" when it is unknown._
- _last_line(stream) @L300  _Last non-blank line of a task's streamed LLM reply, cut to 160 characters._
- next_poll_label(next_poll_at, now_ts=None) @L308  _Header pill text: "Next poll 3m", "Next poll now" or "" when no poll is schedul…_
- promotion_route(pr) @L316  _(source, target) branches of a promotion or backmerge PR, else None._
- is_promotion(pr) @L330  _True for a promotion or backmerge PR (see promotion_route)._
- _pr_kind(pr) @L335  _Kind chip of a PR card: Promotion, Feature (an ai-feature/ branch) or PR review._
- task_log(task) @L344  _Recorded output only when it adds information beyond the visible Now line._
- _worker_owners(identity) @L352  _Exact known aliases of one work item; never match neighboring PRs or tenants._
- task_card(tid, task, processed=None, pr_reviews=None, now=None, activity_rows=None) @L366  _One running task as a Working on now card._
- _ci_passed(ci) @L421  _Checks that passed; older cache entries without "passed" only knew done and fai…_
- _ci_wait(ci) @L426  _The Now text for CI that has not passed yet and has not failed._
- _ci_chip(ci) @L435  _(text, tone) of the attention CI chip; tone is ok, bad or wait._
- _ci_for(key, pr, ci_seen) @L446  _The CI_SEEN entry for the PR's current head, or None when AppBuilder has not re…_
- _pr_flight(key, pr, ci_seen, next_poll_at, max_attempts, now) @L451  _(stage, done, now_text, ci) of an open PR, from its cached review record._
- flight_cards(processed, pr_reviews, active_tasks=None, ci_seen=None, next_poll_at=None, max_attempts=3, now=None, activity_rows=None) @L506  _Items AppBuilder owns that are not running this second, with their true state._
- stamp_state_since(rec, prev=None, now=None) @L575  _Set rec["state_since"] to when the PR entered its current dashboard state._
- _median_minutes(values) @L593  _Median of a list of minutes, or None when it is empty._
- fmt_minutes(minutes) @L602  _"38m" or "2h 5m" for the Median fix time card; "—" when unknown._
- _split_verdict(pr) @L609  _True when both review panels ran and one approved while the other did not._
- _outcome_detail(pr) @L617  _Second line of a PR outcome: the panel verdicts with their confidences._
- promotion_lanes(repos, pr_reviews, now=None) @L622  _One row per monitored repo (or repo with promotion PRs): its dev -> qa -> main …_
- build(processed, pr_reviews, active_tasks=None, now=None, ci_seen=None, next_poll_at=None, max_attempts=3, repos=None, worker_activity_enabled=True) @L671  _The dashboard summary: {"kpis", "working", "flight", "attention", "in_flight", …_

### `tests/test_local_review_attest` -- `tests/test_local_review_attest.py`

_LOC~334 · funcs 35 · classes 1 · methods 4 · lambdas 2 · calls 214 · fan-in 0 · fan-out 3_

- _panel(verdict='Approve', confidence=0.95, seats=('gpt-5.6-sol',)) @L28  _One panel entry as the attestation marker stores it._
- _marker(head=HEAD, p1=None, p2=None, desc=None, base='dev') @L33  _A PR body: the reviewed BODY with one attestation marker appended._
- **class _Repo** @L40
    _A fake repo answering the PR author's permission (or raising)._
- _pr(body, base='dev', title=TITLE, head_ref='fix/thing', head_repo=REPO, login='dev-person') @L69  _A fake PR with the fields the attestation is checked against._
- _use(pr, config=None, repo=None, force=False) @L76  _pr_review._local_review on ``pr`` at HEAD with a writer's repo by default._
- test_valid_attestation_replaces_both_panels(caplog) @L81  _A valid marker for the current head yields both panels' results, so_
- test_head_mismatch_falls_back_to_the_panels() @L90  _A rebase or new push changes the head: the attestation is void._
- test_release_branches_are_never_attested(base) @L96  _Only dev PRs take an attestation; release branches always run the panels._
- test_knob_off_ignores_the_marker() @L101  _pr_review_trust_local_review off means every marker is ignored._
- test_malformed_json_falls_back() @L106  _A marker that is not JSON is rejected, not raised._
- test_one_panel_reject_falls_back() @L112  _Both panels must Approve; one Reject means the panels run._
- test_confidence_must_be_a_number_in_range(confidence) @L119  _Out-of-range numbers, bools (a number in Python) and strings are rejected._
- test_last_marker_wins() @L125  _Only the last marker in the body counts, so an earlier valid one cannot_
- test_edited_title_or_body_voids_the_attestation() @L134  _The panels judged the title and body too: any later edit, including text_
- test_crlf_from_a_web_edit_keeps_the_digest() @L142  _GitHub web edits store CRLF; the digest normalises line endings._
- test_author_without_write_access_falls_back(perm) @L148  _Only an author who could push to dev directly may skip the panels; an_
- test_writers_may_attest(perm) @L155  _write, maintain and admin all can push to dev._
- test_fork_pr_falls_back() @L160  _A PR from another repository never takes an attestation._
- test_appbuilder_branches_fall_back(head_ref) @L166  _AB's own PR bodies hold LLM text, so a marker there is never trusted._
- test_reprocess_runs_the_panels() @L171  _force=True (Reprocess) promises fresh panels, so the marker is ignored._
- test_repo_default_branch_never_takes_an_attestation() @L176  _A repo whose default branch is not a built-in release name still never_
- test_dev_as_repo_default_or_operator_protected_never_takes_one() @L184  _Dropping dev from the built-in release names must not drop it when it is_
- test_dev_branch_named_like_a_release_branch_never_takes_one() @L191  _A dev_branch of "qa" must not strip qa from the release names._
- test_a_base_github_protects_or_cannot_confirm_never_takes_one(protected) @L198  _The marker stands only while GitHub shows the base unprotected._
- test_a_retargeted_pr_or_moved_merge_base_voids_the_attestation() @L203  _The attestation covers the diff against the reviewed base only._
- test_cached_attested_result_is_rechecked_before_reuse() @L214  _A cached head reuses attested panels only while the attestation holds;_
- test_attested_flag_is_persisted_only_for_attested_results(monkeypatch) @L227  _record_pr_review stores panel_attested from the review dict, not its text._
- test_desc_digest_ignores_markers_and_outer_whitespace() @L239  _The digest a local review writes matches the PR body it is pasted into._
- _gate_folder(tmp_path, panel1_verdict, dirty=False) @L244  _A --out folder with reviewers.json, meta.json and one reply per panel._
- test_gate_writes_attestation_when_both_approve_on_a_clean_tree(tmp_path, capsys) @L260  _Both panels Approve on a clean tree: the marker and the PR title/body to_
- test_gate_removes_a_stale_attestation_on_a_dirty_tree(tmp_path, capsys) @L276  _Uncommitted edits were reviewed too, so nothing is attested; old files go._
- test_gate_removes_a_stale_attestation_when_a_panel_rejects(tmp_path, capsys) @L285  _A panel that does not Approve gets no attestation, and the gate still fails._
- _attest_folder(tmp_path, replies) @L293  _A --out folder with meta.json and the frontier replies {panel: (verdict, confid…_
- test_a_new_round_drops_old_frontier_replies(tmp_path) @L304  _Reusing the folder for a new head must not keep the last head's Approves._
- test_attest_writes_when_both_frontier_replies_approve_at_the_bar(tmp_path, capsys) @L312  _The ladder's frontier reviewer Approves both panels at 0.90+: attested,_
- test_attest_refuses_below_the_bar_a_reject_or_a_missing_panel(tmp_path, capsys, replies) @L328  _Anything short of two frontier Approves at 0.90+ writes nothing and_

### `auth` -- `auth.py`

_LOC~639 · funcs 34 · classes 1 · methods 0 · lambdas 1 · calls 260 · fan-in 10 · fan-out 1_

- _blank_store() -> dict @L89  _Return an empty user store with a freshly generated session signing secret._
- _read_store_raw() -> dict @L94  _Parse one complete store snapshot without repairing or writing it._
- _unreadable_store(error: Exception) -> dict @L111  _Return a fail-closed marker without exposing or replacing file contents._
- _read_store() -> dict @L118  _Load users.json and repair a missing secret only after a locked reread._
- _write_store(data: dict) -> None @L147  _Atomically save with a unique, owner-only temporary file in the same directory._
- store_is_readable() -> bool @L166  _Return True unless users.json exists but could not be read (fail-closed state)._
- any_users() -> bool @L171  _Keep setup closed when accounts exist or their store cannot be read._
- list_users() -> list @L177  _Usernames + metadata. Never includes salts or hashes._
- _hash(password: str, salt: bytes, algo: str | None=None, iters: int | None=None) -> tuple[str, str, int] @L193  _Derive a hash. Returns (hex_digest, algo, iters) so the caller records how_
- validate_password(password: str) -> str | None @L214  _Return an error string, or None when acceptable._
- _create_local_user(username: str, password: str, first_only: bool, actor_cookie: str | None=None, require_actor: bool=False) -> tuple[bool, str, str | None] @L223  _Create a local account, optionally validating an actor or signing first setup._
- create_user(username: str, password: str) -> tuple[bool, str] @L266  _Create a new local password account; returns (ok, message)._
- create_user_for_actor(username: str, password: str, actor_cookie: str | None) -> tuple[bool, str] @L272  _Create an account only if the original route cookie is current at commit time._
- create_first_user_and_issue_session(username: str, password: str) -> tuple[bool, str, str | None] @L281  _Create and sign in the first account in one locked store transaction._
- _upsert_external_user(username: str, provider: str, email: str, name: str, oid: str, issue_token: bool) -> tuple[bool, str, str | None] @L287  _Create (first SSO login) or refresh a federated account that has NO_
- upsert_external_user(username: str, provider: str='entra', email: str='', name: str='', oid: str='') -> tuple[bool, str] @L341  _Create or refresh an external account without changing the legacy result shape._
- upsert_external_user_and_issue_session(username: str, provider: str='entra', email: str='', name: str='', oid: str='') -> tuple[bool, str, str | None] @L350  _Provision or refresh an external account and sign its session atomically._
- **class SessionExpiredError** @L357 `(RuntimeError)`
    _Raised when a mutation's original request cookie is no longer current._
- _set_password(username: str, password: str, actor_cookie: str | None, ttl_s: int | None=None) -> tuple[bool, str, str | None] @L361  _Update a password and optionally sign the verified request actor atomically._
- set_password(username: str, password: str) -> tuple[bool, str] @L411  _Change an existing user's password; returns the compatible two-value result._
- set_password_and_issue_actor_session(username: str, password: str, actor_cookie: str, ttl_s: int | None=None) -> tuple[bool, str, str | None] @L417  _Change a password and refresh only the actor proven by the original cookie._
- _delete_user(username: str, actor_cookie: str | None, ttl_s: int | None=None) -> tuple[bool, str, str | None] @L424  _Delete an account and optionally refresh a surviving, cookie-verified actor._
- delete_user(username: str) -> tuple[bool, str] @L455  _Delete a user; preserves the existing two-value public result._
- delete_user_and_issue_actor_session(username: str, actor_cookie: str, ttl_s: int | None=None) -> tuple[bool, str, str | None] @L461  _Delete an account and return a token for the verified surviving actor._
- _credential_fingerprint(rec: dict) -> tuple @L468  _Return exactly the credential identity fields that must remain unchanged._
- _hash_matches(calculated: str, stored: object) -> bool @L473  _Compare well-formed text hashes in constant time, rejecting malformed records._
- _authenticate_credentials(username: str, password: str) -> tuple[bool, bytes | None] @L483  _Verify a password snapshot and return its still-current signing key, if valid._
- verify_credentials(username: str, password: str) -> bool @L536  _Return True only for a still-current local password credential._
- ensure_session_secret() -> bytes @L544  _Return the persisted signing secret, creating + writing an (empty) user_
- _sign_session(username: str, ttl_s: int | None, secret_bytes: bytes) -> str @L568  _Sign one username/expiry payload using only the explicitly supplied key._
- issue_session(username: str, ttl_s: int | None=None) -> str @L578  _Create a signed session token for username that expires after ttl_s seconds._
- authenticate_session(username: str, password: str, ttl_s: int | None=None) -> str | None @L588  _Return a token signed by the key snapshot that validated this password._
- _verify_session_in_store(token: str, store: dict) -> str | None @L597  _Validate an untrusted cookie against exactly one supplied store snapshot._
- verify_session(token: str) -> str | None @L625  _Return the username for a valid, unexpired token, else None._
- rotate_session_secret() -> None @L631  _Invalidate every outstanding session (e.g. after removing a user)._

### `tests/test_copilot_responses_api` -- `tests/test_copilot_responses_api.py`

_LOC~379 · funcs 35 · classes 0 · methods 0 · lambdas 1 · calls 89 · fan-in 0 · fan-out 0_

- _load() @L43
- test_system_prompt_becomes_instructions_not_a_message() @L69
- test_multiple_system_prompts_are_joined() @L78
- test_no_system_prompt_yields_none_not_empty_string() @L87  _`instructions: ""` is a different request from omitting the field._
- test_assistant_turns_use_output_text_and_user_turns_input_text() @L93  _The API rejects the wrong part type; this is the easiest thing to get_
- test_none_content_becomes_empty_string() @L104
- test_tool_result_becomes_a_correlated_function_call_output() @L121
- test_assistant_tool_calls_become_function_call_items_after_their_narration() @L130
- test_empty_narration_emits_no_message_item() @L142
- test_call_id_round_trips_so_the_result_correlates() @L152
- test_dict_arguments_are_serialised_not_passed_through() @L163
- test_flat_tool_call_shape_is_accepted() @L171
- test_malformed_tool_calls_do_not_raise() @L179
- test_missing_ids_fall_back_to_positional_and_name() @L188
- test_tools_are_sent_flat_not_nested_under_function() @L198
- test_tools_to_responses_handles_none() @L207
- test_function_calls_are_read_from_the_output_item_list() @L211
- test_no_function_calls_returns_none_not_empty_list() @L221
- test_responses_tool_calls_tolerates_junk_items() @L229
- test_non_dict_messages_are_ignored_rather_than_raising() @L235
- test_reasoning_items_are_skipped_and_message_text_returned() @L244  _The exact live shape: a reasoning item precedes the message, and the_
- test_output_text_shortcut_is_preferred_when_present() @L255
- test_multiple_text_parts_are_concatenated() @L259
- test_malformed_bodies_return_empty_string_and_never_raise() @L266
- test_usage_uses_responses_field_names() @L277  _Responses says input_tokens/output_tokens where chat/completions says_
- test_usage_keeps_cached_input_for_the_spend_gate() @L285  _Cached input (part of input_tokens) is kept so the AI spend gate prices it at t…_
- test_usage_is_never_fatal() @L293
- _wants(endpoints) @L305
- test_routes_to_responses_only_when_chat_completions_is_absent() @L315
- test_stays_on_chat_completions_when_the_model_supports_it() @L319
- test_unknown_catalogue_falls_back_to_chat_completions() @L324  _A catalogue hiccup must not become a total outage -- an unknown model_
- _request_copilot_src() @L336
- test_tool_using_calls_are_not_held_back_on_chat_completions() @L344  _The regression that benched every /responses-only model._
- test_tools_are_forwarded_to_the_responses_path() @L358
- test_responses_path_accepts_tools_and_returns_the_dict_contract() @L367

### `tests/test_branch_policy` -- `tests/test_branch_policy.py`

_LOC~281 · funcs 33 · classes 1 · methods 1 · lambdas 0 · calls 73 · fan-in 0 · fan-out 1_

- test_shared_branches_are_never_deleted(ref) @L30
- test_shared_branches_are_never_force_pushed(ref) @L37
- test_regression_low_confidence_fix_pr_from_dev_does_not_delete_dev() @L43  _fix_engine opens the PR with head=dev when confidence is low. Merging it_
- test_appbuilder_branches_are_deletable(ref) @L53
- test_appbuilder_branches_may_be_force_pushed(ref) @L60
- test_unrecognised_branches_are_kept(ref) @L71
- test_human_feature_branches_are_never_touched(ref) @L82  _37+ existing human branches use plain feature/ in this repo. If_
- test_promotion_branches_survive() @L100  _promote/* branches are created by the promotion workflow and reused via_
- test_extra_protected_branches_from_config() @L109
- test_protected_branches_accepts_a_comma_separated_string() @L115
- test_renaming_dev_branch_in_config_protects_the_new_name() @L121
- test_repo_default_branch_is_protected_even_if_unusual() @L127
- test_cleanup_can_be_disabled_entirely() @L132
- test_cleanup_is_enabled_by_default() @L139
- test_custom_auto_prefixes_replace_the_defaults() @L143
- test_a_protected_name_is_never_deletable_even_if_it_matches_a_prefix() @L150  _Protection wins over the auto-created allowlist, in either order._
- test_branch_matching_is_case_insensitive_and_trims_whitespace() @L158
- test_defaults_cover_the_promotion_flow() @L164
- test_protected_branches_returns_lowercased_set() @L173
- test_none_and_empty_inputs_are_refused_not_crashed() @L178
- **class _FakeIssue** @L188
- test_auto_branch_name_bug_with_issue() @L194
- test_auto_branch_name_feature_with_issue() @L200
- test_auto_branch_name_without_an_issue_number_omits_it() @L206  _The user's own spec: include the issue number IF one exists. A_
- test_auto_branch_name_issue_number_zero_is_falsy_but_valid() @L215  _GitHub issue numbers are never 0, but guard the falsy-vs-missing_
- test_auto_branch_name_slug_strips_unsafe_characters() @L222
- test_auto_branch_name_empty_title_falls_back_not_crashes() @L227
- test_auto_branch_name_unknown_kind_raises_rather_than_silently_unprefixed() @L232
- test_auto_branch_name_prefixes_match_the_recognition_table() @L237  _The construction side and the recognition side must be the same_
- test_no_release_lock_by_default() @L248
- test_locked_branches_report_locked(ref) @L256
- test_release_lock_is_case_insensitive_and_string_parsed() @L262
- test_unlisted_branch_is_not_locked() @L270
- test_release_lock_does_not_affect_delete_or_protection() @L276

### `model_registry` -- `model_registry.py`

_LOC~1266 · funcs 33 · classes 0 · methods 0 · lambdas 2 · calls 273 · fan-in 19 · fan-out 0_

- _is_ollama(provider) @L40  _True for any Ollama provider (local, second local endpoint, or cloud)._
- _is_ollama_cloud(provider) @L45  _True only for the Ollama Cloud provider._
- _is_lmstudio(provider) @L50  _True for any LM Studio provider._
- _is_lm_pool(provider) @L55  _True for the LM worker-pool provider._
- is_local_provider(provider) @L60  _True for self-hosted Ollama, LM Studio or the LM worker pool, not hosted infere…_
- is_nokey_provider(provider) @L65  _Mirrors llm_client._provider_is_nokey exactly: true for a provider that_
- speed_tier(caps) @L114  _The declared speed class for a resolved capability dict._
- speed_rank(caps) @L132  _SPEED_RANK for a capability dict — lower is faster._
- capability_rank(caps) @L137  _The 0-100 within-tier capability score for a resolved capability dict._
- upgrade_local_free_rules(rules) @L566  _Return (new_rules, added_ids): a COPY of the operator's curated `rules`_
- upgrade_capable_local_rules(rules) @L623  _Return (new_rules, added_ids): a COPY of `rules` with any missing_
- reclassify_claude_cli_paid(rules) @L666  _Return (new_rules, changed): a COPY of `rules` with any claude_cli rule_
- _append_missing_default_rules(rules, wanted_ids) @L705  _Return (new_rules, added_ids): a COPY of `rules` with any DEFAULT rule_
- upgrade_claude_cli_model_rules(rules) @L740  _Return (new_rules, added_ids): a COPY of `rules` with any missing_
- upgrade_copilot_model_rules(rules) @L774  _Return (new_rules, added_ids): a COPY of `rules` with any missing_
- upgrade_lm_pool_rule(rules) @L788  _Return (new_rules, added_ids): a COPY of `rules` with the LM worker-pool rule a…_
- upgrade_ollama_cloud_model_rules(rules) @L805  _Return (new_rules, added_ids): a COPY of `rules` with any missing_
- enable_ollama_cloud_tools(rules) @L814  _Return (new_rules, changed): a COPY of `rules` with the shipped_
- enable_copilot_tools(rules) @L844  _Return (new_rules, changed): a COPY of `rules` with supports_tools_
- upgrade_lm_pool_chat_support(rules) @L893  _Return (new_rules, changed): a COPY of `rules` with the shipped lm-pool_
- backfill_capability_ranks(rules) @L922  _Return (new_rules, changed): a COPY of `rules` with `capability_rank`_
- backfill_speed_tiers(rules) @L975  _Return (new_rules, changed): a COPY of `rules` with `speed_tier`_
- upgrade_openrouter_free_router_rule(rules) @L1011  _Return (new_rules, added): a COPY of `rules` with the OpenRouter Free_
- upgrade_openrouter_nemotron_free_rules(rules) @L1058  _Return (new_rules, added_ids): a COPY of `rules` with OpenRouter free_
- upgrade_nvidia_model_rules(rules) @L1099  _Return (new_rules, added_ids): a COPY of `rules` with NVIDIA NIM capability_
- _model_param_b(name) @L1129  _Parse a model's parameter count in billions from its name, e.g._
- _complexity_from_param_b(param_b) @L1140  _<8B -> trivial, 8-20B -> small, >20B -> medium. NEVER 'large' for a_
- _specificity(pattern) @L1155  _More literal (non-wildcard) characters = more specific. '*' has_
- _effective_rules(config) @L1166  _Return the configured rule list, or the shipped defaults if none is set._
- find_matching_rules(provider, model, config) @L1174  _All ENABLED rules whose provider matches exactly and whose `match`_
- resolve(provider, model, config) @L1193  _The capability dict for one real (provider, model) pair: the MOST_
- registry_sync(seen, config) @L1219  _Given `seen` (an iterable of (provider, model) pairs observed live,_
- local_models_for_preload(installed, config) @L1245  _Given `installed` (a list of {"name": str, "size": bytes-or-None}_

### `tests/test_config_store_transactions` -- `tests/test_config_store_transactions.py`

_LOC~571 · funcs 48 · classes 1 · methods 1 · lambdas 5 · calls 281 · fan-in 0 · fan-out 2_

- _extract_function(file, name, ns) @L26  _Load one real function without executing its module's startup code._
- store(tmp_path) @L35  _Load the real store with isolated primary and fallback paths._
- _simultaneous_transactions(store) @L49  _Make both callers arrive at their transaction boundary before writing._
- test_concurrent_worker_scalar_intents_compose(store) @L63  _Keep both worker edits when they arrive at the transaction together._
- test_startup_migration_can_replace_snapshot_and_logs_after_commit(store) @L77  _Persist a migration's replacement dict before replaying its logs._
- test_concurrent_endpoint_and_credential_intents_compose(store) @L104  _Keep independent route edits and make absent endpoint operations write-free._
- test_stale_settings_form_does_not_save_or_run_side_effects(store, tmp_path, accept, monkeypatch) @L157  _Return a JSON or HTML conflict response without running post-save work._
- test_current_settings_form_replaces_snapshot_including_removed_key(store, tmp_path) @L204  _Allow a fresh form to remove a previously stored override._
- test_defaulted_baselines_and_unshared_defaults(store) @L216  _Match materialized defaults without sharing them with callbacks or responses._
- test_first_boot_cwd_fallback_and_noop(store) @L244  _Skip a no-op and allow cwd persistence when no primary exists._
- _pause_toggle(ns, state, setter=None) @L267  _Load the real pause toggle from routes.py, with the store's own save unless one…_
- test_saved_pause_flag_is_read_at_restart(store) @L274  _A saved true or false flag is what the next startup reads, before any worker st…_
- test_legacy_config_without_the_flag_starts_unpaused(store) @L283  _A readable config with no flag, or no config at all, starts unpaused as before._
- test_non_boolean_flag_fails_closed_to_paused(store) @L291  _A malformed flag starts paused rather than being read as unpaused._
- test_unreadable_primary_fails_closed_and_is_not_rewritten(store) @L298  _An unreadable primary starts paused and is left byte-for-byte as it was._
- test_unreadable_fallback_fails_closed_when_primary_is_missing(store) @L308  _With no primary, an unreadable cwd fallback starts paused and is not rewritten._
- test_toggle_commits_the_flag_before_publishing_the_state(store) @L316  _Each toggle is on disk before the in-memory state changes, and restarts read it…_
- test_failed_save_leaves_the_in_memory_pause_state_unchanged(store) @L328  _A save that cannot commit raises and leaves the in-memory state and the file al…_
- test_concurrent_pause_toggles_serialize(store) @L340  _Two simultaneous toggles run one at a time and both take effect._
- test_empty_primary_fails_closed_at_restart(store) @L366  _An empty primary is not a missing config: it starts paused, even with a valid f…_
- test_empty_fallback_fails_closed_at_restart(store) @L376  _An empty cwd fallback (primary missing) starts paused and is left empty._
- test_toggle_refuses_an_unreadable_fallback_without_writing(store) @L384  _With no primary, an unreadable cwd config is not replaced by defaults._
- test_toggle_refuses_an_empty_fallback_without_writing(store) @L395  _With no primary, an empty cwd fallback blocks the toggle and no primary is crea…_
- test_toggle_refuses_an_empty_primary_without_writing(store) @L406  _An empty primary blocks the toggle and is not replaced by defaults._
- test_toggle_keeps_a_valid_fallback_when_the_primary_is_missing(store) @L418  _A valid cwd fallback seeds the new primary with the flag and is itself left unc…_
- test_toggle_creates_the_primary_on_a_fresh_install(store) @L429  _With neither file present, the first toggle creates the primary with the flag._
- test_toggle_route_returns_500_and_keeps_state_when_the_save_fails(monkeypatch) @L437  _The real /api/toggle-pause route answers 500 and leaves the pause state unchang…_
- test_toggle_route_publishes_the_state_after_a_successful_save(monkeypatch) @L457  _The real route saves the desired flag first, then publishes it in memory._
- test_toggle_reads_the_fallback_once_and_never_replaces_it_with_defaults(store) @L474  _A fallback that reads fine once and then fails must not be replaced by a defaul…_
- test_unreadable_primary_leaves_cache_and_disk_untouched(store) @L497  _Reject an unreadable primary without editing the cache or files._
- test_existing_primary_write_failure_does_not_fall_back(store) @L517  _Surface a failed write when the primary would hide a cwd fallback._
- test_no_production_raw_config_saves() @L534  _Reject direct uses of the raw writer outside the store and tests._
- test_source_guard_ignores_foreign_checkout_but_checks_owned_files(tmp_path, monkeypatch) @L557  _CI dependency checkouts are not AB sources; tracked AB files remain guarded._

### `tests/test_pr_intent_statement` -- `tests/test_pr_intent_statement.py`

_LOC~301 · funcs 33 · classes 0 · methods 0 · lambdas 0 · calls 82 · fan-in 0 · fan-out 1_

- test_render_emits_every_section_in_template_order() @L35
- test_render_marks_unstated_sections_explicitly() @L42  _"No guardrail concerns" and "nobody considered guardrails" must not_
- test_rendered_body_is_recognised_as_following_the_template() @L49
- test_a_one_line_body_is_not_the_template() @L54
- test_round_trips_the_intent() @L61
- test_extraction_stops_at_the_next_section() @L68
- test_extraction_tolerates_a_missing_emoji() @L73
- test_extraction_tolerates_heading_level_and_trailing_colon() @L78
- test_unfilled_template_comment_is_not_an_intent() @L83  _The shipped template pre-fills each section with an HTML comment. A PR_
- test_an_unclosed_comment_hides_the_rest_of_the_body() @L94  _A comment whose `-->` was deleted hides everything after it on GitHub,_
- test_a_mid_line_comment_opener_is_plain_text() @L107  _GitHub shows a `<!--` that does not start a line, so an intent that_
- test_a_comment_marker_in_a_fenced_code_block_is_code() @L116  _GitHub shows a fenced code block as typed, comment markers included,_
- test_an_indented_comment_hides_only_itself_when_closed() @L137  _Up to three spaces may indent a comment. A closed one hides only_
- test_a_heading_inside_a_comment_is_not_a_section() @L147
- test_missing_section_extracts_empty() @L156
- test_extract_handles_empty_body() @L160
- test_stated_intent_falls_back_to_the_first_paragraph() @L167  _A PR that ignores the template should still contribute whatever it did_
- test_stated_intent_skips_headings_in_the_fallback() @L175
- test_stated_intent_prefers_the_section_over_the_fallback() @L179
- test_from_issue_quotes_the_issue_because_it_is_the_intent() @L186
- test_from_issue_survives_an_empty_issue_body() @L195
- test_from_issue_truncates_a_huge_issue_body() @L199
- test_pr_paths_reference_the_template(path, needle) @L212
- test_fix_pr_body_is_no_longer_a_bare_one_liner() @L216
- test_fix_pr_body_is_defined_and_guarded() @L221  _PR creation must never fail because a body could not be rendered._
- test_reviewer_prompt_states_when_intent_is_missing() @L229
- test_repo_template_matches_the_module_headings() @L235  _If someone edits .github/pull_request_template.md, extraction must_
- _promote_body_step() @L252
- test_promote_yml_tracks_each_intent_state(state) @L263
- test_promote_yml_reports_a_failed_fetch_as_unknown_not_absent() @L267
- test_promote_yml_does_not_mask_a_rev_list_failure_as_zero() @L273  _`|| echo 0` turned a failed rev-list into a truthful-looking '0_
- test_promote_yml_does_not_hide_the_gh_failure_with_true() @L284  _`gh pr view ... || true` discarded the exit status that tells a failed_
- test_promote_yml_does_not_mask_a_failed_diff_as_zero_files() @L291  _`git diff --name-only | wc -l` prints 0 when the DIFF failed, so an_

### `pr_remediate` -- `pr_remediate.py`

_LOC~1977 · funcs 34 · classes 1 · methods 0 · lambdas 0 · calls 543 · fan-in 29 · fan-out 20_

- update_pr_review(repo, number, **fields) @L44  _Fallback: merge fields into the in-memory PR review record._
- _only_fleet_owned(repo_full_name, paths) @L97  _Does this PR change only files lm syncs into the repo (plus VERSION)?_
- _is_fleet_repo(pr) @L122  _Does the PR's base branch carry lm's synced fleet-rules.md?_
- _latch_fleet_owned(repo_full_name, pr, files, head_sha) @L147  _Latch the PR for this head when it changes only lm-synced files._
- _fleet_owned_reason(repo_full_name, pr, head_sha, key) @L170  _Latch the PR if its files are lm-synced and return the reason, else ""._
- _promotion_evidence_is_actionable(rec) -> bool @L183  _Is there something on the review record that editing a promotion branch could f…_
- _extract_added_lines(raw_patch: str) -> str @L250  _Extract only added diff lines from unified diff patch, or fallback to raw strin…_
- _boundary_content_corroborated(boundary, files) -> bool @L265  _Does the diff's ADDED content actually corroborate a path-matched boundary?_
- check_pr_guardrails(pr: Any, files: Optional[List[Any]]=None, changed_paths: Optional[List[str]]=None, config: Optional[Dict[str, Any]]=None) -> Tuple[bool, Optional[str]] @L302  _Deterministic security and architectural boundary pre-checks for automated PR r…_
- assess_fix_complexity(critique: Optional[str]='', dissent_feedback: Optional[str]='', findings: Optional[List[Dict[str, Any]]]=None, files: Optional[List[Any]]=None, confidence: Optional[float]=None) -> str @L407  _Assess the complexity tier required for PR auto-remediation._
- _clears_merge_bar(rec, config) @L490  _Does this PR ALREADY satisfy the auto-merge gate?_
- remediation_hold_reason(rec) @L561  _Pure: why no automatic fix may run on this review record, or "" when none._
- should_remediate(rec, config) @L581  _THE SINGLE CHOKE POINT that defines AppBuilder's remediation OBJECTIVE._
- remediation_stalled(rec, config) @L827  _The soft stop (review thrash): True once ``pr_remediate_stall_limit``_
- rework_available(rec, config, head_sha) @L839  _True while a PR may still get a consolidated rework: fewer than_
- **class ReworkDeferred** @L847 `(Exception)`
    _A consolidated rework cannot start yet but may on a later scan; the_
- _rework_deferred_at(rec, head_sha) @L853  _When the consolidated rework at ``head_sha`` was first deferred, in_
- _rework_wait_over(rec, config, head_sha) @L866  _True once a deferred consolidated rework at ``head_sha`` has waited_
- _rework_requirements(config, rec) @L877  _The model requirements a consolidated rework runs with, or None when_
- rework_pending(rec, config, head_sha) @L936  _True while a consolidated rework is still to run at ``head_sha``: one_
- _rework_note(rec) @L950  _' after N consolidated rework(s)' once any ran, else '': the hand-off_
- _rework_comment(rec, config, head_sha) @L957  _The PR comment that announces a consolidated rework and what started it._
- ai_fix_ci_repair_ready(rec, head_sha, head_ref) @L977  _Pure: (ready, why) -- may CI be read for a repair of AppBuilder's own fix PR?_
- _ai_fix_ci_failure(repo_full_name, pr, rec, head_sha, config) @L1012  _A description of the red build on AppBuilder's own fix PR at its reviewed_
- skips_docs_only(pr_files, config) @L1038  _True when remediation leaves a PR alone because its diff is proven_
- remediation_pending(rec, config, pr_files=None) @L1052  _The "improve before merging" gate._
- _premium_budget(config) @L1129  _How many remediation attempts a single PR may spend on the premium_
- premium_turn_available(rec, config) @L1142  _True when this PR still has an unused premium escalation turn INSIDE_
- next_remediation_requirements(prev_reqs: Any, failure_kind: Optional[str]=None, tried_key: Optional[str]=None, config: Optional[Dict[str, Any]]=None, attempts: int=0, premium: bool=False) -> Any @L1171  _Step up model complexity tier and exclude tried model on remediation failure._
- auto_remediate_pr(gh: Any, repo: Any, pr: Any, config: Optional[Dict[str, Any]]=None, fix_fn: Optional[Any]=None, deficit: float=0.0, rework: bool=False) -> Tuple[bool, str] @L1265  _Execute automated closed-loop remediation for an open PR with review findings._
- _remediate(gh, repo, pr, config, fix_fn, deficit, rework) @L1307  _auto_remediate_pr's work, run while it holds the PR's claim._
- maybe_auto_remediate(gh: Any, repo: Any, pr: Any, config: Optional[Dict[str, Any]]=None) -> Tuple[bool, str] @L1833  _Entry point called from pr_review._review_one when PR is open, not merged,_

### `tests/test_fleet_checks` -- `tests/test_fleet_checks.py`

_LOC~409 · funcs 32 · classes 0 · methods 0 · lambdas 4 · calls 231 · fan-in 0 · fan-out 1_

- _p(*added, ctx=()) @L7  _A patch whose new side is ctx lines then added lines._
- _file(name, *added, status='modified') @L14
- test_new_inline_api_key_without_vault_is_an_error() @L19  _The TrueNAS case: an appliance API key saved straight into global_config._
- test_vault_handled_backend_but_no_ui_picker_is_an_error() @L30  _The second TrueNAS case: backend fixed, the form had no vault picker._
- test_directory_account_password_input_is_not_a_stored_secret() @L41  _An initial password for a new LDAP/Entra account, marked_
- test_autofill_hint_alone_does_not_exempt_a_stored_secret() @L55  _autocomplete="new-password" is used on stored secrets too (it only stops_
- test_vault_aware_change_passes() @L67
- test_non_secret_names_and_masking_do_not_trip() @L76
- test_vault_rule_only_applies_to_hub_repos_and_not_tests() @L85
- test_storage_dependencies_npm_hardcode() @L92
- _storage(*lines) @L106  _(level, title) of each storage finding for one added .py file._
- test_read_only_sqlite_import_is_a_warning_not_an_error() @L111  _Reading another tool's SQLite file (the AI spend gate reads Copilot CLI's_
- test_docstrings_on_new_functions() @L126
- test_ssrf_and_tenant_scope() @L141
- test_js_syntax(monkeypatch) @L159
- test_worktree_gate(tmp_path) @L168  _AB's pre-push gate sees new and modified files in a local checkout._
- _diff(name, added=(), removed=()) @L187
- test_webui_ratchet_counts_net_change_across_files() @L193  _Moving an escapeHtml call is fine; adding one, an inline handler or a window gl…_
- test_ui_uuid_flags_text_but_not_attributes_or_names() @L206
- test_first_pick_warns_on_first_site_and_notes_first_spoke() @L215
- test_secret_logging_is_an_error_but_set_flags_are_fine() @L222
- test_async_blocking_only_flags_added_calls_in_async_bodies() @L231
- test_copies_and_dead_code_in_a_worktree(tmp_path) @L243
- test_js_function_needs_a_comment_above() @L258
- test_long_python_function_needs_step_comments() @L266
- test_new_route_or_field_needs_a_doc_update() @L275
- test_cli_diffs_since_base_and_fails_only_on_errors(tmp_path, capsys) @L284  _CI entry point: rules run on base...HEAD; errors exit 1, a bad base skips._
- test_cli_allows_version_changes_and_deletions(tmp_path) @L309  _VERSION artifacts and their removal are no longer promotion-owned._
- test_scope_budget_notes_too_many_files_or_lines() @L335  _The NAC change grew from 6 files to 52 in review: more than 15 source_
- test_scope_budget_counts_only_code() @L348  _Tests, docs, comments, blank lines, removed files and deletion-only_
- test_scope_budget_skips_docstrings_but_counts_strings() @L364  _Docstring and comment commits (pxmx 983ca9d9, cs 03194c7d) add no code,_
- test_scope_note_reaches_ci_but_not_the_pr_fix(tmp_path, capsys) @L380  _CI and smoke.sh print the note and still pass; check_fleet_rules, whose_

### `tests/test_twin_parity` -- `tests/test_twin_parity.py`

_LOC~329 · funcs 30 · classes 2 · methods 4 · lambdas 3 · calls 119 · fan-in 0 · fan-out 0_

- _extract(name, src=SRC) @L35
- **class _NoLog** @L43
- _parity() @L48
- _twins(findings) @L58  _Just the cross-repo twin advisories, as (twin_repo, twin_path)._
- _retired(findings) @L66
- test_lm_side_gets_no_twin_advisory(path) @L74
- test_code_change_in_retired_repo_is_flagged(repo, path) @L84
- test_plumbing_in_retired_repo_is_not_flagged(path) @L95
- test_unrelated_repos_get_no_dns_findings() @L100
- **class _Contents** @L108
- _resolver(missing=(), verdict=False) @L126
- _finding(path='dns/.github/scripts/promote.sh') @L134
- test_missing_twin_path_stays_advisory_and_is_not_escalated() @L139
- test_existing_twin_with_no_matching_pr_is_still_a_warning() @L148  _The fix must not disarm the real check._
- test_existing_twin_updated_by_a_matching_pr_is_dropped() @L156
- test_findings_without_a_twin_pass_through_untouched() @L161
- test_the_twin_key_is_always_stripped_before_rendering() @L167
- test_existence_is_cached_so_one_path_is_not_fetched_repeatedly() @L172  _A module-wide refactor can emit many advisories; each extra lookup is a_
- test_escalated_twin_finding_is_flagged_external() @L194
- test_dropped_and_unreachable_twins_carry_no_external_flag() @L201
- test_non_twin_findings_are_untouched() @L213
- _count_external(findings) @L222  _Replicate record_pr_review's counting loop from source._
- test_only_tier1_external_findings_are_counted() @L239
- test_tier1_external_is_recomputed_not_carried_forward() @L252
- _should_remediate() @L263
- _rec(**kw) @L276
- test_all_external_warnings_skip_remediation() @L283
- test_mixed_findings_still_remediate() @L291
- test_errors_always_remediate_even_if_external_matches_warnings() @L302
- test_absent_or_zero_external_count_is_unchanged_behaviour() @L308
- test_no_findings_is_not_treated_as_all_external() @L316
- test_cross_repo_twin_table() @L324  _Aruba client and probe_signatures changes point at their twin repo._

### `tests/test_auth_lifecycle` -- `tests/test_auth_lifecycle.py`

_LOC~770 · funcs 53 · classes 0 · methods 0 · lambdas 10 · calls 426 · fan-in 0 · fan-out 1_

- auth_module(tmp_path, monkeypatch) @L20  _Import auth against isolated temporary config and user-store paths._
- _read(auth) @L32  _Read the test store without exposing it through production APIs._
- test_local_login_and_password_reset_revoke_old_sessions(auth_module) @L37  _A local password produces a usable token, then reset invalidates all old tokens._
- test_external_accounts_cannot_use_or_gain_local_passwords(auth_module) @L50  _SSO refresh repairs only same-provider legacy records and blocks collisions._
- test_external_legacy_hash_is_not_a_local_login(auth_module) @L77  _An old mixed SSO record is rejected by password auth and password reset._
- test_delete_and_recreate_username_does_not_revive_old_cookie(auth_module) @L93  _The delete transaction rotates the global signing key before a name is reused._
- _auth_mutation_routes() @L107  _Load only the account mutation route functions without importing main._
- test_bootstrap_gate_distinguishes_unreadable_store(auth_module, monkeypatch, store_state) @L124  _Only a genuinely empty installation exposes setup; unreadable stores stay close…_
- _oidc_callback_route() @L176  _Load only the OIDC error helper and callback without importing main._
- test_admin_mutation_refreshes_surviving_caller_cookie(auth_module, operation) @L197  _Password reset and account deletion keep a surviving initiating admin signed in._
- test_delete_route_refuses_actor_cookie_target(auth_module) @L228  _Self-delete is refused based on the verified cookie, not request.state.user._
- test_stale_actor_cannot_create_account_after_hash(auth_module, monkeypatch, concurrent_change) @L253  _The create route revalidates the original cookie in its final store lock._
- test_stale_before_mutation_is_401_and_clears_cookie(auth_module, concurrent_change, mutation) @L305  _A prior reset/delete-recreate makes middleware's earlier cookie stale for eithe…_
- test_delayed_route_cookie_cannot_survive_later_actor_change(auth_module, monkeypatch, concurrent_change, mutation) @L346  _A token minted atomically by the route is invalidated by a later actor change._
- test_password_mutation_write_failure_returns_no_replacement_token(auth_module, monkeypatch) @L402  _A failed atomic write cannot return a token signed with an unpersisted key._
- test_first_setup_has_exactly_one_creator_and_session(auth_module, monkeypatch) @L423  _Concurrent bootstrap requests create exactly one account and one valid token._
- test_oidc_collision_returns_error_page_without_session_cookie(auth_module, monkeypatch) @L447  _A refused OIDC collision stops callback completion before any cookie is set._
- test_password_reset_during_hash_rejects_old_login(auth_module, monkeypatch) @L489  _A password authenticated before reset cannot return a usable late token._
- test_delete_during_hash_does_not_resurrect_account(auth_module, monkeypatch) @L515  _Deleting the authenticating account while hashing rejects without stale writes._
- test_reset_after_validated_snapshot_invalidates_late_token(auth_module, monkeypatch) @L543  _If reset follows password validation but precedes signing, the old-key token fa…_
- test_login_stamp_merges_unrelated_account_changes(auth_module, monkeypatch) @L570  _The last-login stamp writes a fresh snapshot rather than an old read-modify-wri…_
- test_missing_secret_repair_rereads_after_concurrent_rotation(auth_module, monkeypatch) @L597  _A stale missing-secret read cannot overwrite a concurrently rotated store._
- test_concurrent_same_name_creation_has_one_winner(auth_module) @L633  _Serialized store writes prevent concurrent account creation from clobbering._
- test_atomic_store_uses_unique_0600_temp_and_cleans_failed_replace(auth_module, monkeypatch) @L651  _Writes use unique private temp files and remove their own temp on failure._
- test_unreadable_store_is_preserved_by_all_mutations(auth_module, monkeypatch) @L684  _Corrupt bytes remain untouched by password, account, secret, and login paths._
- test_last_user_cannot_be_deleted(auth_module) @L705  _Deleting the final admin remains refused and leaves its session valid._
- _signed_payload(auth, payload) @L714  _Create a synthetic token with intentionally malformed payload fields._
- test_malformed_cookies_fail_closed(auth_module, cookie) @L727  _Non-ASCII and malformed cookie shapes never raise or authenticate._
- test_signed_malformed_payload_fails_closed(auth_module, payload) @L742  _Correctly signed but wrongly typed payloads are rejected._
- test_deep_cookie_payload_is_rejected_without_raising(auth_module, valid_signature) @L750  _Malformed deep JSON cannot crash verification, even with a valid test signature._
- test_oidc_provisioning_refuses_local_collision(auth_module, monkeypatch) @L761  _The OIDC helper propagates refused account provisioning before session issue._

### `tests/test_update_singleflight` -- `tests/test_update_singleflight.py`

_LOC~702 · funcs 63 · classes 2 · methods 0 · lambdas 24 · calls 349 · fan-in 0 · fan-out 2_

- activity_guard(monkeypatch) @L19  _Isolate the process-local gate from other tests._
- updater(tmp_path) @L29  _Execute the actual updater against fake git/process I/O and a private marker._
- test_busy_check_cannot_touch_git_or_rollback_state_and_later_check_runs(updater) @L142  _A second call must not enter the deployment transaction owned by a paused call._
- test_unverified_update_defers_before_overwriting_last_known_good(updater) @L168  _The durable marker still protects rollback after restart_pending was cleared._
- test_marker_stat_failure_does_not_authorize_an_update(updater) @L180  _An inaccessible marker is not evidence that no update is pending._
- test_each_owner_exit_releases_the_update_guard(updater, kind) @L192  _Every real success or failure branch must permit a later verified cycle._
- test_absent_marker_retains_normal_baseline_updates(updater, restart_pending) @L207  _A manual restart flag alone must not be confused with an unverified update._
- test_manual_update_runs_blocking_checker_off_the_event_loop(caplog) @L214  _Check thread ownership directly, without a flaky elapsed-time threshold._
- test_active_fix_defers_before_any_checkout_io_then_resumes(updater, activity_guard, caplog) @L239  _A running owner blocks the whole transaction, not just its restart._
- test_update_reservation_blocks_new_admission_until_safe_exit(updater, activity_guard) @L267  _A fix racing the fetch cannot enter while reset and verification run._
- test_fix_cannot_start_during_remote_status_lookup(updater, activity_guard) @L302  _The idle observation and receipt lookup share the same admission barrier._
- test_manual_click_waits_for_scheduled_deferral_then_overrides(updater, activity_guard) @L338  _A click concurrent with a status lookup is not silently discarded._
- test_manual_wait_is_bounded(updater) @L369  _A stuck update check cannot hold the manual route's worker indefinitely._
- test_all_concurrent_fixes_must_finish_before_update(updater, activity_guard) @L383  _One completed owner cannot hide another concurrent live owner._
- test_success_keeps_admissions_closed_until_restart(updater, activity_guard) @L408  _The watchdog may restart immediately after marker publication._
- test_overrides_are_only_manual_or_local_two_am(updater, activity_guard, hour, minute, manual, allowed, caplog) @L441  _An ordinary scheduled check never inherits the manual override._
- test_uncertain_remote_fix_fails_closed_and_later_resumes(updater, activity_guard, status) @L473  _Receipt uncertainty does not mutate disk, and a later clear status resumes._
- test_receipt_read_exception_fails_closed(updater, activity_guard) @L484  _An unreadable receipt journal cannot be interpreted as no work._
- test_failed_rollback_retains_barrier_until_recovered(updater, activity_guard) @L495  _A failed reset is not safe to reopen to new owners._
- test_nested_and_exceptional_fix_owners_release(activity_guard) @L506  _Nested work counts once and exceptions always release the admission._
- test_stale_processing_history_does_not_block_idle_update(updater, activity_guard) @L526  _Persisted processing labels do not imply an in-process owner._
- test_real_fix_entry_points_obey_barrier(activity_guard, module, name) @L541  _Every real fix admission waits before reaching its underlying function._
- test_marker_publication_failure_restores_checkout_before_next_check(updater, stage) @L570  _Unpublished or partial markers must not authorize restart or a new rollback bas…_
- test_failed_rollbacks_cannot_promote_unverified_head_and_recover(updater, kind) @L590  _Every checkout-owning failure retains its exact recovery target until reset is …_
- test_recovery_requires_confirmed_head_and_respects_marker_precedence(updater) @L609  _A no-op reset cannot clear recovery, and a durable verification marker wins._
- test_recovery_target_pins_external_checkout_behavior(updater, head) @L624  _Already-restored HEAD needs no recovery reset; other external HEADs are restore…_
- test_atomic_marker_failure_cleanup_is_explicit(updater, caplog) @L635  _A cleanup error is logged and a leftover temp cannot be a watchdog marker._
- _run_worker_once(updater, check) @L645  _Execute one real worker iteration through its liveness stamp and diagnostics._
- test_worker_logs_active_fix_deferral_without_restart_failure(updater, activity_guard, caplog) @L667  _A suppressed False result still has one INFO log and keeps its heartbeat._
- test_worker_intentional_skip_is_not_a_failed_restart(updater, updated, expected) @L685  _Keep normal skips distinct while preserving existing success/failure logging an…_
- test_real_failed_recovery_is_retained_in_worker_diagnostics(updater) @L691  _A reset that ran and failed must not disappear as an intentional no-work skip._

### `setup/coordinator_env/router` -- `setup/coordinator_env/router.py`

_LOC~1302 · funcs 30 · classes 0 · methods 0 · lambdas 2 · calls 489 · fan-in 0 · fan-out 0_

- _normalize_ollama_url(raw: str) -> str @L37  _Normalize an Ollama endpoint string into an http(s) base URL without trailing s…_
- get_ollama_hosts() -> list @L46  _Return configured Ollama hosts ordered by priority (local default plus any remo…_
- probe_ollama_hosts(timeout: float=2.0) -> dict @L101  _Probe every configured Ollama host and return discovered models plus online/off…_
- discover_ollama_models(timeout: float=2.0) @L130  _Query GET /api/tags on every configured Ollama host and map model_name -> host_…_
- resolve_ollama_host_for_model(model_name: str, discovered=None) -> str @L141  _Resolve the best Ollama base URL serving model_name across configured hosts._
- _ollama_model_installed(model_name: str, installed) -> bool @L158  _Return True if model_name matches an entry in the live Ollama installed set (fa…_
- print_ollama_hosts(timeout: float=2.0) @L172  _Print each configured Ollama host, reachability, and discovered models._
- _https_ssl_context() @L188  _Build a verifying TLS context compatible with corporate root CAs on OpenSSL 3.4…_
- _clean_secret(val: str) -> str @L197  _Return stripped credential value, or empty string for blank or YOUR_* template …_
- get_openrouter_credentials() -> dict @L206  _Return OpenRouter API key (env OPENROUTER_API_KEY first, then providers.json) a…_
- _parse_timeout_s(raw) @L225  _Parse a positive timeout in seconds (minimum 30s), returning None when invalid._
- get_lm_gateway_credentials() -> dict @L238  _Return Lab Manager OpenAI-gateway API key (LM_API_KEY), base URL, and timeout f…_
- get_coordinator_state() -> dict @L266
- set_coordinator_state(state: dict) @L276
- update_coordinator_state(status: str) @L284
- check_guard(target_path: str=None) -> tuple @L301  _Evaluates whether an inline mutation is permitted under Coordinator / Worker ru…_
- get_db() @L338
- seed_baseline_data() @L377  _Seed baseline statistics from verified historical performance._
- reset_database(local_only: bool=False) -> str @L420  _Back up reliability.db and reset scores to clean verified baselines._
- calculate_reliability_score(row) -> float @L439  _Calculates reliability score (0-100 scale) with double penalty for rework._
- update_stats_from_history(conn, model_name: str, window_size: int=50) @L467  _Recomputes model_stats for a given model from its recent job_history window._
- recalibrate_all_models(window_size: int=50) @L494  _Recalibrates all model stats based on a rolling window of recent jobs._
- record_outcome(model_name: str, provider: str, status: str, job_id: str=None, task_type: str='general', repo: str=None, pr_number: int=None, is_rework: bool=False, reviewer_feedback: str='', latency_s: float=0.0) @L504  _Records a task outcome and updates reliability and cooldown metrics._
- get_model_tier(model_name: str) -> int @L645
- _provider_cost_rank(provider: str, model_name: str, task_type: str='', preferred_provider: str=None) -> int @L657  _Rank provider by operational cost so paid models are selected strictly last._
- select_best_worker(task_type: str, preferred_provider: str=None, target_tier: int=None, escalate_from: str=None, exclude_model: str=None) -> dict @L675  _Selects the best available model based on task requirements, complexity tier, a…_
- print_stats(by_task: bool=False, provider: str=None) @L848  _Prints a formatted reliability leaderboard or task-breakdown._
- clear_cooldown(model_name: str=None) @L912
- dispatch_task(task_text: str, model_name: str=None, provider: str=None, task_type: str='general', system_prompt: str=None, target_tier: int=None, escalate_from: str=None) -> dict @L933  _Dispatches a task to the selected worker (Ollama GPU, Google, OpenRouter)._
- main() @L1174

### `tests/test_last_turn_opus_escalation` -- `tests/test_last_turn_opus_escalation.py`

_LOC~320 · funcs 34 · classes 3 · methods 4 · lambdas 0 · calls 140 · fan-in 0 · fan-out 1_

- **class _RecLog** @L23
- **class _Reqs** @L33
- fake_fix_engine(monkeypatch) @L44  _Stand in for fix_engine, which cannot be imported in the test env._
- _next(attempts, config=None, **kw) @L69
- test_early_turns_do_not_narrow_the_pool(attempts, fake_fix_engine) @L77
- test_last_turns_narrow_to_opus_class(attempts, fake_fix_engine) @L83
- test_threshold_is_configurable(fake_fix_engine) @L89
- test_threshold_zero_disables_escalation(fake_fix_engine) @L94
- test_garbage_threshold_falls_back_to_two(fake_fix_engine) @L99
- test_none_config_is_tolerated(fake_fix_engine) @L106
- test_tried_model_is_still_excluded_after_escalation(fake_fix_engine) @L112
- test_prior_exclusions_are_carried_into_the_escalation(fake_fix_engine) @L119
- test_complexity_still_steps_up(fake_fix_engine) @L127
- test_complexity_never_overflows_the_ladder(fake_fix_engine) @L131
- test_broken_fix_engine_does_not_stop_the_retry(monkeypatch) @L135  _A failed escalation must degrade to an ordinary retry, not abort it._
- test_escalation_is_logged(monkeypatch, fake_fix_engine) @L149
- test_auto_remediate_passes_attempts_through() @L157
- test_default_last_turn_allowlist_is_opus_class_only() @L167
- test_sonnet_class_models_may_not_write_the_last_fix(model) @L181  _Sonnet is cost_tier=frontier but could not resolve findings Opus could._
- test_opus_models_may_write_the_last_fix(model) @L197
- test_capability_bars_are_never_expressed_as_a_cost_tier() @L210  _Pin the rule itself: no fix/review gate may key off cost_tier=frontier,_
- _load_exclusion_fns(candidates) @L221  _Extract the two exclusion helpers from fix_engine (not importable)._
- _cands() @L248
- test_exclusions_tolerate_mixed_str_and_tuple(fn) @L255  _Review records persist excluded_models as NAME STRINGS while_
- test_exclusions_are_deterministic(fn) @L268
- test_last_turn_exclusions_keep_opus_and_drop_the_rest() @L274
- test_sole_opus_already_excluded_does_not_empty_the_pool() @L283  _The escalating caller adds tried_key BEFORE calling us, so on the turn_
- test_sole_opus_already_excluded_by_NAME_also_short_circuits() @L294  _Records persist exclusions as name strings, so eligibility has to be_
- test_a_second_selectable_opus_still_allows_narrowing() @L302
- test_never_returns_a_set_covering_every_candidate() @L312  _Whatever the inputs, the result must never exclude the whole pool._

### `tests/test_llm_structured_output` -- `tests/test_llm_structured_output.py`

_LOC~401 · funcs 39 · classes 4 · methods 6 · lambdas 10 · calls 115 · fan-in 0 · fan-out 0_

- _extract(path, assigns, funcs) @L24
- **class _Resp** @L36
- **class _HTTPError** @L41 `(Exception)`
- **class _Logger** @L47
- ns() @L58
- test_schema_becomes_openai_response_format(ns) @L73
- test_schema_is_not_strict(ns) @L81  _strict=True additionally demands additionalProperties:false on every_
- test_json_string_schema_is_parsed(ns) @L89
- test_unusable_schema_yields_no_response_format(ns, bad) @L95
- _wire_post(ns, behaviour) @L103  _behaviour(payload) -> response, or raises. Records every payload seen._
- test_response_format_is_sent_when_schema_given(ns) @L115
- test_no_schema_means_no_response_format(ns) @L123
- test_tool_calls_never_get_response_format(ns) @L129  _Tool-calling and forced-JSON are mutually exclusive on most backends._
- test_caller_payload_is_not_mutated(ns) @L137
- test_unsupported_response_format_degrades_to_plain_request(ns, status, body) @L150  _A model that rejects response_format must still get its answer — the old_
- test_unrelated_http_error_is_not_retried(ns) @L169  _A genuine 400 (e.g. context-length) must propagate, not be masked by a_
- test_server_error_is_not_swallowed(ns) @L182
- _wire_dispatch(ns) @L197
- test_openai_compatible_providers_receive_json_schema(ns, provider, expected) @L227  _The regression: every one of these used to drop json_schema on the floor._
- test_claude_cli_still_receives_json_schema(ns) @L236
- test_providers_without_a_structured_path_are_unchanged(ns, provider, expected) @L249  _These have no response_format equivalent wired up; passing json_schema_
- test_opaque_4xx_body_degrades_to_plain_request(ns, opaque) @L270
- test_informative_4xx_body_is_still_not_retried(ns, informative) @L294  _The opaque-body allowance must not become a blanket retry-on-400: a body_
- test_opaque_body_on_a_5xx_is_not_retried(ns) @L307  _Only 400/404/422 carry the 'you sent something I don't accept' meaning;_
- test_uninformative_body_classifier(ns, body, want) @L327
- **class _UnreadableResp** @L338
    _A 4xx whose body raises on access — a decode error or a connection_
- test_unreadable_4xx_body_is_not_treated_as_opaque(ns) @L350
- test_unreadable_body_still_retries_when_the_exception_names_the_parameter(ns) @L361  _We lost the body, but the exception text itself names response_format —_
- test_genuinely_empty_body_is_still_opaque_and_retried(ns) @L378  _The fix must not regress ab#263: a body that really is empty stays_
- test_missing_response_object_is_not_retried(ns) @L392  _No response at all → no status → nothing to attribute, no retry._

### `tests/test_reviewer_full_file_context` -- `tests/test_reviewer_full_file_context.py`

_LOC~575 · funcs 45 · classes 2 · methods 2 · lambdas 4 · calls 160 · fan-in 0 · fan-out 0_

- _extract(names) @L36
- **class _Logger** @L45
- _build(dispatch_results, fetch=None, fetch_log=None, config=None, context_max_chars=24000, total_max_chars=72000) @L71
- _run_tool_capable(results, **kw) @L126
- _first_user_prompt(calls) @L133
- test_tool_capable_reviewer_receives_the_touched_files() @L137  _The regression: this path used to send the diff and nothing else._
- test_both_touched_files_are_labelled() @L145
- test_tool_capable_context_says_not_to_spend_budget_refetching() @L152
- test_the_tool_is_still_offered() @L159  _Up-front context supplements the tool, it does not replace it._
- test_tools_blind_path_still_gets_context_with_its_own_wording() @L166
- test_context_is_capped_at_the_file_budget() @L181
- test_a_failing_fetch_never_breaks_the_review() @L191
- test_no_fetchable_files_adds_no_header() @L201
- test_missing_repo_or_head_yields_no_context() @L209
- _run_lm(task, repo, head_sha, fetch=None, fetch_log=None) @L215  _Run the lm reviewer turn with a stub lm_complete; return (out, lm_calls, try_ca…_
- test_local_review_accepts_witnessed_file_request_shapes(tmp_path) @L231  _Flat function calls and path-only read_file use the bounded review fetch._
- test_lm_reviewer_receives_the_touched_files(task) @L260  _lm reviewers get the full touched files up front, deferred to local dispatch._
- test_lm_reviewer_degrades_gracefully_without_context(case) @L279  _With no repo or a failing fetch, the unchanged diff is still reviewed locally._
- test_local_review_fetches_additional_source_through_existing_loop(task) @L299  _Local seats inspect out-of-diff files instead of guessing or using cloud._
- test_local_review_includes_proposed_checkout_without_github_ref(tmp_path) @L331  _Issue reviews must read the working tree, not require a GitHub commit._
- test_local_review_dispatch_signal_is_never_swallowed(fail_at_wrapup) @L357  _An uncertain or busy final turn must not become stale success-shaped text._
- _big_diff(n_files=4, per_file=30000) @L394  _A unified diff where each file's section is large (exercises the cap)._
- test_inline_file_context_is_budgeted_not_unbounded() @L405  _Whole files are embedded only up to _REVIEW_CONTEXT_MAX_CHARS._
- test_omitted_files_are_flagged_for_the_fetch_tool() @L426  _A file dropped by the budget is named so the reviewer fetches it, not guesses._
- test_per_file_diff_capping_keeps_every_changed_file() @L446  _One huge file's diff cannot consume the whole diff budget._
- test_per_file_capping_leaves_small_diffs_untouched() @L458
- test_context_budget_tightens_the_inline_cap() @L464  _A caller-supplied context_budget shrinks the cap below the flat budget._
- test_lm_reviewer_sizes_inline_context_to_the_total_budget() @L484  _LM inline context is what's left of the total budget after the prompt._
- test_review_caps_are_seat_aware_for_lm_aliases() @L521  _An LM seat's "model" is an alias (lm:<task>) that never names the serving_
- test_review_deep_seat_truncates_oversized_prompt_to_the_tight_envelope() @L549  _The inline-context cap cannot shrink a base prompt that is ALREADY over the_

### `tests/test_fleet_guardrails_and_agents` -- `tests/test_fleet_guardrails_and_agents.py`

_LOC~452 · funcs 27 · classes 3 · methods 5 · lambdas 0 · calls 98 · fan-in 0 · fan-out 6_

- **class MockFile** @L25
- **class MockPR** @L31
- **class MockRepo** @L52
- test_fleet_invariants_allow_version_changes(path) @L61  _VERSION files are no longer owned by promotion automation._
- test_version_change_does_not_bypass_other_guardrails() @L66
- test_fleet_invariants_blocks_npm_and_lockfiles() @L73
- test_fleet_invariants_blocks_jsx_and_tsx_in_webui() @L82
- test_fleet_invariants_blocks_global_dom_deletion() @L91
- test_fleet_invariants_blocks_unsafe_subprocess_shell() @L108
- test_fleet_invariants_blocks_external_cdns() @L125
- test_fleet_invariants_clean_pr_allowed() @L135
- test_fleet_invariants_pxmx_twin_parity_enforced() @L146
- test_pr_concierge_generates_guidance_and_prompt() @L178
- test_pr_concierge_exhausted_attempts_warning() @L196
- test_pr_concierge_non_dom_error_with_appbuilder_not_misclassified() @L209
- test_twin_sync_detect_drift() @L226
- test_twin_sync_mirror_content() @L245
- test_contract_guard_removed_constant_and_payload_keys() @L260
- test_perf_auditor_detects_blocking_sleep_and_hotpaths() @L283
- test_perf_auditor_resets_scope_on_hunk_headers() @L300
- test_auto_remediate_guardrail_violation_posts_concierge_guidance() @L319
- test_auto_remediate_exhausted_attempts_posts_concierge_guidance() @L335
- test_auto_remediate_pxmx_auto_mirrors_twins() @L363
- test_dom_deletion_or_vendor_removal_allowed() @L383
- test_cdn_removal_allowed() @L392
- test_extract_added_lines_does_not_conflate_yaml_bullets_with_deletions() @L402
- test_perf_auditor_dedent_clears_loop_scope() @L417
- test_contract_guard_unrelated_get_does_not_suppress_warning() @L430
- test_perf_auditor_nested_loop_preserves_outer_scope() @L440

### `tests/test_local_repo_agent` -- `tests/test_local_repo_agent.py`

_LOC~546 · funcs 46 · classes 1 · methods 0 · lambdas 13 · calls 290 · fan-in 0 · fan-out 2_

- _call(name='read_file', arguments=None) @L10  _Make a local protocol tool request._
- test_local_fix_reads_hidden_source_without_mutating_checkout(tmp_path) @L17  _The second model turn receives a real bounded file result._
- test_local_fix_edit_tools_replay_through_normal_fix_parser(tmp_path) @L43  _Local tool edits are restored, then applied through AB's existing guardrails._
- test_local_fix_edit_failure_restores_checkout(tmp_path, failure) @L75  _Failed or interrupted tool edits never leave a partial fix behind._
- test_local_fix_edit_supports_no_change(tmp_path) @L106  _A local model can decline an operational issue without inventing code edits._
- test_local_fix_edit_can_correct_a_syntax_error(tmp_path) @L114  _A later successful edit clears the earlier syntax failure._
- test_local_fix_accepts_a_bare_edit_as_a_guarded_tool_call(tmp_path) @L130  _Some pool models respond with edit arguments rather than the tool envelope._
- test_local_fix_edit_propagates_pool_deferral(tmp_path) @L144  _Pool admission signals survive rollback with their original type._
- test_local_fix_edit_rollback_failure_is_not_a_retryable_reply(tmp_path, monkeypatch) @L167  _Failed restoration must abort instead of retrying against a dirty checkout._
- test_bad_tool_requests_never_reach_an_executor(reply, tools) @L193  _Untrusted JSON must not invent tools or combine calls with a final answer._
- test_flat_tool_call_respects_offered_tools() @L199  _A model's flat function envelope must still pass the tool allowlist._
- test_flat_tool_call_rejects_ambiguous_or_unavailable_requests(reply) @L213  _Alternate envelopes do not permit mixed answers or unoffered tools._
- test_review_read_alias_rejects_unrepresentable_requests(arguments) @L224  _A review alias must not silently discard arguments or run outside review._
- test_review_read_alias_is_not_enabled_by_default() @L232  _The read alias cannot expand the tools offered to other local agents._
- test_serialized_budget_is_checked_before_dispatch() @L239  _Escaped JSON, not just raw message text, counts against the pool limit._
- test_iteration_limit_disables_tools_on_final_turn(tmp_path) @L248  _A local model cannot request an unlimited sequence of source reads._
- test_tool_failure_and_path_escape_are_returned_as_data(tmp_path) @L263  _The local adapter still goes through the checkout's existing path guard._
- test_final_edits_without_prior_read_gives_bounded_read_opportunity(tmp_path) @L289  _A final edits-to-existing-file response is rejected until a read_file is made._
- test_failed_read_file_does_not_count_as_successful_read(tmp_path) @L317  _A read_file that fails (missing path) does not satisfy the read requirement._
- test_no_change_final_edits_does_not_require_read(tmp_path) @L343  _An empty edits map is accepted without requiring a prior read_file._
- test_new_file_only_fixes_map_does_not_require_read(tmp_path) @L361  _A fixes map with only new files (no edits to existing) does not require read_fi…_
- test_iteration_cap_exhausted_without_read_raises_valueerror(tmp_path) @L380  _When the iteration cap is exhausted without a successful read, ValueError is ra…_
- test_fix_edit_invalid_final_is_a_local_fix_error(tmp_path) @L402  _Malformed final output is classified as a retryable local response error._
- test_fix_edit_premature_final_is_nudged_then_reads_and_finishes(tmp_path) @L408  _A real premature final JSON gets a read_file nudge, then the valid final is ret…_
- test_fix_edit_repeated_premature_final_stops_at_step_limit(tmp_path) @L428  _Repeated premature finals are bounded by max_iterations and never change the ch…_
- test_model_supplied_host_nudge_marker_is_not_a_protocol_envelope(tmp_path) @L444  _A host_nudge key in model JSON is ordinary final output, not a nudge request._
- test_bad_anchor_aborts_before_next_unrelated_edit(tmp_path) @L465  _A failed edit_file aborts immediately; the model never sees a third turn._
- test_failed_create_after_successful_edit_aborts_and_restores(tmp_path) @L500  _A failed create_file after a successful edit aborts and restores all touched fi…_
- test_invalid_tool_response_aborts_and_restores(tmp_path, monkeypatch) @L530  _Malformed write results are retryable local errors, not generic exceptions._

### `tests/test_webui_shell` -- `tests/test_webui_shell.py`

_LOC~429 · funcs 29 · classes 0 · methods 0 · lambdas 12 · calls 179 · fan-in 0 · fan-out 5_

- client(monkeypatch, tmp_path) @L25
- test_continuation_lines_join_the_entry_above_them() @L34
- test_a_line_in_another_shape_keeps_its_text() @L42
- test_every_level_spelling_keeps_its_level_and_its_own_row() @L47
- test_logs_page_shows_one_row_per_entry_without_repeating_the_timestamp(client) @L61
- test_hub_logs_page_uses_the_same_viewer(client, monkeypatch) @L69
- test_shell_controls_move_to_footer_without_duplication(client, monkeypatch, path) @L79  _Keep global actions and connection status available on every page._
- test_header_brand_is_not_constrained_to_content_width(client) @L99  _Keep the AppBuilder brand at the header's left edge on wide screens._
- test_update_splash_covers_update_and_restart(monkeypatch, tmp_path) @L106  _An applied update or a manual restart shows the full-screen splash, then reload…_
- test_diagnostics_omits_code_version_card_and_keeps_other_cards(client) @L117  _The Code Version tile is gone, but its stale warning lives on inside the Update…_
- _refresh_diagnostics_script(html) @L134  _The real refreshDiagnostics function source, cut from the served page._
- _run_refresh_scenarios(html, scenarios) @L140  _Run the real refreshDiagnostics once per scenario in Node and return each snaps…_
- test_diagnostics_warning_priority_and_hide_on_normal_refresh(client) @L182  _Stale beats a scheduled update, the banner hides on a later normal refresh, and…_
- test_update_pending_row_follows_watchdog_or_update_pending_independently_of_restart(client) @L205  _Update pending = watchdog_signal OR update.pending, and it does not follow rest…_
- test_diagnostics_refresh_after_code_version_card_removal(client) @L222  _The remaining cards still refresh when the removed elements are absent._
- test_pause_toggle_leaves_the_chip_alone_when_the_save_fails() @L261  _A failed pause save (HTTP 500) must show the error toast, not flip the Stop/Res…_
- test_hub_log_tracebacks_stay_with_their_entry(monkeypatch, tmp_path) @L270
- test_bracketed_levels_and_untimestamped_sources() @L286
- test_syslog_style_hub_file_is_not_folded(monkeypatch, tmp_path) @L292
- test_failed_log_read_shows_as_an_error(client, monkeypatch, tmp_path) @L299
- test_a_traceback_across_the_100_line_cut_keeps_its_entry(client, monkeypatch, tmp_path) @L305
- _tab(html) @L315  _The highlighted sidebar item's label._
- test_every_page_keeps_its_url_under_one_of_four_tabs(client, monkeypatch, path, tab) @L326
- mc_state(monkeypatch) @L354  _Sample stores: a split-verdict PR, a held PR and a fix running now._
- test_dashboard_actions_fit_each_state_and_history_holds_all_activity(client, mc_state) @L371
- test_working_on_now_renders_the_live_card_and_its_fragment_endpoint(client, mc_state) @L384
- test_working_log_endpoint_returns_recorded_details_not_a_none_reply(client, mc_state, monkeypatch) @L395  _The real route and button require output beyond the already-visible step._
- test_working_details_remain_session_protected(client, mc_state, monkeypatch, path) @L412  _Neither details nor the fragment becomes accessible without the existing sessio…_
- test_a_stopped_app_shows_no_next_poll(client, monkeypatch) @L420

### `oidc` -- `oidc.py`

_LOC~629 · funcs 27 · classes 2 · methods 5 · lambdas 0 · calls 204 · fan-in 4 · fan-out 2_

- **class OidcError** @L69 `(Exception)`
    _Raised for any OIDC-flow failure the callback should surface as 4xx._
- _config_store() -> tuple @L78  _Return ``(load_config, update_config)`` from config_store, importable in_
- _bool_env(val, default: bool) -> bool @L86  _Parse an environment flag ("1/true/yes/on") as a bool, or use ``default`` when …_
- **class OidcConfig** @L95
    _Resolved OIDC configuration (``config["oidc"]`` + ``AB_OIDC_*`` env)._
- get_oidc_config() -> OidcConfig @L138  _Load the stored OIDC config from ``config.json`` and layer env on top._
- save_oidc_config(patch: dict) -> dict @L150  _Persist the operator-editable OIDC fields into ``config["oidc"]``._
- redact_config(oidc: dict) -> dict @L182  _A copy of the stored OIDC config safe to return to the WebUI — the secret_
- _state_secret() -> bytes @L196  _HMAC key for the state cookie. Prefers ``AB_OIDC_STATE_SECRET``; else the_
- sign_state_cookie(state: str, nonce: str, code_verifier: str) -> str @L212  _Build the state cookie value: ``state:nonce:verifier:ts`` + HMAC._
- verify_state_cookie(cookie: str) -> tuple | None @L222  _Return ``(state, nonce, code_verifier)`` if the cookie's HMAC is valid and_
- new_pkce() -> tuple @L253  _Return ``(state, nonce, code_verifier, code_challenge)``._
- hmac_eq(a: str, b: str) -> bool @L265  _Compare two strings in constant time (treating None as empty) to avoid timing l…_
- discover(cfg: OidcConfig, http: httpx.AsyncClient | None=None) -> dict @L276  _Fetch + cache the OIDC discovery doc (5 min TTL, so JWKS rotation is_
- authorize_url(cfg: OidcConfig, discovery_doc: dict, state: str, nonce: str, code_challenge: str) -> str @L294  _Build the Entra authorize URL (Authorization Code + PKCE)._
- cert_thumbprint_x5t(cert_pem: bytes) -> str @L318  _``x5t`` header Entra requires: base64url( SHA-1( DER(cert) ) )._
- build_client_assertion(cfg: OidcConfig, token_endpoint: str) -> str @L329  _Build a RS256 JWT ``client_assertion`` signed by the cert's private key._
- _entra_error_detail(resp) -> str @L362  _Extract Entra's ``error_description`` (AADSTS code) from a failed token_
- exchange_code(cfg: OidcConfig, discovery_doc: dict, code: str, code_verifier: str, http: httpx.AsyncClient | None=None) -> dict @L377  _Exchange an authorization code for tokens, authenticating this app to_
- fetch_app_token(cfg: OidcConfig, scope: str, http: httpx.AsyncClient | None=None) -> str @L415  _Mint an app-only (client-credentials) token for AppBuilder's own app_
- fetch_directory_groups(cfg: OidcConfig, http: httpx.AsyncClient | None=None, limit: int=2000) -> list @L454  _List the tenant's Entra groups as ``[{id, displayName}]`` so the admin_
- fetch_jwks(jwks_uri: str, http: httpx.AsyncClient | None=None) -> list @L499  _Fetch the JWKS signing keys._
- _jwk_to_key(jwk: dict) @L508  _Convert one JWKS entry into a key object PyJWT can verify signatures with._
- verify_id_token(cfg: OidcConfig, id_token: str, nonce: str, jwks_keys: list) -> dict @L522  _Verify an Entra id-token (signature/issuer/audience/nonce) and return the_
- extract_member_groups(claims: dict) -> list @L561  _The Entra ``groups`` claim (group object IDs), when present._
- enforce_allowed_group(allowed_group: str, member_of: list) -> None @L570  _If ``allowed_group`` is set, refuse a user who is not in any of the_
- _entra_user_values(claims: dict) -> tuple[str, str, str, str] @L597  _Return the stable username and profile values extracted from verified claims._
- provision_entra_user(claims: dict) -> str @L610  _Provision or refresh a user and return its username, preserving this API._
- provision_entra_user_and_issue_session(claims: dict) -> tuple[str, str] @L622  _Provision an Entra account and sign its session in the same store transaction._

### `tests/test_function_edits` -- `tests/test_function_edits.py`

_LOC~288 · funcs 29 · classes 0 · methods 0 · lambdas 4 · calls 105 · fan-in 0 · fan-out 2_

- _apply(tmp_path, edit, src=SRC, name='m.py', **kw) @L36  _Write src, apply one edit through parse_and_apply; return (ok, new text, feedba…_
- _fe(function, replace, file='m.py') @L45  _Build a function edit._
- test_module_function_replaced(tmp_path) @L50  _A module-level function is replaced whole._
- test_method_via_class_name_and_indent_reapplied(tmp_path) @L56  _Class.name picks the method; an unindented replacement is re-indented, decorato…_
- test_nested_function_found(tmp_path) @L66  _A nested function is found by its bare name._
- test_ambiguous_bare_name_is_a_miss(tmp_path) @L72  _'run' is a module function and a method: ambiguous, so a miss naming the functi…_
- test_unknown_name_is_a_miss(tmp_path) @L79  _A function that does not exist is a miss._
- test_rename_is_a_miss(tmp_path) @L85  _A replacement that renames the function is rejected._
- test_syntax_error_is_a_miss(tmp_path) @L91  _A replacement that does not parse is rejected._
- test_knob_off_is_a_miss(tmp_path) @L97  _With function_edits off the edit is refused with a clear message._
- test_non_py_file_is_not_a_function_edit(tmp_path) @L103  _A non-.py file with a 'function' key is a malformed edit, never applied._
- test_span_helper_edges() @L109  _Unparseable source and a missing name give None._
- test_extra_statement_after_function_is_a_miss(tmp_path) @L115  _A replacement with a second function or statement is not a single-function repl…_
- test_function_not_shown_in_full_is_a_miss(tmp_path) @L121  _A function edit is refused unless the old def appears whole in the code the mod…_
- test_generation_schema_allows_function_edits() @L133  _The structured-output schema must not require 'search', or providers cannot emi…_
- test_shown_in_prompt_keeps_the_part_before_the_cap() @L139  _A file cut by the total-context cap keeps its leading part; a file the cap remo…_
- test_identical_copy_shown_does_not_stand_in(tmp_path) @L147  _Two identical defs but only one shown: an edit naming the unseen one is refused._
- test_earlier_edit_cannot_hide_an_identical_unseen_copy(tmp_path) @L158  _Editing the shown copy first must not make the unseen identical copy look shown._
- test_search_edit_cannot_make_unseen_function_look_shown(tmp_path) @L169  _A search/replace that rewrites an unseen def must not let a function edit repla…_
- test_shown_in_prompt_uses_recorded_offsets_not_quoted_headers() @L180  _A file block quoted inside a.py, with b's code after it, must not count for b w…_
- test_invented_file_is_reported_as_a_miss_not_no_edits(tmp_path) @L190  _An edit to a file the repo lacks tells the retry which file was invented (ab#71…_
- test_wrong_directory_resolves_only_a_unique_basename(tmp_path) @L197  _A wrong directory maps to the one file with that name; duplicates and misses st…_
- _capture_fix_prompt(monkeypatch, tmp_path, error_context) @L216  _Run apply_ai_fix with a stubbed lm_complete and return the coding prompt it sen…_
- test_fix_prompt_advertises_new_file_fixes(monkeypatch, tmp_path, error_context) @L239  _Initial and retry prompts both offer the optional new-file fixes map and drop t…_
- test_fix_prompt_allows_function_replace_only_for_whole_shown_function(monkeypatch, tmp_path, error_context) @L248  _Initial and retry prompts allow a function replacement only when the whole orig…_
- test_mixed_targeted_edit_and_new_file_fix_apply(tmp_path) @L257  _One response edits an existing file and creates a new one; both land through pa…_
- test_new_file_only_fixes_with_empty_edits(tmp_path) @L272  _A response that only creates a new file, with edits as [], is accepted._
- test_generation_schema_fixes_is_optional_string_map() @L282  _'fixes' is an optional object of path -> string; confidence and edits stay requ…_

### `tests/test_pr_fix_local_admission` -- `tests/test_pr_fix_local_admission.py`

_LOC~349 · funcs 33 · classes 3 · methods 5 · lambdas 18 · calls 123 · fan-in 0 · fan-out 1_

- _run(h, **kw) @L20  _Run the harness fix_one_pr, returning (ok, msg, used_model_out)._
- **class RaisingHarness** @L27 `(Harness)`
    _apply_ai_fix raises ``exc`` instead of returning a fix._
- test_manual_unknown_dispatch_holds_the_pr_and_reports_the_fresh_head() @L39
- test_unavailable_pool_holds_and_deferred_waits() @L50
- test_fresh_head_is_used_not_the_saved_record_head() @L60
- test_head_moved_before_checkout_refuses_without_dispatch() @L68
- test_known_success_clears_the_marker_before_the_push() @L78
- test_a_known_failure_clears_the_marker() @L88
- test_an_exception_of_unknown_outcome_leaves_the_marker_intact() @L95
- test_an_existing_hold_refuses_and_nothing_is_dispatched() @L107
- test_marker_save_failure_never_dispatches() @L118  _begin_pr_fix raises when its save fails (it returns no id)._
- test_a_failed_finish_save_keeps_the_hold_managed_but_not_a_deferred_wait() @L127  _The begin marker is durable, so an unknown hold is still represented; a_
- test_a_contended_claim_does_not_touch_the_marker() @L140
- test_override_arriving_before_fix_claim_blocks_only_automatic_fix(monkeypatch, automatic) @L154
- test_an_ordinary_run_does_not_report_admission_blocked() @L177  _A stale flag from a caller's reused dict is cleared, and a clean run never sets…_
- **class DescHarness** @L186 `(Harness)`
    _The locked description fix reports a scripted outcome._
- test_a_description_local_outcome_does_not_fall_through_to_code_generation(status) @L206
- test_a_description_call_uses_the_held_claim_once() @L216  _fix_one_pr calls the locked variant: no second claim, so no recursion._
- test_a_description_admission_refusal_does_not_fall_through_to_code() @L224  _The locked description fix could not begin its marker: report it, run no code f…_
- test_a_description_exception_after_the_marker_does_not_start_code_generation() @L239  _The locked fix raised after its marker began (outcome unknown): stop._
- _regenerate(exc, monkeypatch) @L250  _Build the real _regenerate_pr_description with a call_llm that raises ``exc``._
- test_regenerate_does_not_swallow_local_pool_outcomes(exc, monkeypatch) @L273
- test_regenerate_still_swallows_ordinary_errors(monkeypatch) @L279
- _locked_desc(monkeypatch, regenerate, hold) @L283  _Build the real _fix_pr_description_locked around a fake regenerator._
- test_description_unknown_outcome_holds_and_reports(monkeypatch) @L305
- test_description_refused_by_an_existing_hold_never_calls_the_llm(monkeypatch) @L320
- test_description_ordinary_exception_leaves_the_marker(monkeypatch) @L332
- test_description_known_outcome_clears_the_marker(monkeypatch) @L344

### `tests/test_health_check` -- `tests/test_health_check.py`

_LOC~332 · funcs 28 · classes 3 · methods 3 · lambdas 11 · calls 125 · fan-in 0 · fan-out 3_

- _report(**kw) @L4
- test_healthy_report_has_no_findings() @L12
- test_slow_route_command_and_timeouts_become_findings_with_owning_module() @L16
- test_long_admin_jobs_are_not_reported_as_slow() @L31
- test_llm_worker_commands_are_slow_by_design_but_other_commands_still_report() @L41
- test_a_slow_user_page_next_to_the_admin_api_is_still_reported() @L50
- test_host_pressure_and_log_patterns() @L56
- test_scan_health_respects_disable_and_interval() @L66
- test_dashboard_status_and_history() @L72
- test_scan_health_rejects_error_reply_and_reports_why(monkeypatch) @L84
- test_scan_health_passes_azure_access_settings_to_azure_review(monkeypatch) @L101  _CHAT_AZURE_ENABLED is not a health_check key; it must still reach azure_health._
- test_findings_carry_measurements_for_the_fixer() @L116
- test_saturated_spoke_queue_is_reported_against_its_module() @L129  _A spoke refusing commands (queue full) is a high finding owned by its module._
- test_fleet_data_quality_findings() @L142  _Auto-rack failures, NetBox duplicates and DHCP declines each file one finding._
- test_azure_vm_findings_credits_agent_power() @L158
- test_azure_collect_reads_vms_through_read_only_az(monkeypatch) @L173
- test_netbox_churn_flagged_and_quiet_when_normal() @L196
- test_read_command_called_too_often_is_flagged() @L209
- test_stale_spoke_versions_file_one_finding() @L221  _Health findings remain actionable before and after the hub migration._
- test_no_stale_versions_no_finding() @L235  _No stale spokes means no stale_version finding._
- _cmd_report(count, slow, avg, mx, uptime=3600, timeouts=0) @L241
- test_problem_that_stopped_since_last_check_clears() @L249
- test_hub_restart_or_first_run_uses_the_whole_report() @L260
- test_command_rarely_slow_is_not_reported() @L268
- test_log_rules_ignore_errors_older_than_the_window() @L273
- test_old_traceback_bodies_age_out_and_a_traceback_is_named_by_its_exception() @L280
- test_a_scan_cannot_start_between_another_scans_check_and_claim(monkeypatch) @L294  _The Health page's "run now" thread can race the worker. Scan A is paused_

### `tests/test_hub_agent_stale_hub_secret` -- `tests/test_hub_agent_stale_hub_secret.py`

_LOC~311 · funcs 28 · classes 3 · methods 10 · lambdas 2 · calls 126 · fan-in 0 · fan-out 1_

- _isolate_ab_paths(monkeypatch, tmp_path) @L19
- _sig(secret, challenge) @L28
- _client(monkeypatch, tls_verify, hub_secret='old', recovery_psk='', cleared=None, hub_ws_url='wss://hub.example/ws') @L32
- test_current_signature_verifies(monkeypatch) @L41
- test_rotation_window_signatures_verify_with_older_secret(monkeypatch) @L46
- test_malformed_or_wrong_signatures_fail(monkeypatch) @L52
- test_recovery_psk_fails_closed(monkeypatch) @L58
- **class _WS** @L67
- _handshake(c, proof, has_verified_tls=False, frames=None) @L108
- _proof(**kw) @L130
- test_stale_secret_tls_verified_is_dropped_and_handshake_continues(monkeypatch) @L136
- test_stale_secret_recovery_psk_is_dropped_even_without_tls(monkeypatch) @L144
- test_recovery_psk_verifies_even_without_hub_secret(monkeypatch) @L151
- test_recovery_psk_failure_without_hub_secret_refuses(monkeypatch) @L159
- test_stale_secret_without_tls_or_psk_refuses_and_keeps_secret(monkeypatch) @L167
- test_tls_verify_requires_actual_tls_transport_before_dropping_secret(monkeypatch) @L176
- test_current_hub_secret_ack_omits_rotation_index(monkeypatch) @L185
- test_rotated_hub_secret_ack_includes_rotation_index(monkeypatch) @L192
- test_absent_secret_proof_logs_distinct_warning(monkeypatch, caplog) @L199
- test_recovery_psk_command_persists(monkeypatch) @L209
- _inbound_frame(command, signing_secret=None, **data) @L224  _Build a hub frame using the real wire encoder and synthetic keys._
- _receive_frames(monkeypatch, frames, secret='s', missing_signer=False) @L231  _Run the real receive loop, capturing both dispatch paths and key rotation._
- test_active_session_requires_valid_frame_signature(monkeypatch, command, wire) @L257  _Neither fast nor slow dispatch accepts absent, invalid or altered signatures._
- test_active_session_without_signer_fails_closed(monkeypatch) @L270  _An inconsistent established session must not fall back to unsigned dispatch._
- test_bootstrap_key_immediately_enables_signature_requirement(monkeypatch) @L277  _Initial unsigned provisioning is allowed, but later frames need the new key._
- test_rotation_must_use_old_key_then_switches_to_new_key(monkeypatch) @L288  _A signed rotation changes the required key for the very next frame._
- test_unsigned_rotation_cannot_replace_active_key(monkeypatch) @L303  _Unsigned provisioning is never a rotation exemption for an active session._

### `github_ops` -- `github_ops.py`

_LOC~952 · funcs 26 · classes 1 · methods 0 · lambdas 0 · calls 252 · fan-in 20 · fan-out 4_

- clean_repo_name(name) @L20  _Converts a full GitHub URL or a 'user/repo' string into 'user/repo' format._
- get_monitored_repos(config) @L33  _Extracts and normalizes a list of monitored repositories from config,_
- repo_in_fix_scope(config, repo_name) @L59  _The configured 'owner/repo' spelling of repo_name if it is a monitored or_
- resolve_module_repo(module, monitored_repos, config) @L83  _Maps a Hub log module name to the GitHub repo its issues should be filed in._
- parse_module_repo_map(value) @L125  _Normalises a module_repo_map setting into {module: "owner/repo"}._
- discover_labels(gh_current, monitored_repos) @L171  _Fetches all unique labels from all monitored repositories, including built-in d…_
- _ensure_label(gh_repo, name) @L202  _Create a label on the repo if it doesn't already exist._
- bump_repo_version(repo_path) @L224  _DISABLED — automatic VERSION bumping has been retired._
- trigger_infrastructure_update() @L243  _Ask the configured infrastructure update API to sync; return a short status str…_
- _normalize_for_dedup(text) @L255  _Aggressively normalize text for duplicate comparison._
- _token_set(text) @L266  _Return the token set for text (wrapper around dedup._token_set)._
- _jaccard(a, b) @L272  _Return the Jaccard similarity of two token sets (wrapper around dedup._jaccard)._
- _is_duplicate_match(new_title, new_body, ex_title, ex_body) @L278  _Returns True if a new error matches an existing issue, using normalized +_
- _llm_confirms_same_issue(new_title, new_body, ex_title, ex_body, ex_number=None) @L294  _Ask the LLM whether a new error report describes the SAME underlying_
- find_global_duplicate_issue(gh_current, monitored_repos, error_data) @L359  _Searches across monitored repositories for an existing issue matching the error._
- redact_identity(text) @L532  _Text with UUIDs and IPv4 addresses replaced by <id>/<ip> and spoke-id_
- upsert_recurrence_comment(issue, repo_name, body_text, now=None) @L545  _Record one more occurrence of an issue's error in a single AppBuilder_
- note_recurrence(issue_id, now=None) @L588  _Stamp last_recurrence_at on an issue's AB record (if it has one), so_
- _redact_existing_issue(issue) @L604  _Strip identity data from an older issue's title and body. Best effort._
- _mentions_security_monitor(text) @L614  _True if ``text`` quotes hub security-monitor output (never filed publicly)._
- **class IssueReopenError** @L620 `(RuntimeError)`
    _Raised when a closed duplicate issue cannot be reopened._
- create_automated_issue(gh_current, monitored_repos, gh_repo, error_data, labels=None, raw=False) @L624  _Creates a GitHub issue for a log-detected error, deduplicating globally across …_
- find_existing_pull_request(repo_obj, target_branch, base_branch) @L870  _Checks whether an open pull request already exists for the given head/base pair._
- _ensure_ab_closed_label(repo) @L901  _Ensure the `ab-closed` label exists in repo (create if missing). Best-effort._
- _apply_closed_label(repo, issue, issue_id) @L915  _Best-effort add the `ab-closed` label to an issue being closed (existing_

### `tests/test_dual_panel_composite_scoring` -- `tests/test_dual_panel_composite_scoring.py`

_LOC~412 · funcs 24 · classes 1 · methods 4 · lambdas 13 · calls 151 · fan-in 0 · fan-out 4_

- _extract(path, assigns, funcs) @L9
- **class _DummyLogger** @L21
- pr_env() @L29
- test_dual_panel_both_approve(pr_env) @L44
- test_dual_panel_split_decision(pr_env) @L61
- test_dual_panel_both_deny(pr_env) @L76
- test_single_panel_only(pr_env) @L87
- test_template_syntax_and_rendering() @L100
- test_state_panel_runs_only_once_panel_1_approves(monkeypatch, review, runs) @L161  _Panel 2 costs as much as panel 1; a PR panel 1 did not approve cannot_
- test_a_skipped_panel_2_shows_panel_1s_verdict_not_an_outage(pr_env) @L182  _A panel 2 waiting on panel 1 is not a panel that could not run: the_
- test_panel_2_still_runs_alone_when_panel_1_is_off(monkeypatch) @L207  _The two panels are enabled independently: with panel 1 off, panel 2_
- test_the_wait_has_a_knob_registered_on_by_default(monkeypatch) @L219  _Fleet rule 10.4: every AB feature has a config knob. Off, both panels_
- test_a_switched_off_panel_2_is_off_not_skipped(monkeypatch) @L232  _With panel 2 disabled it must stay off (None from _state_logic_review),_
- test_the_pr_comment_says_a_skipped_panel_2_waits_not_that_it_is_unavailable() @L242
- test_panel_2s_first_retry_is_not_counted_as_panel_1s_second(pr_env) @L249  _Panel 1 queues, then on its retry Approves and panel 2 runs for the_
- test_panels_taking_turns_to_queue_still_reach_the_retry_cap(pr_env) @L265  _Panel 1 down, then panel 2 down, then panel 1 down again at one head:_
- test_the_retry_cap_reads_the_panel_that_is_queued_now(pr_env) @L278  _Panel 1 used both retries, then Approves and panel 2 queues for the_
- test_panel_1_down_and_panel_2_waiting_is_panels_na() @L288  _Neither panel gave a verdict: the row says both are missing._
- test_the_wait_knob_has_a_settings_control() @L300  _Fleet rule: UI for everything, so the knob is not config-file only._
- test_each_head_that_does_not_beat_the_best_review_is_a_stall(pr_env) @L308  _[panels approved, lowest confidence] per head; a re-scan of the same_
- test_a_verdict_without_a_confidence_is_not_a_stall(pr_env) @L329  _Unknown confidence is not 0%: such a head is not scored._
- test_a_small_gain_over_the_best_is_still_a_stall(pr_env) @L338  _The thrash that kept a change going 10 rounds: +0.005 over the best_
- test_the_progress_margin_is_a_setting(pr_env) @L356  _pr_remediate_min_gain 0 is the old strict "beat the best" rule._
- test_a_head_scored_while_panel_2_waited_is_rescored_once_panel_2_runs(pr_env) @L366  _Panel 1 rejected head b, so panel 2 waited and b scored [0, c]: a stall_
- test_each_scored_head_keeps_its_critiques_for_a_rework(pr_env) @L391  _review_history: one entry per head (a re-scan updates it), the last 6_

### `tests/test_edit_guards` -- `tests/test_edit_guards.py`

_LOC~330 · funcs 25 · classes 0 · methods 0 · lambdas 1 · calls 193 · fan-in 0 · fan-out 3_

- test_closest_line_hint_names_a_real_line() @L9  _A near-miss anchor gets the file's real line number and text; nothing close giv…_
- test_set_duplicate_noop_only_when_nothing_changes() @L17  _Repeating an item a set already holds is a no-op; adding to a different set or …_
- test_closest_line_hint_never_echoes_a_secret() @L28  _No hint for config files or credential-named lines, so a value never reaches a …_
- test_code_fixable_findings_are_performance_findings() @L35  _Call-rate and slow-page titles are performance findings, so perf_reject_to_ops …_
- test_repo_grep_context_finds_symbols_in_other_files(tmp_path) @L43  _Code-like symbols are grepped across the checkout, skipping prompt files, plain…_
- test_mask_line_values_hides_url_userinfo_and_backtick_values() @L56
- test_fix_failure_log_records_model_repeat_and_drops_secret_lines(tmp_path, monkeypatch) @L62  _A failed attempt writes one JSON line: model from provider/model, repeat flag, …_
- test_json_failure_log_records_only_safe_parser_metadata(tmp_path, monkeypatch) @L91  _The failure record contains the parser location, never the malformed response._
- test_fix_failure_log_concurrent_writes_across_rotation_keep_every_record(tmp_path, monkeypatch) @L107  _Threads writing around the 2 MB rotation point lose no record._
- test_fix_prompt_text_is_capped_and_a_zero_knob_turns_it_off() @L130  _A long issue body and retry error are cut to their knobs (head kept); short tex…_
- test_coder_gets_a_capped_issue_but_rules_after_it_stay_whole(monkeypatch) @L140  _Only the leading issue text is cut for the coder; text after it is kept, and a …_
- test_fleet_synced_files_are_skipped_outside_lm_only() @L151  _Files lm syncs in are not editable in another repo; lm itself, the repo's own a…_
- test_edit_to_a_synced_file_is_skipped_and_reported_as_fleet_owned(tmp_path) @L161  _A fix touching only a synced file applies nothing and reports fleet_owned_file;…_
- test_guard_does_not_apply_to_a_non_fleet_checkout(tmp_path) @L183  _A repo whose .github/fleet-rules.md lacks lm's marker (or has none) is not sync…_
- test_empty_anchor_on_a_synced_file_does_not_block_the_repos_own_edit(tmp_path) @L194  _An empty-search edit to a synced file is skipped as fleet-owned, so the valid e…_
- test_fleet_owned_reason_needs_every_edit_skipped_and_covers_absent_files(tmp_path) @L207  _A synced file absent from the checkout still reports fleet_owned_file; a missed…_
- _fleet_repo(tmp_path) @L225  _Make a fleet checkout (lm's marker in fleet-rules.md) holding one own file, app…_
- test_stub_edit_beside_a_fleet_owned_fixes_entry_reports_fleet_owned(tmp_path) @L233  _An edit stub for a file also listed in fixes is one target, so a skipped synced…_
- test_repo_prefixed_absent_synced_path_with_empty_search_is_skipped(tmp_path) @L244  _A repo-prefixed new synced path with an empty search is skipped as fleet-owned;…_
- test_whole_file_fix_of_a_synced_file_is_refused(tmp_path) @L256  _A fixes-only whole-file rewrite of a synced file applies nothing, reports fleet…_
- test_whole_file_fix_applies_the_own_file_beside_a_synced_one(tmp_path) @L267  _In one fixes dict the synced file is skipped and the repo's own file is written._
- test_extra_prefix_cannot_reach_a_synced_file_that_exists(tmp_path) @L278  _'pxmx/sub/.github/fleet-rules.md' resolves to the existing synced file, so the …_
- test_full_file_fix_is_checked_on_the_path_it_writes(tmp_path) @L291  _A whole-file fix whose odd prefix resolves to the repo's own agent but writes i…_
- test_in_repo_symlink_cannot_reach_a_synced_file(tmp_path) @L305  _An alias symlinked to the repo root must not let an edit or whole-file fix writ…_
- test_malformed_file_value_beside_a_synced_fix_still_reports_fleet_owned(tmp_path) @L321  _A list-valued file in an edit is ignored; it must not crash the reason selectio…_

### `tests/test_fix_model_ladder` -- `tests/test_fix_model_ladder.py`

_LOC~328 · funcs 24 · classes 1 · methods 1 · lambdas 33 · calls 160 · fan-in 0 · fan-out 5_

- **class _NoLog** @L24
- _load(enumerate_fn) @L29  _Exec the ladder helpers in a stand-in namespace with a fake enumerator._
- _cand(model) @L46
- ns(tmp_path, monkeypatch) @L61  _A namespace whose policy file is a tmp file holding LADDER, with all four candi…_
- test_first_call_seats_the_cheapest_rung(ns) @L70  _With nothing tried, haiku is seated: sonnet, opus and gpt are barred._
- test_each_failed_attempt_moves_up_one_rung(ns) @L77  _A tried haiku (by key) seats sonnet; a tried sonnet (by model name) seats opus._
- test_every_rung_used_returns_none(ns) @L85  _All three rungs tried: None, so the cost-first picker takes over._
- test_missing_policy_or_knob_off_returns_none(ns, tmp_path, monkeypatch) @L91  _No policy file, or FIX_MODEL_LADDER off: None, so the existing picker runs._
- test_rung_falls_back_to_an_enabled_version_of_the_same_family(tmp_path, monkeypatch) @L99  _With only claude-haiku-4.5 enabled, the haiku-5.5 rung seats it instead of jump…_
- test_unconfigured_rung_is_skipped(tmp_path, monkeypatch) @L116  _A ladder rung with no configured candidate is skipped: with no haiku, sonnet is…_
- test_unavailable_rung_is_skipped_not_seated(tmp_path, monkeypatch) @L127  _A rate-limited or dead Haiku is not seated: the ladder moves on to sonnet._
- test_a_second_endpoint_of_a_tried_model_does_not_cost_a_rung(tmp_path, monkeypatch) @L139  _Copilot Haiku tried: the Anthropic Haiku endpoint is barred too, and sonnet is …_
- test_dated_model_id_matches_its_rung(tmp_path, monkeypatch) @L151  _A provider's dated id (claude-sonnet-5.5-20260101) counts as the sonnet rung._
- test_malformed_ladder_entry_falls_back(ns, tmp_path, monkeypatch) @L162  _A ladder entry that is not an object (null, a string) means no ladder, not a cr…_
- test_ladder_climbs_monotonically_past_a_recovered_lower_rung(tmp_path, monkeypatch) @L170  _Haiku skipped while cooling, sonnet tried and failed: opus is seated, not haiku…_
- test_failed_endpoints_are_reported_by_llm_client_and_replayed_by_fix_engine() @L181  _A failed endpoint is recorded in llm_client and replayed into fix_engine's retr…_
- test_local_builder_identity_excludes_the_actual_pool_task(monkeypatch, tmp_path, mapping, target) @L190  _A local fix records the mapped task's model key for retry and review._
- test_diagnostic_retry_can_leave_exhausted_local_stage(monkeypatch, tmp_path) @L207  _The final permitted cloud attempt is not barred by a used-up local-only stage._
- test_cloud_retry_after_cloud_failure_does_not_repeat_local_coder(monkeypatch, tmp_path) @L233  _Local stagnation remains sufficient after a failed cloud attempt._
- test_explicit_coder_routing_is_not_overridden_by_local_first(monkeypatch, tmp_path, routing) @L263  _Pool-only defaults cannot override a user's explicit cloud or pinned provider._
- test_local_fix_edit_setting_selects_the_pool_profile(monkeypatch, tmp_path, enabled, profile) @L280  _The local editing switch can restore the previous read-only fix loop._
- test_tried_dated_endpoint_uses_the_whole_rung(tmp_path, monkeypatch) @L297  _Two providers with different dated Sonnet ids: once one is tried, the rung is u…_
- test_queued_review_keeps_its_builder_model() @L309  _A fix queued for review saves its builder's key and a resume restores it, so a …_
- test_explicit_provider_restriction_skips_the_ladder() @L316  _'Retry with Claude' or local keeps its provider: a rung outside the restriction…_
- test_fix_ladder_models_setting_overrides_the_policy() @L325  _FIX_LADDER_MODELS, when set, is the coding ladder (deduplicated, in order)._

### `tests/test_remediation_contended_budget` -- `tests/test_remediation_contended_budget.py`

_LOC~304 · funcs 29 · classes 3 · methods 5 · lambdas 0 · calls 71 · fan-in 0 · fan-out 2_

- **class MockFile** @L32
- **class MockPR** @L38
- **class MockRepo** @L56
- _run(rec, failure_msg, config=None, model='gemini-3.8-flash') @L61  _Drive auto_remediate_pr once with a fix_fn that fails with `failure_msg`._
- test_the_contended_string_is_recognised() @L82
- test_a_wrapped_contended_failure_is_still_contended() @L86
- test_non_messages_are_not_contended(junk) @L92
- test_contention_and_barrenness_are_disjoint() @L96  _They take different paths and must never be confused for one another._
- test_the_description_fix_lock_is_a_different_message() @L104  _pr_review has a SECOND lock message for the description-rewrite path:_
- test_producer_and_consumer_share_one_source_of_truth() @L114  _pr_review must build the string FROM fix_failures, not respell it --_
- test_contention_does_not_charge_the_remediation_budget() @L124
- test_local_wait_does_not_charge_remediation_budget(status) @L133
- test_local_wait_records_the_head_it_originated_at() @L149  _The wait is stamped with the head the attempt ran against, so a newer head_
- test_local_wait_origin_is_the_freshly_fetched_head_not_the_scan_head() @L168  _The scan's pr.head is stale by the time fix_one_pr fetches the PR. The wait_
- test_local_wait_with_no_origin_fails_closed_and_never_uses_scan_head() @L186  _If fix_one_pr reports no origin, the wait records None rather than falling_
- test_managed_hold_is_not_recreated_after_acknowledgement() @L204  _A late remediation writer must not resurrect an acknowledged hold._
- test_refused_local_admission_does_not_spend_an_attempt() @L220
- test_sticky_local_marker_stops_automatic_remediation(field) @L234
- test_contention_does_not_exclude_the_model() @L241  _The model never answered; blaming it permanently shrinks the pool._
- test_contention_does_not_consume_the_premium_budget() @L249  _The premium turn is the scarcest resource AppBuilder has (default 1 per_
- test_contention_is_marked_so_it_is_visible() @L262
- test_contention_does_not_reach_a_terminal_state() @L268  _It must stay retryable: the lock frees when the in-flight fix ends._
- test_repeated_contention_never_exhausts_the_budget() @L275  _The lock is always released, so contention is transient by construction._
- test_a_genuine_fix_failure_still_charges_the_budget() @L287  _The whole point is that this change is narrow. An anchor miss is real_
- test_a_barren_reply_still_takes_the_barren_path() @L298  _Contention must not have swallowed the pre-existing barren allowance._

### `tests/test_remediation_fleet_owned` -- `tests/test_remediation_fleet_owned.py`

_LOC~298 · funcs 23 · classes 5 · methods 8 · lambdas 1 · calls 93 · fan-in 0 · fan-out 1_

- test_truenas_104_synced_files_are_fleet_owned() @L26  _The real truenas#104 file list is lm-owned, VERSION aside._
- test_any_repo_file_makes_the_pr_not_fleet_owned() @L31  _One repo-local file alongside the synced ones means the PR is remediable._
- test_lm_itself_is_never_fleet_owned() @L37  _lm is the source of these files, so its own PRs are not skipped._
- test_version_only_or_empty_is_not_fleet_owned() @L42  _A VERSION-only or empty diff is not an lm-synced change._
- test_repo_own_agent_and_skill_entries_are_not_fleet_owned() @L48  _A repo's own <repo>-* agent or skill is that repo's file, not lm's._
- test_shared_agent_is_fleet_owned() @L56  _A shared lm agent with no repo prefix is synced, so it is fleet owned._
- test_generic_ai_rules_and_harness_loaders_are_fleet_owned() @L62  _Synced ai-rules.md and generated harness loaders are fleet owned outside lm._
- **class _Head** @L70
- **class _Content** @L79
    _A GitHub contents response carrying decoded_content._
- **class _BaseRepo** @L86
    _The base repo of a PR; get_contents serves .github/fleet-rules.md._
- **class _Base** @L106
- **class _PR** @L112
- clear_fleet_repo_cache(monkeypatch) @L129  _Each test starts with an empty fleet-repo cache._
- isolated_state(monkeypatch) @L135  _Give pr_remediate a fresh state dict and a recorder for update_pr_review._
- test_auto_remediate_skips_truenas_104_even_when_promotion_remediation_enabled(isolated_state) @L149  _The integration path: truenas#104 is never sent to the fix engine, and the skip…_
- test_rename_from_a_repo_file_into_a_synced_dir_is_not_skipped(isolated_state) @L167  _Moving src/local.py into .github/hooks/ changes repo code, so it is not fleet-o…_
- test_a_latched_reason_survives_later_scans(isolated_state) @L180  _On the same head the skip keeps the latch's own reason, prefixed once only._
- test_agents_md_counts_only_alongside_fleet_rules() @L198  _AGENTS.md holds repo text too; only a sync (which also changes fleet-rules.md) …_
- test_the_skip_is_not_recorded_as_a_remediation_failure(isolated_state) @L205  _Nothing ran, so an earlier head's auto_remediate_failure is cleared, not kept._
- test_maybe_auto_remediate_latches_before_the_attempt_limit_and_docs_exits(isolated_state, prior, monkeypatch) @L219  _An exhausted or docs-only fleet-sync head still records the fleet-owned reason._
- test_non_fleet_repo_with_synced_looking_paths_is_not_latched(isolated_state) @L234  _A repo outside the fleet (no fleet-rules.md on its base) is never latched._
- test_fleet_rules_without_the_marker_is_not_a_fleet_repo(isolated_state) @L242  _A base branch whose fleet-rules.md lacks lm's marker is not a fleet repo._
- test_transient_fleet_repo_error_is_not_cached(isolated_state) @L249  _A failed fleet-rules read is retried on the next scan, not remembered as non-fl…_
- test_same_head_promotion_latch_is_rechecked_as_fleet_owned(isolated_state) @L260  _A promotion latch on this head that predates the fleet check gets the fleet rea…_
- test_same_head_fleet_latch_does_not_reread_the_file_list(isolated_state) @L277  _Once the head is latched as fleet-owned, later scans make no get_files call._

### `tests/test_worker_badge_template` -- `tests/test_worker_badge_template.py`

_LOC~297 · funcs 25 · classes 0 · methods 0 · lambdas 0 · calls 103 · fan-in 0 · fan-out 0_

- _steps() @L16  _Return a minimal stepper list for the fixture cards._
- _card(card_id, activity=None, models='', **extra) @L21  _Return a minimal working card with the fields the template reads._
- _render(running=(), flight=()) @L34  _Render _working.html with the given running and in-flight cards._
- _activity(**overrides) @L40  _Return a sanitized activity summary with observed=True and no entries._
- _entry(**overrides) @L53  _Return one sanitized entry with safe defaults._
- test_mixed_local_cloud_and_executing_badges_show_models_and_nodes() @L64  _Mixed request locations show request badges, executing shows model and node._
- test_request_badge_title_says_not_physical_workers() @L81  _The request badge title defines requests as AB requests, not physical workers._
- test_unknown_badge_title_explains_absent_and_waiting_seats() @L91  _Workers-unknown badges explain that absent observations are not zero workers._
- test_confirmed_job_title_says_not_proof_of_inference() @L100  _The confirmed-job badge title disclaims inference and physical nodes._
- test_unknown_location_requests_are_shown_when_positive() @L110  _Unknown-location requests show only when the count is above zero._
- test_waiting_card_with_no_observations_shows_workers_unknown() @L118  _An unobserved card shows Workers unknown and never a zero-worker claim._
- test_missing_activity_key_is_supported_and_shows_workers_unknown() @L127  _Callers that omit activity still render, with Workers unknown._
- test_no_render_ever_claims_zero_workers() @L133  _Across every state, the output never prints a zero-worker count._
- test_assigned_or_requesting_only_shows_workers_unknown() @L147  _Assigned or requesting entries without an executing job show Workers unknown._
- test_some_executing_with_unproven_entries_shows_other_workers_unknown() @L158  _Executing plus an unproven entry shows Other workers unknown._
- test_unknown_top_level_count_is_unproven_too() @L170  _A non-zero top-level unknown count marks other workers unknown._
- test_stale_entry_hides_prior_model_node_count_and_queue() @L177  _A stale entry shows only its state, never prior model, node or queue._
- test_unknown_state_entry_hides_prior_model_node_and_count() @L194  _An unknown-state entry shows its state only, never prior model, node or count._
- test_queued_entries_show_safe_pending_count_by_scope() @L211  _Queued entries show a pending count only for tenant or requester scope._
- test_compact_flight_rows_show_badges_after_now() @L227  _Compact in-flight rows render the same badges after the Now text._
- test_model_and_node_text_is_html_escaped() @L243  _Model and worker names are escaped, so markup cannot reach the page._
- test_historical_model_chain_is_labelled_and_not_current_activity() @L257  _The model chain is prefixed as history and does not create badges._
- test_empty_model_history_renders_no_history_label() @L265  _An empty history renders no Models used so far label._
- test_disabled_aggregate_hides_badges_but_keeps_now_and_history() @L271  _With worker_activity_enabled False, no badges render; Now, steps and model hist…_
- test_enabled_aggregate_shows_badges() @L291  _The default and an explicit True both keep the worker badges._

### `tests/test_fix_publication_outcomes` -- `tests/test_fix_publication_outcomes.py`

_LOC~530 · funcs 36 · classes 3 · methods 7 · lambdas 36 · calls 207 · fan-in 0 · fan-out 4_

- _run_publication(kind='direct', failure=None, store_failure=False, after_store=None, wait_spokes=None) @L25  _Run the actual final publication branch and its actual outer handlers._
- test_outcome_is_durable_before_the_issue_is_closed(kind) @L209  _Even a normal completion must not close before its required history commits._
- test_acknowledged_push_cleanup_does_not_repeat_or_lose_the_publication(kind) @L220  _A failed remote cleanup is not an unacknowledged push rejection._
- test_rebased_acknowledgement_retains_the_actual_new_sha_without_fallback() @L236  _The failed initial push is distinct from a confirmed rebased push._
- test_published_topic_branch_does_not_claim_a_pr_or_become_retryable(failure) @L246  _An uncertain PR result is not proof of no PR, nor an excuse to regenerate._
- test_later_completion_failure_retains_nonretryable_publication_evidence(failure) @L257  _Every actual post-acknowledgement failure path retains the known phase._
- test_non_direct_completion_errors_preserve_the_exact_published_phase(kind, failure) @L272  _PR and shared-branch outcomes must not collapse into an unknown topic phase._
- test_workspace_cleanup_after_completion_preserves_the_published_outcome(kind) @L286  _Even a cleanup error replacing the success return cannot erase publication._
- test_unconfirmed_direct_rejections_and_422_recovery_keep_existing_success_behavior(failure) @L298  _Only acknowledged cleanup errors stop fallback; actual rejections still recover._
- test_lazy_metadata_is_snapshotted_before_publication() @L308  _A post-push getter failure must not discard a known artifact._
- test_required_store_failure_reports_known_evidence_without_failed_rewrite(failure) @L316  _The documented durability limit is explicit, never a success-shaped fallback._
- test_unacknowledged_push_remains_a_real_failure_not_a_published_phase() @L326  _Do not invent publication evidence for a rejected push._
- test_pr_publication_keeps_the_issue_open_until_the_pr_merges(kind) @L335  _A PR is not a landed fix: no close, "fixed" notice, closed label or "resolved" …_
- test_direct_commit_publication_still_reports_and_closes(kind) @L349  _A commit that already landed keeps the existing resolve-and-close behaviour._
- test_open_issue_with_a_pending_fix_pr_is_not_fixed_again(label) @L360  _The still-open issue of a published PR is skipped by every scanner tier._
- _scan_twice(record, label) @L366  _Run the actual scanner twice with one still-open, otherwise eligible issue._
- test_scanner_preserves_publication_and_human_holds_in_every_auto_fix_tier(record, expected, label) @L416  _Human/publication holds skip every tier; retries and triaged work stay eligible._
- test_scanner_resets_cloud_attempts_on_scheduled_failed_retry_and_preserves_otherwise() @L422  _Scheduled failed retries get preserve_cloud_attempts=False; non-retrying dispat…_
- test_failed_issue_closure_does_not_dispatch_another_model_on_later_scans() @L430  _Exercise the actual publication outcome followed by two actual scanner passes._
- _real_scan(monkeypatch, record, pr_state, merged=False, on_get_pull=None) @L437  _Run the real scan_repo_issues and close_merged_ai_fixes over an in-memory store._
- test_scan_holds_then_closed_unmerged_pr_enters_bounded_retry_without_dispatch(monkeypatch, record) @L486  _Real scan + real sweep: no dispatch before reconciliation, then failed retry ba…_
- test_scan_keeps_a_live_open_fix_pr_pending_without_dispatch(monkeypatch, status, before) @L499  _An open PR is neither re-dispatched nor changed by the end-of-scan sweep._
- test_scan_still_dispatches_records_without_a_valid_pr_reference(monkeypatch) @L510  _Missing or invalid PR references keep the prior behavior (the fixer runs)._
- test_sweep_does_not_overwrite_a_newer_operator_decision_after_the_hold(monkeypatch) @L521  _Race guard: a decision made while the sweep reads the PR keeps its compare-and-…_

### `tests/test_pr_remediate` -- `tests/test_pr_remediate.py`

_LOC~370 · funcs 23 · classes 4 · methods 6 · lambdas 8 · calls 104 · fan-in 0 · fan-out 2_

- **class MockFile** @L26
- **class MockPR** @L32
- **class MockRepo** @L50
- test_direct_auto_remediation_refuses_a_human_override(monkeypatch) @L55
- test_automatic_fix_admission_refusal_does_not_spend_an_attempt(monkeypatch) @L63
- test_guardrails_blocks_transport_scheme_tampering() @L77
- test_guardrails_allow_innocuous_change_in_a_boundary_path() @L86  _A boundary path glob proves the PR touched a sensitive FILE, not that it_
- test_guardrails_blocks_hardcoded_psk() @L98
- test_guardrails_blocks_reverse_shell_injection() @L107
- test_guardrails_blocks_tls_verify_bypass() @L116
- test_guardrails_passes_clean_code() @L125
- test_assess_fix_complexity_minor_nits_is_small() @L133
- test_assess_fix_complexity_state_logic_is_medium() @L153
- test_assess_fix_complexity_concurrency_or_reject_is_large() @L169
- test_next_remediation_requirements_escalates_rank_and_excludes_model() @L187
- test_auto_remediate_respects_max_attempt_ceiling() @L203
- test_skeptical_review_prompt_includes_intent_vs_diff_fidelity() @L236
- **class MockHead** @L246
- test_auto_remediate_skips_promotion_branch() @L251  _A promote/* PR must never be rewritten: pushing a remediation commit onto_
- test_auto_remediate_skips_backmerge_branch() @L274
- test_auto_remediate_promotion_skip_is_config_overridable() @L283  _Flag off + a stated objection = the promotion PR is repaired in place._
- test_auto_remediate_promotion_override_still_needs_a_stated_defect() @L301  _Flag off is a narrow permission, not a blanket one (lm#1063)._
- test_audit_warnings_do_not_crash_on_int_findings_count(monkeypatch) @L323  _Regression: the persisted record stores "findings" as an int COUNT and the_
- test_audit_warnings_preserve_existing_items() @L356

### `app_state` -- `app_state.py`

_LOC~1200 · funcs 22 · classes 1 · methods 0 · lambdas 0 · calls 394 · fan-in 27 · fan-out 4_

- update_task_state(task_id, task_name='Unknown Task', action='start', kind='scan', stage=None) @L48  _Manages active tasks and their start times. action can be 'start' or 'end'._
- set_task_step(task_id, step=None, *, stage=None, subject=None, scope=None, model=None) @L114  _Record what an active task is doing right now, for the UI's Working on now card._
- _panel_dissent_stats(review) @L163  _Per-reviewer outcomes inside ONE panel: (dissents, rated, min_conf, unrated)._
- _eviction_protected(rec) @L249  _Return True when a PR record must survive the bounded pr_reviews trim._
- _panel_final(review) @L269  _True when a panel result is terminal (a verdict, a skip or no panel at all)._
- record_pr_review(repo, number, title, url, findings, head_sha, summary='', review=None, review2=None, base_ref='', head_ref='', config=None, strict=False, *, review_identity=None) @L274  _Persist a PR pre-review result so the UI can list/filter 'PRs Reviewed'._
- _stamp_pr_state(rec, prev) @L709  _Keep rec["state_since"]: when the PR entered its current dashboard state._
- submission_pr_snapshot(repo, number) @L721  _Return only the last observed merge outcome and hold reason for a submission._
- **class ReviewPersistenceError** @L741 `(RuntimeError)`
    _A reviewed-head approval could not be persisted._
- pr_approval_snapshot(repo, number) @L745  _Read the reviewed head and approval together under the review lock._
- _override_snapshot(rec) @L756  _Capture the review a human is asked to override._
- pr_override_snapshot(repo, number) @L774  _Return a review and its fingerprint under the state lock._
- approve_pr_override(repo, number, *, head, fingerprint, actor, reason) @L785  _Persist a human override only for the unchanged review and head._
- mark_pr_approved(repo, number, approved=True, *, expected_head=_UNSPECIFIED_HEAD, expected_override=_UNSPECIFIED_HEAD) @L812  _Compare-and-set approval for a reviewed head; unconditional revoke remains supp…_
- _record_merge_milestone(key, fields) @L858  _Add ``key`` to the lifetime merge ledger when ``fields`` turns a merge_
- update_pr_review(repo, number, **fields) @L890  _Merge fields (e.g. merged=True, denied=True) into a reviewed-PR record,_
- pr_merge_totals() @L927  _Lifetime ``{"merged": int, "auto_merged": int}`` for the UI badges._
- _seed_merge_ledger(ledger, pr_reviews) @L942  _Back-fill the ledger from whatever merged records are still in the ring_
- activity_feed_items(processed, now=None, days=FEED_WINDOW_DAYS) @L985  _Issues the dashboard Activity Feed lists. Finished issues show for `days`_
- feed_counts(rows) @L1020  _All activity filter chip counts over `rows`, the very issues the page_
- update_processed(mutator) @L1140  _Commit history and publish its detached feed/counters in transaction order._
- recompute_issue_counters(processed=None) @L1148  _Re-derive the issue counters from the processed store and write them into_
- _publish_issue_counters(processed) @L1160  _Publish an already detached, committed view while holding the store lock._

### `tests/test_head_ci_conclusion` -- `tests/test_head_ci_conclusion.py`

_LOC~268 · funcs 20 · classes 3 · methods 5 · lambdas 2 · calls 82 · fan-in 0 · fan-out 0_

- _load() @L21  _Import pr_actions.head_ci_conclusion without dragging in the service._
- _quiet_logger() @L38
- _fake_gha(monkeypatch) @L45  _The no-runs path asks gh_actions_health whether runs failed to start._
- **class _FakeGha** @L50
    _Stands in for gh_actions_health: which runs never started._
- **class _Resp** @L64
- **class _FakeRequests** @L76
    _Stands in for the `requests` module inside the extracted function._
- _reset() @L92
- _runs(*specs) @L98
- test_no_check_runs_is_unknown_not_success() @L103  _THE critical case: a commit with no checks must never look green._
- test_failure_reports_each_failing_check_by_name() @L122
- test_all_bad_conclusions_count_as_failure(conclusion) @L136
- test_no_verdict_conclusions_are_pending(conclusion) @L143
- test_unrecognised_conclusion_is_unknown(conclusion) @L150
- test_failure_wins_over_pending() @L156  _A red check is actionable now; waiting for a sibling changes nothing._
- test_incomplete_run_is_pending() @L164
- test_parked_run_is_pending_not_failure() @L171  _action_required means GitHub never STARTED the run for a bot-opened PR._
- test_benign_conclusions_are_success() @L182
- test_every_failure_to_observe_is_unknown(setup) @L193  _No evidence is never a verdict -- in either direction._
- test_no_token_makes_no_request_at_all() @L214
- test_queries_the_right_commit_endpoint() @L220
- test_never_raises_on_hostile_payloads() @L230  _This runs inside the merge path; an exception there is an outage._
- main() @L247
- test_runs_that_never_started_are_infra_not_unknown() @L255  _A GitHub Actions outage leaves zero check runs AND zero-job failed_

### `tests/test_lm_complete` -- `tests/test_lm_complete.py`

_LOC~486 · funcs 27 · classes 12 · methods 16 · lambdas 9 · calls 223 · fan-in 0 · fan-out 3_

- _load(client) @L14  _Exec lm_complete and its map from llm_client.py with a fake hub client._
- **class _Client** @L37
    _Records requests and returns a canned reply._
- test_success_uses_mapped_task_and_joins_system_prompt() @L48
- test_json_format_is_forwarded_without_trimming_structured_input() @L54  _Plain callers keep their payload; tool conversations explicitly request JSON._
- test_fix_checkout_drives_local_tools_and_no_shell(tmp_path) @L67  _Production lm_complete, not just the adapter, completes a two-turn read._
- test_fix_edit_profile_executes_pool_tool_turns_and_restores_checkout(tmp_path) @L94  _Pool requests carry each tool result and the final fix is not left applied._
- test_local_fix_full_rewrite_requires_source_read(tmp_path) @L120  _The legacy fixes map cannot bypass source inspection for existing files._
- test_long_tool_read_counts_as_source_inspection(tmp_path) @L144  _An executor-truncated read still supplies source, despite its incomplete JSON._
- test_failed_tool_turn_never_replays_or_falls_through(tmp_path, code, after_read) @L170  _Queue capacity and preserve uncertain dispatch even when ordinary fallback is o…_
- test_local_tools_can_be_disabled_and_task_mapping_still_applies(tmp_path) @L198  _The rollback switch preserves prompt-only behavior, not cloud fallback._
- test_completion_diagnostics_are_safe_and_handle_old_peers() @L209  _Log stop, length and unknown without echoing untrusted output or metadata._
- test_unmapped_disabled_and_failed_calls_fall_through_when_pool_only_is_off() @L233
- test_pool_only_waits_then_raises_and_never_returns_none() @L243
- test_oversized_prompt_is_trimmed_to_the_hub_limit() @L260
- test_busy_pool_is_retried_on_the_poll_interval_until_a_worker_frees() @L267  _A busy pool is polled every lm_pool_poll_s (default 15s), not every minute, and…_
- test_dispatch_outcome_unknown_raises_immediately_no_retry() @L286  _The direct call raises on an ambiguous dispatch without retrying or falling thr…_
- test_capacity_wait_can_be_deferred_without_sleeping_or_falling_back() @L311
- test_empty_and_error_responses_retry_before_succeeding() @L322
- test_missing_reply_is_unknown_not_replayed() @L340
- test_hub_client_distinguishes_not_ready_from_uncertain_dispatch(monkeypatch) @L349
- test_hub_request_classifies_presend_failures_and_ambiguous_dispatch(monkeypatch) @L367
- test_hub_disconnect_releases_pending_requests_without_losing_completed_replies(monkeypatch, disconnect_kind) @L410  _A dropped connection fails dispatched requests rather than waiting for the long…_
- test_unknown_pool_dispatch_cannot_fall_through_picker(monkeypatch) @L470

### `tests/test_local_review` -- `tests/test_local_review.py`

_LOC~337 · funcs 24 · classes 0 · methods 0 · lambdas 11 · calls 126 · fan-in 0 · fan-out 3_

- _git(repo, *args) @L22  _Run git quietly in ``repo``._
- test_change_covers_commits_uncommitted_edits_and_new_files(tmp_path) @L28  _Committed, edited-but-uncommitted and untracked files are all reviewed,_
- test_importing_ab_leaves_no_files_in_the_repo_under_review(tmp_path) @L54  _AB's import writes config.json and ab.log into the working directory;_
- _script(args, cwd) @L72  _Run local_review.py as the skill does, from ``cwd``._
- test_nothing_to_review_has_its_own_exit_code(tmp_path) @L79  _"No change" (exit 3) must not read as "reviewer models unknown" (exit 4)._
- test_a_merge_commit_reaches_abs_merge_only_context(tmp_path) @L88  _AB reads each commit's parents from GitHub; the local PR must carry them_
- test_reviewer_models_come_from_abs_latest_review(monkeypatch) @L117  _The panel models are read from AB's most recently updated review_
- test_no_reviewer_models_is_an_error_not_an_empty_panel(monkeypatch, reply) @L139  _gh failing and AB never having reviewed are both errors: an empty list_
- test_the_newest_ab_review_wins_across_repos(monkeypatch) @L148  _The target repo's own last review can be older than AB's latest panel._
- test_each_panel_is_gated_on_its_own_seats(monkeypatch, tmp_path, capsys) @L160  _AB seats each panel separately; a seat on only one panel must not count_
- test_seats_keep_provider_and_slashed_model_ids(tmp_path, capsys) @L188  _Two providers running the same model are two seats, as in AB, and a_
- _replies(folder, models, **votes) @L203  _Lay out a --out folder as the skill does: reviewers.json plus_
- _gate(folder, capsys) @L216
- test_gate_uses_abs_panel_verdict(tmp_path, capsys) @L222  _A 2-of-3 majority approves a panel, as in AB; both panels must approve._
- test_panel_2_is_skipped_until_panel_1_approves(tmp_path, capsys) @L233  _As in AB, panel 2 waits for panel 1's Approve: its replies are not read_
- test_panel_2_is_pending_after_panel_1_approves_until_it_is_run(tmp_path, capsys) @L244  _Panel 1 Approves and no panel-2 reply exists yet: that is the cue to run_
- test_panel_1_with_no_reply_files_failed_it_is_not_pending(tmp_path, capsys) @L253  _Only panel 2 waits on a prerequisite; panel 1 with no replies is a_
- test_a_missing_reviewer_needs_the_rest_unanimous(tmp_path, capsys) @L262  _A seat with no reply is a failed reviewer, not an absent one: the_
- test_a_reply_without_a_verdict_is_a_failed_reviewer(tmp_path, capsys) @L276  _{"confidence": 0.99} expresses no verdict; it must not approve a panel._
- test_gate_fails_closed_when_a_panel_has_no_replies(tmp_path, capsys) @L285  _A panel that ran but gave no usable reply is not an approval._
- test_no_agents_loaded_is_reported_not_treated_as_no_match(monkeypatch) @L292  _Skills loading while the agents listing fails must surface as an error:_
- test_a_new_round_drops_the_last_rounds_votes(tmp_path) @L309  _Old replies must not be gated as votes on the new change._
- test_seats_in_upgrades_old_opus_5_to_5_5(text, expected) @L334  _Historical copilot/claude-opus-5 seats are upgraded to opus-5.5;_

### `tests/test_reviewer_tool_budget_wrapup` -- `tests/test_reviewer_tool_budget_wrapup.py`

_LOC~293 · funcs 22 · classes 2 · methods 3 · lambdas 5 · calls 90 · fan-in 0 · fan-out 1_

- _extract(names) @L41
- _constant(name) @L50  _Read an int module constant without importing fix_engine._
- **class _Logger** @L60
- _build(dispatch_results) @L70  _Exec _run_reviewer_turn in a synthetic namespace._
- _tool_turn(text) @L119  _A turn that narrates and then asks for a file — never a verdict._
- _run(dispatch_results) @L129
- test_budget_exhausted_still_returns_a_verdict() @L136  _The exact live failure: every turn wants another file, budget runs out._
- test_wrapup_turn_is_sent_without_tools() @L146  _It must be tools-free, or the model can just ask for another file again._
- test_wrapup_prompt_demands_json_and_forbids_more_files() @L155
- test_empty_wrapup_falls_back_to_last_text() @L166  _claude-opus-5 returned '' live — never return None/blow up._
- test_wrapup_missing_text_key_does_not_raise() @L174  _A dict without 'text' must not hit None.strip() — the defect in the_
- test_wrapup_exception_falls_back_to_last_text() @L183
- test_early_verdict_makes_no_extra_call() @L190  _The common case must not pay for the wrap-up turn._
- test_verdict_after_one_fetch_makes_no_extra_call() @L197
- test_iteration_budget_can_reach_the_file_budget() @L203  _A reviewer told it may fetch N files must get enough turns to fetch them_
- test_non_dict_dispatch_result_short_circuits() @L213  _Providers that return a bare string (no tools support) are unaffected._
- test_narration_without_tool_call_still_returns_a_verdict() @L232
- test_narration_stop_asks_for_the_verdict() @L240
- test_narration_is_kept_in_context_for_the_wrapup() @L248  _The model should see its own half-finished reasoning when concluding._
- test_empty_stop_with_no_tool_call_reaches_wrapup() @L256  _The '' case must not be mistaken for a finished answer._
- test_narration_wrapup_failure_falls_back_to_narration() @L264
- test_verdict_with_surrounding_prose_is_accepted_without_a_wrapup() @L269  _Don't burn an extra call when the verdict is merely wrapped in commentary._
- test_tool_protocol_error_degrades_to_wrapup_verdict() @L277  _The live deepseek-r1:70b review_deep failure: the tool dispatch raises an_

### `tests/test_sonnet_55_first_fix_attempt` -- `tests/test_sonnet_55_first_fix_attempt.py`

_LOC~231 · funcs 22 · classes 1 · methods 1 · lambdas 2 · calls 81 · fan-in 0 · fan-out 2_

- **class _NoLog** @L46
- _load() @L51
- _candidates(config=None) @L79
- _allowed(model, patterns) @L86
- _pick(exclude_keys, config=None) @L90  _What the picker seats for a fix request with `exclude_keys` barred._
- _keys_failing(patterns, config=None) @L100  _Keys to exclude so that ONLY models matching `patterns` remain -- the shape_
- _ordinary_turn_exclusions(config=None) @L106  _The exclusion set an ORDINARY remediation turn builds: the write bar, minus_
- test_sonnet_5_5_outranks_opus_in_the_registry() @L117  _The ranking is the half of the change that actually decides the pick._
- test_the_pin_does_not_promote_older_sonnets() @L129  _`claude-sonnet-5.5*` is more specific than `*sonnet*` (specificity 17 vs 6),_
- test_the_pinned_rule_wins_on_specificity_not_list_order() @L137  _Pin the resolution mechanism: if this ever relied on list order, appending an_
- test_sonnet_5_5_is_seeded_into_an_already_persisted_registry() @L147  _The bug this guards is silent and total: an install that already has a_
- test_sonnet_5_5_is_allowed_to_write_code() @L163
- test_sonnet_5_5_is_not_allowed_to_review() @L167  _Widening the write bar must not change who judges the fleet's PRs._
- test_sonnet_5_5_is_not_reserved_as_premium() @L172  _It is an ORDINARY-turn model. If it were also premium, the reserved_
- test_sonnet_5_5_is_not_admitted_to_the_opus_last_turn() @L178  _DEFAULT_LAST_TURN_FIX_ALLOWLIST documents that Sonnet could not resolve_
- test_first_fix_attempt_seats_sonnet_5_5() @L187  _The headline behaviour._
- test_second_attempt_falls_back_to_opus() @L192  _`next_remediation_requirements` adds the tried model to `exclude`, so the_
- test_the_opus_last_turn_is_unchanged() @L200
- test_the_premium_turn_is_unchanged() @L204
- test_the_review_panel_still_seats_opus() @L208
- test_older_sonnet_is_never_seated_to_write() @L212  _Even with every stronger model excluded, Sonnet 5 must not win the fix job._
- test_only_5_5_slipped_through_the_widened_bar(model) @L223
- test_an_operator_override_still_replaces_the_default_bar() @L227  _The widening is a DEFAULT, not a hardcode: an operator who names their own_

### `llm_proxy` -- `llm_proxy.py`

_LOC~759 · funcs 23 · classes 0 · methods 0 · lambdas 2 · calls 280 · fan-in 1 · fan-out 7_

- _wants_agentic(body: Dict[str, Any], cfg: Dict[str, Any]) -> bool @L67  _True when this request should run the server-side agent loop instead of a_
- _proxy_fix_proposal(descriptor: Dict[str, Any], text: str, cfg: Dict[str, Any], gh: Any) -> str @L83  _on_fix_proposal handler for the agentic router. propose_fix itself is_
- _run_agentic(system: Any, a_messages: List[Dict[str, Any]], cfg: Dict[str, Any]) -> Tuple[str, str] @L168  _Run AppBuilder's server-side agent loop for one /v1/messages turn and_
- _interactive_config() -> Dict[str, Any] @L233  _load_config() with interactive routing bounds layered on top._
- _proxy_deadline(cfg: Dict[str, Any]) -> float @L257  _Hard wall-clock ceiling for the whole routing attempt. asyncio.wait_for_
- _configured_key() -> str @L266  _The proxy API key: AB_PROXY_KEY env var first, then llm_proxy_api_key in config…_
- _presented_key(request: Request) -> str @L279  _The key the caller sent, from x-api-key or the Authorization header (Bearer pre…_
- _authorized(request: Request) -> bool @L292  _True only when the caller presented the configured key._
- _system_text(system: Any) -> str @L319  _Anthropic ``system`` is a string or a list of text blocks._
- _stringify_content(content: Any) -> str @L330  _A tool_result's ``content`` is a string or a list of text/other blocks._
- _to_internal_messages(system: Any, messages: List[Dict[str, Any]]) -> List[Dict[str, Any]] @L351  _Translate an Anthropic request's system+messages into AppBuilder's internal_
- _to_internal_tools(tools: Any) -> Optional[List[Dict[str, Any]]] @L413  _Anthropic tools ({name, description, input_schema}) -> internal flat spec_
- _estimate_tokens(system: Any, messages: List[Dict[str, Any]]) -> int @L426  _Rough input-token estimate (~4 chars/token) to drive routing (complexity_
- _clamp_min_ctx(min_ctx: int, cfg: Dict[str, Any], restrict: Optional[str], pin: Optional[str]) -> int @L443  _Cap a context requirement at the largest window the configured fleet can offer._
- _build_requirements(system: Any, messages: List[Dict[str, Any]], has_tools: bool, max_tokens: int, cfg: Optional[Dict[str, Any]]=None) -> LlmRequirements @L473  _Routing requirements for a request: complexity from its estimated size and tool…_
- _to_anthropic_content(result: Any) -> Tuple[List[Dict[str, Any]], str] @L505  _Turn call_llm's return (a text string, or {"text", "tool_calls"}) into_
- _message_envelope(msg_id: str, model: str, blocks: List[Dict[str, Any]], stop_reason: str, in_tok: int, out_tok: int) -> Dict[str, Any] @L542  _Build a non-streaming Anthropic Messages response._
- _sse(event: str, data: Dict[str, Any]) -> str @L558  _Format one server-sent event._
- _stream_events(envelope: Dict[str, Any]) @L564  _Emit a valid Anthropic SSE sequence for an already-computed message._
- messages(request: Request) @L610  _POST /v1/messages: check the API key, then run the agent loop or route one call…_
- count_tokens(request: Request) @L729  _Anthropic's token-count endpoint. Claude Code calls it before some_
- models(request: Request) @L747  _Minimal model list so clients that enumerate models get one coherent id._

### `tests/test_model_registry_ui` -- `tests/test_model_registry_ui.py`

_LOC~263 · funcs 22 · classes 0 · methods 0 · lambdas 0 · calls 72 · fan-in 0 · fan-out 1_

- _section() @L52  _The markup of the Model Registry <section>, start tag to </section>._
- _js_pairs(const_name) @L62  _Extract the ['value', 'label'] pairs from a JS const array literal._
- _js_string_list(const_name) @L72
- _flag_keys() @L78
- test_tab_and_section_are_paired() @L86  _A nav button with no section (or the reverse) renders a dead tab._
- test_registry_field_is_singular_and_inside_the_settings_form() @L94  _The posted field must be unique and still submit._
- test_json_textarea_still_renders_the_server_value() @L115  _The cards are built by parsing this value on load; if the template stops_
- test_old_json_only_editor_left_no_dangling_references() @L122  _The replaced visual editor's ids/functions must be gone TOGETHER -- a_
- test_cost_tier_dropdown_matches_model_registry() @L134
- test_max_complexity_dropdown_matches_model_registry() @L139
- test_speed_tier_dropdown_matches_model_registry() @L144
- test_speed_tier_offers_an_auto_option() @L149  _speed_tier() falls back to a capability_rank-derived prior when a rule_
- test_provider_suggestions_cover_every_shipped_provider() @L156  _A provider present in DEFAULT_MODEL_RULES but missing from the_
- test_provider_is_free_text_not_a_closed_select() @L169  _Providers are operator-configured keys, so the control suggests without_
- test_every_capability_field_is_editable() @L177  _model_registry._CAP_FIELDS is what resolve() consumes. Each must be_
- test_identity_fields_are_editable() @L190  _Without these a rule cannot be created at all, only re-tuned._
- test_capability_rank_is_clamped_to_the_documented_range() @L196  _capability_rank() clamps to 0-100 server-side; the input must not offer_
- test_blank_optional_numerics_delete_rather_than_zero() @L203  _capability_rank and speed_tier both have meaningful fallbacks. Writing 0_
- test_unrecognised_saved_value_is_preserved_in_a_select() @L211  _Opening the tab must never rewrite a value it does not recognise -- a_
- test_every_control_in_the_section_has_a_tooltip() @L221  _check_tooltips.py raises an advisory finding for any added_
- test_javascript_built_controls_carry_tooltips() @L238  _The cards are built in JS, so check_tooltips' markup scan cannot see_
- _main() @L248

### `tests/test_parked_check_release` -- `tests/test_parked_check_release.py`

_LOC~254 · funcs 18 · classes 5 · methods 10 · lambdas 1 · calls 77 · fan-in 0 · fan-out 0_

- _extract(name, src=SRC) @L35
- **class _Resp** @L43
- **class _FakeRequests** @L53
    _Serves one GET payload per poll, and records every approve POST._
- **class _NoLog** @L72
- _release(fake_requests, sleeps=None) @L77
- **class _FakeTime** @L84
    _monotonic() advances 1s per sleep so the loop terminates deterministically._
- _expects() @L99
- test_missing_check_refusal_is_recognised() @L108
- test_other_refusals_are_not_claimed(msg) @L122  _A red check, a missing review or a scope problem are NOT ours to clear;_
- test_a_run_that_parks_later_is_still_released() @L132  _THE REGRESSION. `CI` and `branch-flow` do not park at the same instant._
- test_a_run_is_never_approved_twice() @L143
- test_polling_stops_once_the_queue_is_quiet() @L149  _It must not burn the whole window after the work is done -- this runs_
- test_no_parked_runs_does_not_exit_early() @L158  _Nothing parked yet is the COMMON case right after a PR opens: the runs_
- test_no_token_is_a_no_op() @L168
- test_a_failed_approval_is_not_counted() @L174
- test_a_transport_error_does_not_propagate() @L179
- test_merge_pr_tries_the_release_before_recording_the_refusal() @L192
- test_a_released_pr_is_retryable() @L202  _Returning retryable=False would make pr_review record it as a permanent_
- test_pr_review_does_not_treat_a_release_as_a_refusal() @L213
- test_workflow_release_step_approves_every_parked_run(wf) @L226
- test_missing_check_during_an_actions_outage_is_retryable() @L240  _Checks that never started (zero-job runs) must not be written off as a_
- test_pr_review_holds_on_infra_and_does_not_record_it() @L249

### `os_update` -- `os_update.py`

_LOC~742 · funcs 21 · classes 0 · methods 0 · lambdas 1 · calls 222 · fan-in 2 · fan-out 0_

- _lock_flags(timeout_s: int) -> List[str] @L98  _Return apt options telling it to wait up to timeout_s for the dpkg lock._
- _apt_failure_hint(stderr: str) -> str @L122  _Distinguish stale package indexes from a missing repository._
- _is_root() -> bool @L134  _True when running as root (or on a platform without geteuid)._
- _privileged(action: str, args: Optional[List[str]]=None) -> List[str] @L140  _argv for a root-only step: direct when root, else via the sudo helper._
- _privilege_blocker() -> str @L162  _Why this node can't run apt/reboot itself ("" when it can)._
- _run(argv: List[str], timeout: float) -> subprocess.CompletedProcess @L173  _Run a command with captured text output, a timeout, and the non-interactive apt…_
- detect_capability() -> Dict[str, Any] @L180  _Can this node be OS-updated by us, and how?_
- _reboot_required() -> bool @L207  _Debian marks this file; Proxmox kernel updates set it too._
- _parse_upgradable(text: str) -> List[Dict[str, str]] @L213  _Parse ``apt list --upgradable`` into ``[{package, candidate, current}]``._
- os_release() -> Dict[str, str] @L244  _``{"id": "debian", "codename": "trixie"}`` from /etc/os-release._
- installed_packages() -> List[List[str]] @L259  _Installed packages for the hub's CVE lookup (``os_cve``)._
- _refresh_lists() -> subprocess.CompletedProcess @L284  _Retry only APT lists-lock contention; DPkg::Lock::Timeout does not cover it._
- _dpkg_blocker() -> str @L298  _Numeric dpkg journal entries mean an active or interrupted transaction._
- _supports_dpkg_configure() -> bool @L309  _Check for the fixed recovery action without changing package state._
- _configure_dpkg(deadline: float | None=None) -> subprocess.CompletedProcess @L321  _Finish interrupted configuration, waiting only for a recognized dpkg lock._
- check_updates(refresh: bool=True) -> Dict[str, Any] @L339  _List pending OS package updates. Read-only — never installs anything._
- apply_updates(packages: Optional[List[str]]=None) -> Dict[str, Any] @L410  _Upgrade the node. NEVER reboots, whatever the outcome._
- reboot_node() -> Dict[str, Any] @L562  _Schedule a reboot in one minute (``shutdown -r +1``)._
- _run_with_password(argv: List[str], password: str, max_prompts: int, timeout: int) -> 'tuple[int, str]' @L590  _Run ``argv`` on a pty, typing ``password`` at each password prompt._
- _install_script(helper: bytes, svc_user: str) -> str @L654  _The root-side shell script: install the helper, then the sudoers rule._
- fix_access(username: str, password: str) -> Dict[str, Any] @L682  _One-time: let a non-root node patch itself from now on._

### `submission_routes` -- `submission_routes.py`

_LOC~294 · funcs 21 · classes 0 · methods 0 · lambdas 1 · calls 184 · fan-in 5 · fan-out 5_

- _store() @L18  _Open the private submission store alongside AB's other state._
- _require_admin(request) @L24  _Do not rely solely on router placement for administrative operations._
- _require_tls(request) @L31  _Never accept submission credentials over a plaintext connection._
- _credential(request) @L37  _Extract the restricted key without accepting credentials in URLs._
- _json_body(request, limit) @L46  _Read a bounded JSON object without buffering an unlimited request._
- _managed_repo(repository) @L64  _Resolve only a repository already configured for AppBuilder._
- _dev_head(repository) @L71  _Fetch the exact dev head; never substitute the default branch._
- list_repositories(request: Request) @L96  _List managed repositories available for scoped keys._
- get_review_settings(request: Request) @L110  _Return whether private preliminary reviews are enabled._
- set_review_settings(request: Request) @L117  _Enable or disable private preliminary reviews._
- get_publication_settings(request: Request) @L128  _Return whether automatic PR publication is enabled._
- set_publication_settings(request: Request) @L135  _Enable or disable automatic PR publication._
- create_key(request: Request) @L146  _Register a caller-generated key without returning it._
- list_keys(request: Request) @L168  _List key metadata for administrators._
- revoke_key(key_id: str, request: Request) @L175  _Immediately revoke a submission key._
- list_submissions(request: Request) @L185  _List quarantined submissions for administrators._
- get_submission(submission_id: str, request: Request) @L192  _Show an administrator the exact unexecuted patch._
- reject_submission(submission_id: str, request: Request) @L202  _Reject an unprocessed patch without executing it._
- submit(request: Request) @L215  _Accept an authenticated patch into quarantine, never execute it._
- submission_dev_head(request: Request, repository: str) @L258  _Expose the current dev SHA only for a key's managed repository._
- status(submission_id: str, request: Request) @L277  _Return the caller's submission and last observed PR merge state._

### `tests/test_hub_agent_mtls_materials` -- `tests/test_hub_agent_mtls_materials.py`

_LOC~411 · funcs 28 · classes 1 · methods 3 · lambdas 2 · calls 227 · fan-in 0 · fan-out 1_

- **class _FakeWs** @L21
- _decode_sent(frame) @L33
- _client(base) @L38
- _pair(cn='ab.example') @L52  _A real self-signed (cert PEM, key PEM) pair, so load_cert_chain accepts it._
- _read(path) @L69  _The text of ``path``._
- _reset_env() @L75
- setup_function(_fn) @L80
- teardown_function(_fn) @L86
- test_set_mtls_materials_persists_ca_without_clobbering_ab_client_cert() @L91
- test_install_cert_persists_chain_as_hub_ca_bundle() @L133
- _install_cert_env(name) @L158  _Point the WebUI cert/key and config dir at a fresh scratch dir._
- test_private_keys_and_env_are_owner_only_from_creation(monkeypatch) @L168  _A key must never be created under the umask and chmod-ed afterwards: a_
- test_mismatched_pair_is_refused_and_keeps_the_old_files() @L193  _INSTALL_CERT restarts AB to load the pair; a pair that will not load must_
- test_mismatched_mtls_client_pair_is_refused() @L213  _The same check guards the hub mTLS client identity._
- _old_webui_pair(name) @L230  _Install a working WebUI pair in a fresh scratch dir; return (client, cert, key)._
- test_failed_swap_of_either_file_keeps_the_old_pair(monkeypatch) @L241  _Cert and key are one unit: if replacing either file fails, the ERROR reply_
- test_failed_rollback_is_reported_as_a_mismatched_pair(monkeypatch) @L267  _If the cert swap fails AND the key cannot be put back, the files are a new_
- test_ca_bundle_failure_after_install_replies_error_without_restart(monkeypatch) @L306  _The pair and the hub CA bundle go live together. A failed bundle save after_
- test_failed_staging_writes_nothing(monkeypatch) @L340  _A failure while writing the second staged file (here a failed fsync) must_
- test_unchanged_key_with_failed_chmod_is_rewritten_owner_only(monkeypatch) @L364  _An existing key with the same content but a world-readable mode must not_
- test_cert_file_work_runs_off_the_event_loop(monkeypatch) @L389  _Parsing the pair and fsyncing files must not block the event loop: both_

### `tests/test_os_request_expiry` -- `tests/test_os_request_expiry.py`

_LOC~355 · funcs 35 · classes 0 · methods 0 · lambdas 14 · calls 188 · fan-in 0 · fan-out 1_

- isolated(tmp_path, monkeypatch) @L20  _Keep every request private and make accidental OS actions fail the test._
- write_request(payload, at=None) @L38  _Write a private queued record with an optional legacy publication time._
- test_timeout_with_no_consumer_withdraws_queued_action(isolated) @L46  _The actual timeout path must retire a request rather than execute it later._
- test_consumer_rejects_an_expired_lease(isolated, action) @L58  _A producer that died cannot leave an unbounded deferred action._
- test_legacy_request_expiry_uses_publication_mtime(isolated, action, wait) @L71  _Older producers retain compatibility, not indefinite stale execution._
- test_timeout_after_claim_reports_unknown_without_touching_running_work(isolated, monkeypatch) @L82  _A missing queue entry is not proof that the action was cancelled or failed._
- test_expiry_is_checked_after_the_atomic_claim(isolated, monkeypatch) @L99  _Winning ownership just before expiry does not permit a delayed start._
- test_invalid_lease_is_not_an_unbounded_permission_to_execute(isolated, expires) @L116  _Malformed persisted state fails closed with the matching request id._
- test_stale_status_is_not_an_acknowledgement(isolated) @L125  _An old successful result must not make new unexecuted work successful._
- test_dead_producer_expired_queue_is_replaced_without_executing_old_work(isolated, monkeypatch) @L133  _A released file lock must not leave the service permanently wedged._
- test_second_thread_is_refused_even_when_consumer_already_claimed(isolated, monkeypatch) @L151  _Producer ownership lasts through waiting, not merely while a file exists._
- test_producer_exclusion_also_holds_in_another_process(isolated) @L178  _Independent opens in different processes contend on the real file lock._
- test_exclusive_publication_never_overwrites_a_racing_foreign_request(isolated, monkeypatch) @L195  _An older writer ignoring our lock still cannot be overwritten by link._
- test_foreign_timeout_record_is_preserved_not_deleted_or_restored(isolated, monkeypatch, caplog) @L211  _An unsupported legacy overwrite fails safe without losing its diagnostic file._
- test_failed_publication_leaves_no_queued_action_or_partial_file(isolated, monkeypatch, stage) @L227  _Neither an incomplete JSON file nor failed exclusive publication is executable._
- test_postpublication_temp_cleanup_failure_does_not_discard_real_ack(isolated, monkeypatch, caplog) @L254  _A confirmed publication survives failed removal of its extra hard link._
- test_consumer_losing_atomic_claim_to_timeout_is_a_normal_noop(isolated, monkeypatch) @L278  _A concurrent withdrawal cannot crash the watchdog or start stale work._
- test_invalid_existing_queue_is_not_silently_overwritten(isolated, body) @L293  _Unknown queued state needs an explicit error, never a successful replacement._
- test_status_write_failure_never_reexecutes_a_claimed_action(isolated, monkeypatch) @L301  _A lost acknowledgement remains unknown, not a reason to run apt twice._
- test_live_producer_wait_is_not_extended_by_a_backward_wall_clock_jump(isolated, monkeypatch) @L320  _The persisted lease uses epoch time, but the live wait uses monotonic time._
- test_watchdog_reload_waits_for_os_result_publication(alive) @L337  _Exec must not kill the background OS worker before its status write._

### `tests/test_remediate_before_merge` -- `tests/test_remediate_before_merge.py`

_LOC~328 · funcs 22 · classes 7 · methods 13 · lambdas 10 · calls 87 · fan-in 0 · fan-out 1_

- _extract(funcs, assigns) @L37
- _func(name) @L48
- _call_lines(node, name) @L55  _Line numbers of every call to `name` inside `node`._
- test_review_one_remediates_before_it_merges() @L65
- test_review_one_skips_the_merge_when_a_fix_was_pushed() @L78  _A pushed fix moves the head: every finding/verdict/mergeability answer_
- test_maybe_auto_remediate_reports_whether_it_pushed() @L96
- **class _Logger** @L106
- **class _Comment** @L122
- **class _PR** @L131
- **class _Repo** @L151
- **class _Env** @L155
    _One exec'd _maybe_auto_merge namespace with a stubbed pr_remediate._
- test_merge_is_held_while_remediation_is_still_pending() @L215
- test_merge_defers_if_fix_has_the_claim(monkeypatch) @L222
- test_merge_rechecks_hold_after_claim(monkeypatch) @L232
- test_merge_releases_claim_when_merge_raises(monkeypatch) @L249
- test_merge_rechecks_remediation_after_claim(monkeypatch) @L265
- test_held_merge_records_a_human_readable_reason() @L281
- test_the_merge_gate_hands_remediation_the_prs_files() @L289  _remediation_pending needs the changed files to see a docs-only PR,_
- test_merge_proceeds_once_nothing_is_pending() @L299
- test_a_broken_remediation_check_never_blocks_a_merge() @L305  _Fail OPEN: remediation_pending is an optimisation, not a safety gate._
- test_pending_gate_is_bounded_by_the_attempt_ceiling(attempts, expected) @L319

### `tests/test_remediation_barren_budget` -- `tests/test_remediation_barren_budget.py`

_LOC~246 · funcs 18 · classes 4 · methods 9 · lambdas 2 · calls 48 · fan-in 0 · fan-out 2_

- **class MockFile** @L30
- **class MockPR** @L36
- **class MockRepo** @L54
- _run(rec, failure_msg, config=None, model='gemini-3.8-flash') @L59  _Drive auto_remediate_pr once with a fix_fn that fails with `failure_msg`._
- test_the_three_barren_strings_are_recognised(msg) @L85
- test_a_wrapped_barren_failure_is_still_barren() @L89  _Callers prefix these, e.g. "Fix invocation failed: ..."._
- test_non_messages_are_not_barren(junk) @L96
- test_a_real_fix_failure_is_not_barren() @L100  _An anchor miss IS signal about the fix and must spend the budget._
- test_producer_and_consumer_share_one_source_of_truth() @L108  _pr_review must build these strings FROM fix_failures, not respell them._
- test_barren_reply_does_not_charge_the_remediation_budget() @L124
- test_barren_reply_does_not_exclude_the_model() @L134  _The model was never shown to be incompetent -- only silent._
- test_the_barren_allowance_binds() @L142  _Once spent, a barren reply falls through and charges the budget._
- test_a_substantive_failure_still_charges_the_budget() @L155  _Regression guard: only barren replies get the allowance._
- test_allowance_is_configurable_and_clamped() @L164
- _extract(path, funcs) @L175
- **class _DummyLogger** @L182
- pr_env() @L190
- test_barren_count_survives_the_per_scan_rebuild(pr_env) @L207  _record_pr_review REBUILDS the record every poll from a fixed field list._
- test_barren_count_resets_on_a_new_head(pr_env) @L221  _A barren reply pushes no commit, so head movement means genuinely new_
- test_fail_streak_survives_the_per_scan_rebuild(pr_env) @L231  _The loop guard's streak must outlive the rebuild or its limit never binds._
- test_fail_streak_resets_when_the_head_moves(pr_env) @L240  _A CLI session's pushed fix is new code: it earns a fresh allowance._

### `.github/hooks/ai_budget` -- `.github/hooks/ai_budget.py`

_LOC~463 · funcs 20 · classes 0 · methods 0 · lambdas 0 · calls 173 · fan-in 0 · fan-out 0_

- policy() @L71  _The fleet's gate numbers (USD) from .github/ai-budget.json; the defaults if unr…_
- copilot_home() @L81  _Copilot CLI's config directory: $COPILOT_HOME, else ~/.copilot._
- day_start() @L86  _(today's local date, local midnight as a UTC time in the usage log's format)._
- usage_log() @L93  _A read-only connection to Copilot CLI's usage log, or None when there is none._
- spent_today(since) @L101  _Cloud AI spend (USD) logged since ``since``; None when there is no usage log._
- local_session(session, since, wait_s=2.0) @L114  _True when ``session`` has logged model calls since ``since`` and none cost anyt…_
- gate_today(pol, day) @L154  _Today's gate: the fleet's, or higher when a person reopened it today._
- arg_text(args) @L166  _A tool call's arguments as one string, for matching._
- reopen_attempt(tool, args) @L173  _True when a tool call would reopen the gate or change its state file._
- shell_text(args) @L185  _The shell text of a shell tool call: bash/powershell carry it in_
- status_call(tool, args) @L193  _True for a shell call that only runs ``ai_budget.py status``._
- cloud_copilot_run(text) @L198  _True when shell text starts a ``copilot -p`` run that is not on a local model._
- cloud_fanout(tool, args) @L278  _True when a call starts more cloud model work: a sub-agent on a cloud_
- decide(tool, args, spent, gate, reserve, local=False, overrun=0.0) @L293  _The reason to refuse one tool call, or None to let it run._
- context_text(spent, gate, overrun=0.0) @L327  _What an agent is told about the gate when a session or sub-agent starts._
- hook(cmd) @L350  _Answer one Copilot hook (``check`` or ``context``) read from stdin._
- status() @L377  _Print today's spend and gate._
- reopen(amount) @L399  _A person's override: open the gate for ``amount`` USD more, today only._
- prices() @L418  _Print the per-model prices seen in the last 30 days, in USD per 1M_
- main(argv) @L443  _Run the command in argv[1] (default: status); see the module docstring._

### `main` -- `main.py`

_LOC~913 · funcs 23 · classes 1 · methods 2 · lambdas 0 · calls 217 · fan-in 77 · fan-out 21_

- _bf_bytecode_self_heal() @L32  _Disable .pyc writing when the venv's site-packages is not writable, and log the…_
- configure_logging(default_level=_logging.INFO, *, log_file=None, **_) @L109  _Minimal stand-in for logging_setup.configure_logging (file + console output)._
- get_log_path() @L116  _Return the log file path, falling back to ./ab.log if its folder is not writabl…_
- _tls_enabled() -> bool @L182  _True when both the certificate and key files exist, so HTTPS can be served._
- _sync_webui_cert_from_mtls() @L187  _One LE cert for BOTH roles: use the deployed mTLS/LE cert as the WebUI server_
- _local_health_url() -> str @L249  _Return the local health-check URL, matching the server's scheme and port._
- _set_update_cooldown(config) @L273  _Start the post-update cooldown (POST_UPDATE_COOLDOWN_MINUTES, default 10)._
- _in_update_cooldown() @L288  _Return (in_cooldown: bool, remaining_seconds: float)._
- _auth_exempt(path: str) -> bool @L321  _True when the path can be reached without logging in._
- _wants_json(request: Request) -> bool @L326  _API callers get 401 JSON; browsers get a redirect to the login page._
- require_login(request: Request, call_next) @L337  _Require a logged-in user for every non-exempt path._
- log_requests(request: Request, call_next) @L370  _Log each request and its response status; log failures except malformed bodies._
- _is_malformed_request_body(exc) @L414  _Determine if an exception represents a malformed client request._
- catch_exceptions_mid(request: Request, call_next) @L454  _Turn uncaught exceptions into JSON errors: 400 for bad bodies, 500 otherwise._
- _probe_client_ip(request: Request) -> str @L483  _Best-effort real client IP for a scanner report. If a front proxy stamped_
- _probe_detection_enabled() -> bool @L496  _Per-node toggle for edge HTTPS-port scanner detection. ON unless the_
- detect_https_probe(request: Request, call_next) @L507  _Report scanner requests to the hub and answer them with a bare 404._
- _persist_llm_migration(migrate) @L555  _Run one startup migration on fresh config; flush its logs outside the lock._
- _acquire_worker_singleton() @L808  _True if this process may run the scan workers (i.e. it won the flock)._
- _access_log_filter(record) @L879  _Drop routine uvicorn access lines. Successful UI polling and 404_

### `tests/test_connectivity_outage_alert` -- `tests/test_connectivity_outage_alert.py`

_LOC~225 · funcs 22 · classes 2 · methods 1 · lambdas 8 · calls 79 · fan-in 0 · fan-out 3_

- **class _StopLoop** @L17 `(BaseException)`
    _Ends connectivity_worker's endless loop from the patched sleep._
- _run_worker(monkeypatch, rounds) @L21  _Run connectivity_worker once per entry in `rounds` (the endpoint list each_
- test_outage_is_logged_once_at_error_and_clear_is_noted(monkeypatch) @L53  _Zero endpoints online -> one ERROR per outage (not one per 15-minute check),_
- test_failing_to_enumerate_endpoints_is_not_an_outage(monkeypatch) @L62  _A sweep that could not list the endpoints says nothing about them: it is a moni…_
- test_check_entries_online_raises_when_llm_client_cannot_be_loaded(monkeypatch) @L74  _An import failure must reach the caller instead of returning [] (which reads as…_
- test_throttled_endpoint_is_alive_so_not_an_outage(monkeypatch) @L81  _An endpoint that answered 429 is alive. All-throttled, or throttled plus offlin…_
- test_throttled_is_degraded_not_cleared_and_not_a_silent_second_outage(monkeypatch) @L89  _offline -> throttled -> offline: the 429 sweep is reported as rate-limited, nev…_
- test_outage_clears_only_when_an_endpoint_is_online(monkeypatch) @L100  _offline -> throttled -> online: one ERROR, one rate-limited note, then cleared._
- test_throttled_then_online_without_an_outage_logs_nothing(monkeypatch) @L110  _A sweep that was only ever rate-limited never raised an outage, so coming back_
- test_every_endpoint_unusable_is_an_outage(monkeypatch) @L118  _No key, rejected key, unreachable or model missing: nothing is throttled, so it…_
- test_throttled_is_kept_apart_from_offline_in_the_endpoint_list(monkeypatch) @L125  __check_entries_online marks only a 429 (probe result None) as throttled; a probe_
- **class _Reply** @L144
    _Minimal requests.Response for the probe._
- test_copilot_token_exchange_429_is_throttled(monkeypatch, status, expected) @L154  _The Copilot probe exchanges the GitHub token first. A 429 there is alive-but-th…_
- test_probe_separates_throttled_from_unusable(monkeypatch, status, key, expected) @L170  _Only a 429 is None; a missing or rejected key and a server error are False._
- test_probe_429_is_throttled_for_local_servers_too(monkeypatch, provider, status, expected) @L178  _LM Studio and Ollama share the rule: 429 is None (alive), other failures are Fa…_
- test_probe_network_error_is_offline(monkeypatch) @L184  _An unreachable host is False (every call fails), not None._
- test_healthy_endpoints_log_no_error(monkeypatch) @L194  _An online endpoint never raises the outage ERROR._
- _header_pill(endpoints) @L200  _Render the header's LLM endpoint pill (the real template fragment) for `endpoin…_
- _ep(online, throttled=False) @L210  _One endpoint dict as _check_entries_online builds it._
- test_header_shows_a_throttled_endpoint_as_degraded_not_offline() @L216  _A 429 endpoint is reachable: amber in the header and its hover row, red only wh…_

### `tests/test_request_session` -- `tests/test_request_session.py`

_LOC~293 · funcs 20 · classes 0 · methods 0 · lambdas 3 · calls 127 · fan-in 0 · fan-out 2_

- _block(text, spec) @L37
- test_extract_parses_last_block_and_drops_unknown_keys() @L43
- test_bug_and_feature_ready_when_complete() @L56
- test_bug_required_fields_gate(field, label) @L69
- test_feature_required_fields_gate(field) @L77
- test_intent_title_open_questions_and_bad_levels_block() @L84
- test_scope_problems_reject_bad_paths_and_unknown_repos() @L93
- test_sanitize_context_keeps_known_keys_and_caps_console() @L102
- _sess(spec, events=()) @L111
- test_render_bug_explanation_title_first_trace_on_top() @L119
- test_render_feature_explanation_and_cap() @L134
- test_resolve_repos_defaults_to_all_configured() @L142
- mgr(tmp_path) @L175
- _wait_idle(m, sid, owner=OWNER, timeout=20) @L190
- _calls(m) @L200
- test_flow_interview_submit_and_mark_filed(mgr) @L204
- test_feedback_scope_always_missing_only_when_claimed_ready(mgr) @L253
- test_ownership_and_command_shapes(mgr) @L264
- test_status_uses_request_keys(tmp_path) @L279
- test_sim_manager_scope_unchanged() @L287  _The request kind must not leak into the Simulations Assistant._

### `local_requests` -- `local_requests.py`

_LOC~374 · funcs 25 · classes 1 · methods 1 · lambdas 0 · calls 150 · fan-in 16 · fan-out 3_

- inconclusive(result) @L19  _Return True when a reply proves only that a wait ended, not that inference fini…_
- settled(row) @L30  _Return True when a journal row holds a confirmed terminal result._
- definitive(reply) @L40  _Return True only for a confirmed terminal reply, the one test a cached result i…_
- **class ReceiptScope** @L51 `(str)`
    _Carry request-specific deliveries across an owner's worker threads, not between…_
- _read() @L61  _Unreadable receipts fail closed; they are not an empty queue._
- _change(edit, *, observe_key=None) @L89  _Serialize strict atomic updates independently of mutable issue history._
- _observe(before, rows, observe_key) @L106  _Tell worker activity what this committed write decided; a failure is logged, ne…_
- pending(scope) @L125  _Return only this operation's unresolved requests; never infer completion from a…_
- evidence(scope) @L131  _Identify completed inference observations so a crash cannot count one failure t…_
- consume(scope, request_ids=None) @L137  _Remove only results delivered to this owner stage, after its safe host boundary._
- retire_completed(scope) @L162  _Retire an owner's completed phase; its durable host marker must still protect r…_
- _status(client, row) @L168  _A status lookup cannot start inference, even on an older hub._
- _supports_progress(client) @L175  _True when client.request_sync accepts on_progress/max_total_timeout kwargs._
- _notify_progress(on_progress, info) @L187  _Best-effort delivery of a queue/running status dict to on_progress; replies are…_
- complete(client, payload, scope, timeout, *, on_progress=None, max_total_timeout=None) @L198  _Save identity before dispatch; an unresolved identical turn is queried, never r…_
- reconcile(scope, client) @L275  _Only explicit terminal receipts permit recovery; a hub restart remains unknown._
- status(scope) @L311  _Query through the existing authenticated hub connection, never a new endpoint._
- unresolved_fix_status() @L317  _Check at most one unresolved fix receipt; unknown or unreadable fails closed._
- acknowledge_stopped(scope, request_ids=None) @L355  _Discard only an operator-confirmed stopped operation, never from an automatic r…_

### `tests/test_automerge_refusal_reason` -- `tests/test_automerge_refusal_reason.py`

_LOC~294 · funcs 15 · classes 7 · methods 13 · lambdas 10 · calls 109 · fan-in 0 · fan-out 0_

- _extract(path, assigns, funcs) @L43
- **class _Logger** @L55
- **class _Comment** @L73
- **class _PR** @L86
- **class _Repo** @L107
- **class _Env** @L111
    _One exec'd pr_review namespace with a controllable decision._
- _note_lines(body) @L151
- test_refusal_persists_and_logs_once_then_is_quiet() @L155
- test_changed_reason_replaces_the_single_note_line() @L168
- test_cleared_pr_clears_blocked_reason_and_writes_cleared_note() @L180
- test_head_moved_defers_auto_merge_without_permanent_refusal() @L192
- test_auto_approval_cas_failure_never_calls_merge() @L206
- test_unmerged_response_does_not_record_auto_merged() @L216
- test_comment_body_otherwise_preserved_and_summary_and_cache_check_intact() @L225
- test_automerge_note_format() @L239
- test_failing_comment_edit_is_swallowed_and_field_still_persisted() @L246
- test_no_marker_comment_still_records_the_field() @L254
- test_idempotent_already_merged_is_not_recorded_as_a_refusal() @L260
- test_record_pr_review_preserves_blocked_reason_for_same_head() @L267

### `tests/test_autonomy_recovery` -- `tests/test_autonomy_recovery.py`

_LOC~473 · funcs 30 · classes 0 · methods 0 · lambdas 42 · calls 295 · fan-in 0 · fan-out 7_

- journal(monkeypatch, tmp_path) @L19  _Use a private journal, never the appliance configuration directory._
- test_lost_reply_is_status_only_and_terminal_is_retained(journal) @L25  _A lost reply is not submitted again; a known result outlives the hub TTL._
- test_reconcile_requires_explicit_hub_proof(journal, reply, expected) @L58  _Older hubs and missing receipts never imply permission to replay._
- test_status_transport_unavailable_is_distinct_from_running_or_unknown(journal) @L67  _A status outage queues without claiming a live job, discarding identity or repl…_
- test_changed_prompt_cannot_bypass_unresolved_scope(journal) @L79  _Recomputed review or PR context is not permission to overlap an unknown earlier…_
- test_terminal_delivery_survives_restart_until_specific_consumption(journal) @L99  _Returning a response is not a durable host checkpoint or permission to replay._
- test_parallel_consumers_and_changed_prompts_preserve_other_receipts(journal) @L126  _A delivered reply cannot consume another worker's result or an unresolved reque…_
- test_terminal_cache_write_failure_prevents_delivery(journal, monkeypatch) @L146  _A failed completion write leaves a status-only receipt, not a replayable empty …_
- test_legacy_terminal_results_and_capacity_retry(journal) @L169  _A completed old-hub reply is cacheable; admission refusals cannot stick in the …_
- test_journal_corruption_and_write_failure_prevent_dispatch(journal, monkeypatch) @L185  _A receipt write is mandatory, and malformed rows are not an empty queue._
- test_retry_requires_operator_ack_and_refuses_known_running(journal, monkeypatch) @L202  _The UI/API retry cannot discard unresolved identities without an explicit confi…_
- test_legacy_acknowledgement_does_not_create_journal(journal, monkeypatch) @L228  _Old holds have no receipt and must not require a new configuration-file write._
- test_feature_hold_preserves_pipeline_owner(flagged) @L236  _Manual Retry must resume a retained feature checkpoint, not start an issue fix._
- test_real_patch_restore_and_changed_inputs(tmp_path) @L250  _New files and exact base survive disposal of the original private checkout._
- test_checkpoint_orders_patch_and_receipt_acknowledgement(tmp_path, monkeypatch, journal) @L272  _Both sides of the save/ack crash window recover without replaying a consumed to…_
- test_build_loop_resumes_completed_host_boundary(tmp_path) @L312  _The edit, conversation, counters and final-step budget survive rollback on capa…_
- test_invalid_build_resume_fails_before_inference(tmp_path, field, value) @L358  _Corrupt persisted counters cannot reset the tool budget._
- test_feature_pipeline_resumes_saved_proposal(tmp_path, monkeypatch, journal, pause_at) @L367  _Every local-capacity boundary resumes in a fresh clone without rebuilding compl…_
- test_feature_protocol_stall_selects_cloud_only_after_two_failures(tmp_path, journal) @L438  _Malformed completed inference, unlike a capacity wait, can justify a new coding…_

### `tests/test_panel_dissent_stats` -- `tests/test_panel_dissent_stats.py`

_LOC~214 · funcs 19 · classes 0 · methods 0 · lambdas 0 · calls 32 · fan-in 0 · fan-out 0_

- _load(path, name) @L21
- test_all_reviewers_approve() @L32  _All reviewers approve with high confidences._
- test_one_reviewer_dissents_inside_an_approving_panel() @L42  _One reviewer dissents while others approve._
- test_request_changes_counts_as_a_dissent() @L52  _A 'Request changes' verdict counts as a dissent._
- test_verdict_matching_is_case_and_whitespace_insensitive() @L62  _Verdict matching is case and whitespace insensitive._
- test_percentage_confidences_are_normalised() @L72  _Confidences given as percentages are normalised to 0-1._
- test_confidence_is_clamped_to_one() @L82  _Confidences greater than 1 are clamped to 1, and less than 0 to 0._
- test_missing_confidence_is_ignored() @L98  _Missing confidence is ignored, but the verdict is still counted._
- test_missing_verdict_is_not_rated() @L108  _Missing verdict is not counted as rated._
- test_unparseable_confidence_is_skipped() @L118  _Unparseable confidence is skipped without raising an exception._
- test_non_dict_entries_are_skipped() @L128  _Non-dict entries in the reviews list are skipped._
- test_empty_or_missing_inputs(review) @L141  _Empty or missing inputs return (0, 0, None)._
- test_a_panel_that_failed_to_run_reports_nothing() @L145  _A panel that failed to run reports nothing._
- test_a_failed_seat_is_not_silently_unanimous() @L159  _The headline defect: a two-seat panel where one seat errored and one_
- test_blank_and_whitespace_verdicts_count_as_unrated() @L171  _A verdict key that is present but empty is still nothing we can score._
- test_unrated_seat_still_contributes_its_confidence() @L179  _A seat that reported a number but no parseable verdict still told us how_
- test_dissent_still_outranks_unrated() @L190  _An explicit dissent and an unreadable seat are counted separately._
- test_whitespace_only_verdict_is_unrated_not_a_dissent() @L199  _ab#278 panel finding: `""` was bucketed as unrated but `"   "` is truthy_
- test_blank_and_whitespace_verdicts_agree() @L210  _`""`, `None` and `"  "` are all 'we did not hear from this seat'._

### `watchdog` -- `watchdog.py`

_LOC~635 · funcs 19 · classes 0 · methods 0 · lambdas 0 · calls 210 · fan-in 0 · fan-out 1_

- _bf_bytecode_self_heal() @L31  _Disable .pyc writing when the venv's site-packages is not writable, and log the…_
- configure_logging(default_level=_logging.INFO, *, log_file=None, **_) @L134  _Minimal stand-in for logging_setup.configure_logging (file + console output)._
- load_update_state() @L146  _Load the persisted update state, or a fresh default if missing or unreadable._
- save_update_state(state) @L157  _Write the update state to disk; failures are logged, not raised._
- is_service_active() @L165  _Return True when systemd reports the ab service as active._
- read_startup_stamp() @L174  _Return the commit hash the running process booted on, or None._
- read_startup_time() @L183  _Return the datetime this process booted, or None._
- check_updater_staleness() @L193  _Force a restart if updater_worker has gone silent._
- spawn_restart() @L231  _Detached `systemctl restart ab` that survives this process dying. The_
- handle_restart_request() @L247  _Consume a restart request from the cap-locked main service and restart it._
- rollback() @L267  _Reset the app checkout to the last known-good commit and restart the service._
- _write_ollama_status(state, stream, returncode=None) @L305  _Write the Ollama setup progress (state, output, exit code) for the main service…_
- _reset_stale_ollama_status() @L315  _On startup, mark a leftover 'running' status as failed so the main_
- handle_ollama_setup_request() @L338  _Run the privileged ollama-setup helper on behalf of ab.service._
- _write_claude_status(state, stream, returncode=None) @L402  _Write the Claude CLI install progress for the main service to poll._
- handle_claude_install_request() @L412  _Install the Claude Code CLI on behalf of ab.service._
- _maybe_reload_on_code_change(orig_mtime) @L476  _Re-exec the watchdog if watchdog.py changed on disk since we started._
- handle_os_update_request() @L507  _Run an OS Updates apply/reboot queued by ab.service (see_
- main() @L527  _Watchdog main loop: handle delegated requests, then verify any pending update._

### `ai_spend` -- `ai_spend.py`

_LOC~219 · funcs 17 · classes 1 · methods 0 · lambdas 1 · calls 111 · fan-in 7 · fan-out 3_

- **class GateClosed** @L44 `(Exception)`
    _A paid model call refused because today's AI spend gate is closed._
- _ledger_file() @L48  _Where today's spend is kept (CONFIG_DIR is read at call time so tests can move …_
- policy() @L53  _The fleet's gate numbers (USD) and prices from .github/ai-budget.json; defaults…_
- price_of(model, prices) @L66  _USD per 1M tokens for ``model``: its row (ignoring any vendor/ prefix or_
- metered(provider, model, config) @L76  _True when a call to this model is paid: not self-hosted and not cost tier "free…_
- _tokens(value) @L83  _About how many tokens ``value`` holds (4 characters a token), for replies that …_
- _today() @L91  _Today's local date: the gate's day._
- _load(day) @L96  _Today's ledger: in memory, else from disk, else a new one. The caller holds _LO…_
- _save() @L111  _Write the ledger to disk. The caller holds _LOCK; a failure keeps the count in …_
- _gate(pol, led) @L119  _Today's gate: the fleet's, or higher when a person reopened it today._
- status(config=None) @L124  _Today's spend and gate, for the topbar, the API and the call path._
- closed(config) @L138  _True when the gate is on and today's spend has reached it._
- blocks(provider, model, config) @L149  _True when the gate is closed and this call would be paid._
- seconds_left_today() @L154  _Seconds until local midnight, when a closed gate opens by itself._
- start_tally() @L161  _Start counting the cost of this thread's paid calls (fix_outcomes uses it per a…_
- tally() @L166  _USD this thread has spent on paid calls since start_tally(); None when not star…_
- record(provider, model, usage, config, messages=None, result=None) @L171  _Add one successful call's estimated cost (USD) to today's spend and return it._
- reopen(usd=None) @L206  _A person's override: open the gate for ``usd`` (default step_usd) more, today o…_

### `feature_build` -- `feature_build.py`

_LOC~1068 · funcs 22 · classes 0 · methods 0 · lambdas 0 · calls 376 · fan-in 6 · fan-out 17_

- _build_prompt(issue_title, issue_body, skill_name, skill_text, boundaries_block) @L138  _Build the agent's user prompt: the issue title and body, the skill recipe, and …_
- _agents_block(issue_title, issue_body) @L153  _The checklists of the specialist agents matching this request, as a_
- _materialize_skill(skills_root, skill_name) @L163  _Writes the skill's SKILL.md/reference.md under skills_root/skill_name/_
- _changed_files(repo_git) @L183  _The REAL changed-file list — staged vs HEAD — after `git add -A`._
- _docs_touched(changed_files) @L192  _True if any changed file is a markdown page under docs/._
- _non_doc_files(changed_files) @L198  _Return the changed files that are not docs/*.md pages._
- _build_mode(config) @L204  _Which build agent this deployment can run:_
- _run_build_agent(prompt, config, checkout_path, extra_add_dirs, timeout_s, mode='mutating_agent', used_model_out=None, checkpoint=None, resume_state=None) @L229  _One call_llm invocation on the build profile._
- _syntax_errors(checkout_path, changed) @L272  _Syntax-check each changed file that still exists and return a list of error str…_
- _run_guardrails(checkout_path, repo_git, repo_name, issue, issue_id, config, builder_key) @L286  _The checks a normal fix passes before AppBuilder opens a PR, applied to_
- _identity(prior) -> dict @L344  _Carry a record's title/link across a status change._
- _mark_failed(issue_id, reason, extra=None) @L349  _Record failed completion while retaining any confirmed publication artifacts._
- _mark_built(issue_id, pr_url, extra=None) @L365  _Record the issue as a built feature with its PR URL (plus any extra fields) and_
- _flag_incomplete(gh_repo, issue, reason, flag_kind='build_incomplete', extra=None) @L380  _A build that ran but never produced a docs update after the one_
- _handoff_to_fix_pipeline(repo_obj, issue, classify_result, why) @L420  _Run a classified-buildable request through the SAME pipeline a normal_
- reconcile_published_feature(repo_obj, issue, config, processed=None) @L457  _Reconcile deterministic remote branch and PR identity before classifier/build d…_
- build_feature(gh, repo_obj, issue, classify_result, config) @L580  _Keep persistence failures on every build exit within the tuple-return contract._
- _build_feature(gh, repo_obj, issue, classify_result, config) @L593  _Run Phase 2; let the public wrapper translate typed storage failures._

### `tests/test_ai_fix_pr_standard_review` -- `tests/test_ai_fix_pr_standard_review.py`

_LOC~349 · funcs 21 · classes 2 · methods 7 · lambdas 21 · calls 132 · fan-in 0 · fan-out 7_

- **class FixPR** @L44 `(ReviewPR)`
    _An AppBuilder fix PR as fix_engine publishes it: "AI Fix #N" on bug/, targeting…_
- **class FixRepo** @L70
    _The repository fake both _review_one and merge_pr read._
- merge_env(store, journal, panel_review, monkeypatch) @L97  _Real review + real merge gate + real merge_pr; returns (run, approvals, hub, ca…_
- test_ai_fix_pr_gets_both_panels_and_a_record_for_its_head(harness) @L119  _The own fix PR is reviewed like any PR; the standard merge gate sees a fresh re…_
- test_new_head_is_reviewed_afresh_and_old_approval_is_not_carried(harness) @L131  _A pushed commit (e.g. remediation) is a new review; approval never transfers._
- test_clean_fix_pr_merges_through_the_real_gate_bound_to_its_head(merge_env) @L142  _Both panels Approve at the head, CI green, no boundary: merged with sha=head._
- test_boundary_fix_pr_is_held_even_with_both_panels_approving(merge_env) @L153  _fix_engine's "human-reviewed PR required" boundary stays an authorization hold._
- _real_review_fix(monkeypatch, ladder, local_vote, frontier_vote=None) @L163  _Use the real fix_engine.review_fix with the given seats; only the model calls a…_
- test_empty_review_pool_holds_a_green_ci_fix_pr(merge_env, monkeypatch) @L188  _SYNTHETIC empty-candidate case, NOT the live interim config: _select_review_pan…_
- _live_like_local_only(monkeypatch, vote_answer) @L202  _The interim live shape, through the REAL picker: Opus/GPT are not offered, the_
- test_live_local_only_panel_is_seated_by_the_real_picker(merge_env, monkeypatch, caplog) @L238  _With frontier reviewers off, the real ladder steps aside (no frontier candidate)_
- test_live_local_only_panel_below_the_merge_bar_is_held(merge_env, monkeypatch) @L253  _Same live shape, local seats Approve at 0.85: the panel's majority Approve is_
- test_live_local_only_panel_still_holds_a_boundary_fix_pr(merge_env, monkeypatch) @L264  _Live shape, strong local votes, boundary path: held for the owner's Approve._
- test_seated_frontier_without_a_verdict_lets_strong_local_seats_stand(merge_env, monkeypatch) @L274  _Ladder seated but the frontier gives no verdict: the existing logged local_fall…_
- test_local_seat_below_the_bar_is_not_enough(merge_env, monkeypatch) @L286  _A local Approve under 0.90 never carries the PR, frontier or not._
- test_failing_ci_holds_the_fix_pr(merge_env, monkeypatch) @L296  _CI failure on the reviewed head is a hold, never a merge (remediation stubbed o…_
- test_head_moved_after_review_is_not_merged(merge_env, monkeypatch) @L306  _If GitHub's head differs from the reviewed one at merge time, merge_pr refuses._
- test_failing_ci_without_evidence_dispatches_no_coder_and_holds(merge_env, monkeypatch) @L322  _Red build, both panels approve: the real remediation path (the real_

### `tests/test_oidc_directory_groups` -- `tests/test_oidc_directory_groups.py`

_LOC~194 · funcs 16 · classes 2 · methods 7 · lambdas 1 · calls 69 · fan-in 0 · fan-out 1_

- **class _Resp** @L19
- **class _StubClient** @L29
    _Minimal async httpx.AsyncClient stand-in that records calls._
- _run(coro) @L52  _Run a coroutine on a private loop._
- _tok(cfg, scope, http=None) @L65
- _cfg(**over) @L69
- test_app_token_uses_client_secret_when_set() @L82
- test_app_token_uses_cert_assertion_when_no_secret(monkeypatch) @L95
- test_app_token_raises_on_http_error() @L105
- test_app_token_raises_when_response_has_no_token() @L111
- _groups(responses, monkeypatch, **kw) @L119
- test_directory_groups_returns_id_and_name(monkeypatch) @L126
- test_directory_groups_follows_odata_next_link(monkeypatch) @L137
- test_directory_groups_falls_back_to_id_when_unnamed(monkeypatch) @L147
- test_directory_groups_skips_entries_without_id(monkeypatch) @L152
- test_directory_groups_honours_limit(monkeypatch) @L159
- test_directory_groups_raises_on_graph_error(monkeypatch) @L166
- test_picked_group_id_is_what_enforce_allowed_group_matches(monkeypatch) @L175  _The picker's value is pasted straight into allowed_group, so a group the_
- test_multiple_picked_groups_are_or_ed() @L189  _The UI joins picks with ', ' — membership in ANY must grant access._

### `tests/test_pr_fix_barren_retries` -- `tests/test_pr_fix_barren_retries.py`

_LOC~221 · funcs 15 · classes 3 · methods 6 · lambdas 0 · calls 60 · fan-in 0 · fan-out 0_

- **class BarrenHarness** @L29 `(Harness)`
    _Harness that can also set pr_fix_max_barren_retries._
- test_barren_attempt_does_not_consume_the_budget(barren_kind) @L53  _Two barren replies then a good fix must still succeed, even though the_
- test_barren_allowance_is_bounded() @L63  _An endlessly barren model must terminate, not loop forever._
- test_barren_allowance_can_be_disabled() @L73
- test_barren_allowance_is_clamped() @L80  _A silly config value must not grant unlimited retries._
- test_anchor_miss_still_charges_the_budget() @L91  _The model produced structured edits that simply did not apply. That is_
- test_no_edits_still_charges_the_budget() @L100
- test_panel_rejection_still_charges_the_budget() @L107
- test_barren_retry_still_gets_feedback() @L116
- test_barren_retry_is_logged_as_uncharged() @L124
- test_mixed_barren_and_real_attempts() @L131  _A barren reply between two real attempts must leave both real attempts_
- test_a_run_puts_the_real_modules_back() @L141  _BarrenHarness.run used to call _namespace() itself and skip the restore,_
- **class _FakeLedger** @L151
    _Stands in for the fix_outcomes module and keeps each record() call._
- ledger(monkeypatch) @L165  _Swap the fix_outcomes module for a fake that fix_one_pr's lazy import picks up._
- **class RaiseOnCallHarness** @L172 `(BarrenHarness)`
    _Harness whose apply_ai_fix raises on the given call numbers (1-based)._
- test_a_barren_retry_clears_the_feedback_flag(ledger, barren_kind) @L188  _After a panel reject, a barren retry replaces the critique with its own message,_
- test_a_panel_that_cannot_run_records_an_unscored_attempt(ledger) @L204  _A queue_for_retry review was charged to the budget, so it must leave a ledger r…_
- test_an_unverifiable_sandbox_records_an_unscored_attempt(ledger) @L214  _A verification-infrastructure failure was charged to the budget, so it must lea…_

### `tests/test_remediation_pending` -- `tests/test_remediation_pending.py`

_LOC~175 · funcs 18 · classes 0 · methods 0 · lambdas 0 · calls 86 · fan-in 0 · fan-out 1_

- _rec(**over) @L19
- test_pending_when_panel_denies() @L29
- test_pending_when_score_below_target() @L35
- test_pending_when_individual_reviewer_dissents() @L41
- test_not_pending_when_fully_approved() @L47
- test_not_pending_when_no_record() @L53
- test_not_pending_when_remediation_disabled() @L61
- test_not_pending_when_guardrail_blocked() @L69
- test_not_pending_when_status_exhausted() @L75
- test_not_pending_when_attempts_reached_max() @L81
- test_attempt_ceiling_bounds_the_delay() @L92
- test_premium_turn_extends_the_ceiling_exactly_once() @L107  _Premium runs inside the strict 3-turn cloud cap (turn 3/3); at 3+ cloud turns, …_
- test_premium_turn_can_be_switched_off() @L118
- test_garbage_attempt_values_do_not_raise() @L124
- test_two_heads_without_a_gain_stop_remediation() @L133  _Soft stop: once the consolidated rework is spent, fixes that stop_
- test_the_stall_limit_has_a_settings_control() @L142  _Fleet rule: UI for everything._
- test_the_thrash_knobs_have_settings_controls(knob, default) @L152  _Fleet rule: UI for everything, with a tooltip, and the same default._
- test_the_thrash_knobs_are_clamped_on_save(knob, raw, expected) @L169  _The form value is clamped by the same helper that reads it._

### `tests/test_undefined_name_evidence` -- `tests/test_undefined_name_evidence.py`

_LOC~174 · funcs 23 · classes 1 · methods 1 · lambdas 7 · calls 53 · fan-in 0 · fan-out 1_

- **class _F** @L27
- clean_ruff(monkeypatch) @L34  _ruff present, runs, finds nothing — stdout is '[]', never empty._
- test_clean_file_is_reported_verified(clean_ruff) @L42
- test_missing_ruff_binary_is_not_verified(monkeypatch) @L49
- test_timeout_is_not_verified(monkeypatch) @L61
- test_empty_stdout_is_not_verified(monkeypatch) @L69  _A clean ruff run prints '[]', so silence means something broke._
- test_abnormal_exit_code_is_not_verified(monkeypatch) @L82  _ruff exits 0 (clean) or 1 (violations). Anything else is ruff failing._
- test_unfetchable_file_is_not_verified(monkeypatch) @L91
- test_violation_still_reported_and_file_still_verified(monkeypatch) @L96
- test_legacy_wrapper_still_returns_only_findings(clean_ruff) @L110  _check_undefined_names keeps its old single-value contract._
- test_deleted_files_are_skipped(clean_ruff) @L115
- test_non_python_files_are_skipped(clean_ruff) @L120
- test_context_is_empty_when_nothing_verified() @L127  _No verified files means NO claim in the prompt at all._
- test_context_names_the_verified_files_and_forbids_the_doubt() @L133
- test_context_does_not_vouch_for_unverified_files() @L143
- _pr_review_src() @L156
- test_pr_review_collects_verified_paths() @L163
- test_pr_review_passes_evidence_to_the_panel() @L169

### `worker_activity` -- `worker_activity.py`

_LOC~303 · funcs 18 · classes 0 · methods 0 · lambdas 1 · calls 107 · fan-in 7 · fan-out 0_

- _label(value, *, node=False) @L30  _Keep only bounded display labels, never addresses, URLs or opaque identities._
- _new(owner, provider, model, state, category) @L44  _Start a provisional row keyed by its own token until a receipt binds it._
- begin(owner, provider, model='', *, state='requesting', category='unknown', unowned=False) @L58  _Allocate one observation per completion seat, not per model or physical host._
- _fresh(timestamp, now) @L67  _Return True inside the freshness window; a missing, non-finite or future-dated …_
- _reset(row, state, updated_at) @L73  _Move a row to a new phase: it cannot inherit a node, serving model or queue cou…_
- _accept(row, state, info, source, cached) @L80  _Apply one positive observation dated by its source time, unless a newer one is …_
- _bind(token, key) @L102  _Attach one observer to its receipt's canonical row, folding in any provisional …_
- _age(info, field) @L127  _Validate cached-observation ages without accepting bool, infinity or NaN._
- update(token, info) @L137  _Allowlist one request's progress; legacy dispatch and keepalives prove no execu…_
- finish(token, *, unknown=False) @L172  _End one observer. A definitive terminal clears its receipt and every alias._
- _clear(key) @L198  _Remove a canonical row and every observer alias of it, so late tokens match not…_
- _trim() @L206  _Bound detached rows of any state to _MAX_DETACHED; rows with a live observer ar…_
- _suppress(token) @L215  _Drop one observer outright after a telemetry fault, fabricating neither proof n…_
- observe_journal(bind=None, clear=()) @L225  _Apply one committed journal change to the observations; a fault only suppresses…_
- cached_status() @L246  _Mark callbacks that replay a hub status reply, so they need an explicit age and…_
- pool_scope(token) @L256  _Expose one pool call's observer to the journal writes made during that call._
- snapshot() @L265  _Return copies without internal tokens, endpoints, prompts or recovery receipts._
- summary(rows, owners, *, now=None, held=False) @L272  _Summarize exact owners; unknown or stale evidence is never a zero-worker claim._

### `pr_actions` -- `pr_actions.py`

_LOC~783 · funcs 18 · classes 1 · methods 0 · lambdas 0 · calls 209 · fan-in 6 · fan-out 9_

- _is_merge_conflict(exc) @L54  _True only for the GitHub 405 that specifically means *merge conflicts*_
- _merge_refusal(exc) @L67  _A GitHub *policy* refusal of a merge as ``(status_code, message)``, or_
- _github_message(exc) @L110  _GitHub's error message from a GithubException._
- _merge_is_transient(exc) @L123  _True when GitHub refused the merge only for now (see above)._
- _expects_missing_check(msg) @L137  _True when a merge refusal is "a required status check never reported",_
- _remember_ci(repo_name, head_sha, runs, failing) @L157  _Cache a commit's check-run counts: finished, passed and failed._
- head_ci_conclusion(repo_name, head_sha, token, *, timeout=10.0) @L181  _The CI verdict for *head_sha* as ``(state, details)``, where state is one_
- _release_parked_checks(repo_name, head_sha, token, *, timeout=60.0) @L275  _Approve every workflow run parked as ``action_required`` on *head_sha*,_
- _conflicted_paths(repo_git) @L387  _Return the paths that are currently in an unresolved merge-conflict state._
- _resolve_tree_conflicts(repo_git, base_ref) @L394  _On the currently-checked-out (head) branch, merge ``base_ref`` and_
- _wait_mergeable(pr, timeout=20.0) @L429  _GitHub recomputes a PR's mergeability asynchronously after a push;_
- _auto_resolve_pr_conflicts(repo, pr, token) @L449  _Update a stale PR branch by merging its base into it and resolving only_
- _github_token() @L490  _Return the configured GitHub token (config.json first, then the environment)._
- approve_pr(gh, repo_name, number, *, actor='human') @L499  _Applies the ab-approved label + posts an approval comment._
- _delete_pr_branch(repo, pr) @L532  _Delete the merged PR's head branch so AppBuilder doesn't leave stale_
- merge_pr(gh, repo_name, number, *, expected_head=None, fix_claimed=False) @L569  _Serialize merges with review and fix work._
- _merge_pr(gh, repo_name, number, *, expected_head=None, expected_override=None) @L592  _Returns (status_code, response_dict) — the exact shape routes.py's_

### `pr_panel_receipts` -- `pr_panel_receipts.py`

_LOC~333 · funcs 17 · classes 0 · methods 0 · lambdas 0 · calls 129 · fan-in 6 · fan-out 3_

- panel_scope(repo, number, panel) @L29  _Return the fixed owner scope of one ordinary panel of one PR._
- review_claim_id(repo, number) @L37  _Return the per-PR claim that serialises ordinary review operations._
- reconcile(repo, number) @L45  _Return the journal state of both ordinary panels, using status queries only._
- identity(pr, head_sha) @L61  _Hash the diff's head/base and the full title/body for staged result reuse._
- identity_line(pr, head_sha) @L73  _Return the prompt line that carries the exact identity, prepended to the panel …_
- review_claim(repo, number) @L81  _Serialise one PR's review operations under the shared review claim._
- _record_key(repo, number) @L97  _Return the pr_reviews key of a PR._
- _unresolved(scope) @L102  _Return the request IDs of this scope's rows that have no durable result yet._
- _persist_hold(repo, number, panel, head_sha) @L108  _Record an unknown ordinary-panel dispatch in pr_reviews.local_hold, so the UI c…_
- pending_rows(repo, number) @L139  _Return every journal row of both ordinary panels, or None when the journal is u…_
- _tracked_done(scope, hold_id) @L149  _Return True when the hold's exact request has a durable terminal result in the …_
- _clear_hold(repo, number, hold) @L158  _Durably remove exactly this ordinary hold; return False (hold kept) when it cha…_
- preflight(repo, number, head_sha) @L175  _Reconcile BOTH ordinary panel scopes by status and return True when this PR mus…_
- _checkpoint(repo, number, panel, ident) @L212  _Return this panel's durable checkpoint when it was saved for exactly this ident…_
- _save_checkpoint(repo, number, panel, ident, review, scope) @L222  _Durably save a terminal panel result, with its exact identity and delivered req…_
- run_panel(repo, number, panel, ident, runner, force=False) @L251  _Run one ordinary panel, reusing its durable checkpoint for the same exact ident…_
- acknowledge_panel_hold(repo, number, marker_id) @L278  _Acknowledge one unknown ordinary-panel hold by its exact request ID; return Fal…_

### `request_session` -- `request_session.py`

_LOC~683 · funcs 16 · classes 1 · methods 17 · lambdas 0 · calls 333 · fan-in 2 · fan-out 2_

- _s(v, n=4000) @L167  _Return v as a stripped string cut to n characters (None becomes "")._
- _list(v) @L172  _Return v as a list: lists as-is, empty values as [], anything else wrapped._
- _strs(v, n=1000, cap=30) @L177  _Return v as a list of non-empty strings, each cut to n chars, at most cap items._
- _level(v) @L182  _Return v as a valid severity level, or "" if it is not one._
- normalize_request_spec(obj) @L188  _Coerce an agent-produced request spec into the canonical shape. Unknown_
- extract_request_spec(text) @L236  _(display_text, spec_or_None, choices) — the LAST request-spec block wins;_
- missing_fields(spec) @L257  _Labels of the required fields the spec does not have yet._
- scope_problems(spec, repos=None) @L280  _Guardrail findings that are not just missing answers._
- request_problems(spec, repos=None) @L297  _Everything that blocks File report: scope findings + missing required fields._
- request_is_ready(spec, problems=None) @L305  _True when the spec says it is ready, has no open questions, and nothing is miss…_
- sanitize_context(context) @L313  _Keep only the known page-context keys (short strings) plus a capped_
- render_context_block(context) @L331  _Format the captured page context as indented lines for the prompt._
- _bullets(items, numbered=False) @L346  _Format items as a bulleted (or numbered) list, or "- (none)" if empty._
- render_explanation(sess) @L353  _The report text stored through /api/bug-report. The first line is the_
- **class RequestSessionManager** @L422 `(_sim.SimSessionManager)`
    _A SimSessionManager whose sessions capture bug/feature reports instead of_
- get_manager() @L640  _Return the shared manager, creating it on first use._
- handle_command(cmd_type, data, manager=None) @L653  _Dispatch one REQ_SESSION_* hub command → COMMAND_RESULT data dict._

### `tests/test_config_store_atomic_write` -- `tests/test_config_store_atomic_write.py`

_LOC~528 · funcs 26 · classes 1 · methods 4 · lambdas 0 · calls 260 · fan-in 0 · fan-out 0_

- _load_ns() @L38
- _check(label, cond) @L84
- main() @L89
- test_overlapping_atomic_writes(tmp_path, monkeypatch) @L262  _Interleaved saves must not consume another writer's temporary file._
- test_failed_atomic_write_preserves_target(tmp_path) @L284  _Serialization failure preserves old JSON and removes the unique temp._
- _ns_for(tmp_path, monkeypatch) @L299  _Extracted config_store functions pointed at a temp CONFIG_FILE, cwd isolated._
- test_unreadable_config_keeps_last_good_and_is_never_overwritten(tmp_path, monkeypatch) @L309  _EACCES on config.json (root-owned after a maintenance script) must not_
- test_unreadable_config_on_fresh_start_is_not_saved_over(tmp_path, monkeypatch) @L344  _With no last-good config (a restart) a corrupt file yields defaults to_
- test_save_refreshes_the_last_good_config(tmp_path, monkeypatch) @L361  _Load A, save B, then the file becomes unreadable before the next load: the conf…_
- test_unwritable_everywhere_raises_instead_of_a_false_success(tmp_path, monkeypatch) @L383  _Persistent write and local fallback both fail (full disk, read-only mount): not…_
- _fail_persistent_write_only(ns) @L402  _Make _atomic_write_json fail for CONFIG_FILE (e.g. its directory is not writabl…_
- test_unwritable_persistent_dir_raises_when_a_config_exists(tmp_path, monkeypatch) @L415  _A readable CONFIG_FILE that cannot be replaced: a ./config.json saved instead w…_
- test_unwritable_persistent_dir_still_falls_back_on_first_boot(tmp_path, monkeypatch) @L431  _With no CONFIG_FILE yet, the local fallback is the one load_config reads: keep …_
- test_unreadable_after_a_deleted_file_serves_the_config_actually_in_use(tmp_path, monkeypatch) @L439  _Readable A -> file deleted or emptied -> unreadable. If ./config.json B took ov…_
- test_save_to_the_local_fallback_refreshes_the_last_good_config(tmp_path, monkeypatch) @L469  _No CONFIG_FILE yet: local config A is loaded, B is saved to ./config.json, then_
- test_recovery_is_reported_only_for_a_parsed_config(tmp_path, monkeypatch) @L483  _An unreadable file that is later fixed is "readable again". One that was delete…_
- test_empty_or_missing_config_can_still_be_saved(tmp_path, monkeypatch) @L517  _First boot (no file) and the zero-byte leftover of a crash hold nothing to lose._

### `tests/test_direct_push_guard` -- `tests/test_direct_push_guard.py`

_LOC~170 · funcs 17 · classes 0 · methods 0 · lambdas 0 · calls 46 · fan-in 0 · fan-out 1_

- test_dev_is_allowed() @L40
- test_configured_dev_branch_is_allowed() @L46
- test_dev_is_refused_when_the_integration_branch_was_renamed() @L52  _If dev_branch is 'develop', plain 'dev' is just another protected_
- test_appbuilder_own_branches_are_allowed(ref) @L61
- test_protected_branches_are_refused(ref) @L70
- test_repo_default_branch_is_refused_even_when_unusually_named() @L77
- test_configured_default_branch_is_refused() @L83
- test_extra_configured_protected_branches_are_refused() @L89
- test_branch_name_matching_is_case_insensitive() @L95  _'MAIN' must not slip past a lowercase-only comparison._
- test_whitespace_is_stripped_before_matching() @L102
- test_empty_ref_is_refused() @L107
- test_returns_the_ok_reason_tuple_convention() @L113  _Same (ok, reason) shape as may_delete / may_force_push._
- test_guard_is_narrower_than_is_protected() @L121  _The whole point of a separate helper: dev is protected against_
- _fix_engine_src() @L131
- test_fix_engine_imports_and_calls_the_guard() @L135
- test_guard_runs_before_the_direct_push_and_disables_it() @L146  _A refusal must clear can_direct_push so control falls through to the_
- test_refusal_reason_is_logged_and_reaches_the_pr_decision() @L165

### `tests/test_fix_model_floor` -- `tests/test_fix_model_floor.py`

_LOC~225 · funcs 17 · classes 1 · methods 1 · lambdas 5 · calls 67 · fan-in 0 · fan-out 0_

- **class _NoLog** @L34
- _load(enumerate_fn=None) @L39  _fix_engine cannot be imported directly (circular main.py chain), so the_
- _cand(model, key=None) @L61
- test_writing_code_is_held_to_the_same_bar_as_judging_it() @L67  _The write bar is the panel bar, plus the premium escalation tier, plus the_
- test_the_write_only_additions_are_version_pinned() @L102  _DEFAULT_FIX_EXTRA_ALLOWLIST widens the bar DOWNWARD in family terms (Sonnet_
- test_sonnet_5_5_may_write_but_older_sonnets_may_not() @L116  _The point of the whole change: Sonnet 5.5 is admitted to write code, and_
- test_sonnet_5_5_is_not_admitted_to_the_review_panel() @L128  _Widening the write bar must not change who REVIEWS the fleet's PRs._
- test_the_default_bar_is_opus_class_or_better() @L135  _The rule is "Opus or better" -- pin it so a later edit cannot quietly_
- test_vendor_prefixes_do_not_smuggle_a_weak_model_through() @L149
- test_absent_config_uses_the_default() @L157
- test_config_can_override_with_a_list_or_a_string() @L162
- test_an_explicit_empty_list_disables_the_policy() @L179
- test_non_allowlisted_models_are_excluded() @L185
- test_existing_exclusions_are_preserved() @L195
- test_disabled_policy_excludes_nothing() @L202
- test_enumeration_failure_never_blocks_fixing() @L207  _Degrade to the old behaviour rather than excluding everything, which_
- test_apply_ai_fix_applies_the_floor() @L218  _Pin the call site: the floor is worthless if the generator never uses it._

### `tests/test_llm_proxy_api_key` -- `tests/test_llm_proxy_api_key.py`

_LOC~205 · funcs 16 · classes 3 · methods 3 · lambdas 2 · calls 88 · fan-in 0 · fan-out 0_

- _load_auth_ns(configured_key: str) @L40  _Exec llm_proxy's key-check helpers with a stubbed config + env._
- **class _Req** @L71
- test_no_configured_key_refuses_every_request() @L76  _THE regression this file exists for: keyless must mean CLOSED, not open._
- test_configured_key_accepts_only_the_exact_key() @L84
- test_partial_key_is_rejected() @L92  _Guards against a prefix/truncation comparison creeping in._
- test_env_var_overrides_stored_config() @L100
- _save_settings_ns() @L110
- _run_save(ns, pairs) @L120
- test_blank_key_field_keeps_the_stored_key() @L130  _Settings is one form: a Save from ANY tab submits llm_proxy_api_key blank._
- test_absent_key_field_keeps_the_stored_key() @L140
- test_new_value_replaces_the_key() @L147
- test_sentinel_clears_the_key_explicitly() @L154
- test_whitespace_is_stripped_not_stored() @L161
- _key_block() @L169
- test_stored_key_is_never_rendered_into_the_html(configured) @L178
- test_status_line_tells_the_operator_the_api_is_unprotected() @L188
- test_settings_page_redacts_the_key_into_a_presence_flag() @L199  _The whole config is merged into the template context via {**settings,_

### `tests/test_remediation_attempts_persist` -- `tests/test_remediation_attempts_persist.py`

_LOC~220 · funcs 16 · classes 1 · methods 4 · lambdas 1 · calls 55 · fan-in 0 · fan-out 1_

- _extract(path, funcs) @L27
- **class _DummyLogger** @L34
- pr_env() @L42
- test_attempts_survive_rescan_at_same_head(pr_env) @L62
- test_attempts_survive_head_change(pr_env) @L74  _The core of the livelock: our own fix commit moves the head._
- test_terminal_exhausted_state_survives_head_change(pr_env) @L86
- test_guardrail_block_survives_head_change(pr_env) @L94
- test_a_rework_deferral_survives_a_rescan_but_not_a_new_head(pr_env) @L102  _A deferred rework waits a bounded time from its first deferral at a_
- test_fresh_pr_starts_with_a_full_budget(pr_env) @L117
- test_ceiling_binds_once_attempts_persist(pr_env) @L126  _What the wiped counter prevented: the gate releasing the merge once attempts pe…_
- test_awaiting_local_kept_at_same_head(pr_env) @L144  _No capacity at this head: the status still holds on a rescan of the same head._
- test_awaiting_local_cleared_on_new_head_and_counts_kept(pr_env) @L153  _A newer head is a new review: the stale no-capacity status goes, the budget sta…_
- test_other_statuses_kept_on_new_head(pr_env, status) @L168  _Unknown dispatch, local_unavailable and exhausted are not cleared by a head cha…_
- test_awaiting_local_kept_when_a_head_is_missing(pr_env, old_head, new_head) @L178  _Fail safe: if either head is unknown, we cannot prove the status is stale, so k…_
- test_missing_origin_does_not_infer_it_from_rebuilt_record(pr_env) @L187  _A late wait can have an unknown origin even if the review has a head._
- test_stale_wait_written_after_head_b_reconstruction_clears_on_rescan(pr_env) @L196  _The in-flight race: the record was rebuilt at head B, then a remediation that_
- test_origin_head_is_carried_across_rescans(pr_env) @L213  _The origin must survive rebuilds, or the stale check falls back to the record h…_

### `tests/test_workflow_token_push` -- `tests/test_workflow_token_push.py`

_LOC~270 · funcs 18 · classes 0 · methods 0 · lambdas 0 · calls 107 · fan-in 0 · fan-out 0_

- _load(path) @L40
- _steps(path) @L45
- _push_step(path) @L51  _The step that actually pushes._
- test_checkout_prefers_a_workflow_scoped_token() @L64  _Without this the push is rejected the moment a unit touches a workflow._
- test_push_step_preflights_the_credential() @L78
- test_push_step_does_not_mask_a_failed_diff_as_no_workflow_files() @L88  _`git diff | grep` prints nothing when the DIFF failed, which would read_
- _run_preflight(run_body, tmpdir, env) @L98  _Execute the push step's shell with the GitHub expressions stubbed out._
- _repo_with_workflow_change(tmpdir) @L111  _A real git repo whose branch changes a file under .github/workflows/._
- test_preflight_blocks_and_explains_when_the_token_is_missing() @L134
- test_preflight_allows_the_push_when_the_token_is_present() @L147
- test_preflight_is_transparent_when_no_workflow_file_is_touched() @L157  _The common case: an ordinary code promotion must be unaffected._
- test_preflight_warns_rather_than_silently_skipping_on_a_bad_ref() @L174
- test_route_step_actually_emits_tgt() @L192  _The premise the preflight depends on, pinned in the file itself._
- test_push_step_refuses_an_empty_target() @L201  _An empty TGT must fail loudly, not degrade into warn-and-push._
- test_empty_target_is_rejected_even_for_a_code_only_push() @L219  _The guard is about a broken route, so it must not depend on the diff._
- test_credential_scope_and_trigger_behaviour_are_documented() @L235  _The reviewer's other two findings were 'not called out' -- call them out._
- test_push_targets_a_branch_that_triggers_nothing() @L256  _The claim above must hold: promote/* and backmerge/* start no run._

### `tools/codemap_scanner` -- `tools/codemap_scanner.py`

_LOC~694 · funcs 20 · classes 1 · methods 1 · lambdas 7 · calls 299 · fan-in 0 · fan-out 0_

- is_secret_path(rel: str) -> bool @L68  _True if the file's final path component looks like a secret store._
- collect_files(root: str, exclude_dirs) -> list @L74  _Return [(abs_path, rel_path), ...] for every scannable .py file._
- module_name(rel: str) -> str @L93  _Map a repo-relative .py path to a dotted module name._
- **class ModuleRecord** @L108
    _Everything gathered from one parsed file (the in-memory "page" of the map)._
- _ex(node) -> str @L129  _Unparse an expression node to a short string (3.9+ ast.unparse)._
- signature(node) -> str @L137  _Compact, single-line signature for a function/method (approximate)._
- class_sig(node) -> str | None @L185  _Compact signature for a class (bases + keyword args). None if plain._
- doc_head(node, limit=80) -> str @L196  _First non-empty line of a docstring, truncated._
- _flatten_attr(node) @L210  _For a Call whose callee is a (possibly nested) attribute, return_
- scan_module(tree, rec: ModuleRecord) -> None @L223  _Walk a parsed tree exactly once, filling `rec`._
- _resolve_from_module(rec, node) @L321  _Resolve a `from ... import` statement to a dotted local module root._
- parse_file(full: str) -> tuple @L339  _Parse one file, returning (ast.Module or None, error string or None)._
- resolve_local(dotted: str, local_modules: set) -> str | None @L359  _Longest dotted prefix of `dotted` that is a known local module._
- link(records, args) -> dict @L369  _Join per-module records into cross-module edges and call targets._
- _table(headers, rows) -> str @L462
- render(repo: str, records, linked: dict, args) -> str @L470
- main(argv=None) @L625

### `.claude/skills/model-ledger/localstat` -- `.claude/skills/model-ledger/localstat.py`

_LOC~390 · funcs 16 · classes 0 · methods 0 · lambdas 1 · calls 295 · fan-in 0 · fan-out 0_

- read_jsonl(paths, since) @L54  _Yield records from JSON Lines files whose ts is on or after `since` (ISO string…_
- agent_model(agent) @L67  _The model an agent file pins (``model:`` line): the repo's .github/agents first…_
- since_utc(text) @L81  _A local HH:MM (today) or ISO time as UTC in the usage log's format._
- subagent_usd(model, since) @L92  _USD the usage log shows for sub-agent calls on ``model`` since ``since``._
- outcome_cost(a, model) @L120  _The outcome's cost in USD from --usd, --usage-file or --since; None if unknown._
- cmd_outcome(a) @L134  _Append one reviewed outcome, with its model and cost._
- cmd_import_bench(a) @L153  _Append cloudbench.jsonl fix and review results as outcomes (source=benchmark)._
- pct(n, d) @L193  _Format n/d as a whole percentage, or '-' when d is 0._
- med(xs) @L198  _Median of the non-None values, or None._
- table(title, header, rows) @L204  _Print a simple aligned table._
- call_anomalies(c) @L215  _List the problems one proxy call shows (empty list means it looked healthy)._
- report_calls(calls) @L234  _Summarise proxy calls per agent/model, per prompt size, and per conversation._
- report_outcomes(outs) @L281  _Summarise reviewed outcomes and say which task classes are ready to offload mor…_
- report_matrix(outs) @L317  _Model x task: pass rate and cost per action, then the cheapest model that_
- cmd_report(a) @L347  _Print the call and outcome reports for the last N days._
- main() @L358  _Parse arguments and run the sub-command._

### `tests/test_chat_fix_routing` -- `tests/test_chat_fix_routing.py`

_LOC~191 · funcs 15 · classes 2 · methods 4 · lambdas 3 · calls 54 · fan-in 0 · fan-out 2_

- _load_functions(filename, names, **ns) @L16  _Extract real functions without importing the live application._
- test_generated_preference_is_not_a_proposal_field() @L28  _Generated preferences never enter stored proposals or confirmation markers._
- _propose(args) @L52  _Run the real propose_fix tool offline against the managed-repo config._
- test_propose_fix_refuses_a_repo_ab_does_not_manage(repo) @L59  _A model steered by injected text cannot get a Confirm button for an outside rep…_
- test_propose_fix_accepts_managed_repos_in_their_configured_spelling(repo, want) @L67  _Monitored, trusted and self-diagnosis repos are proposable, matched case-insens…_
- test_a_repo_in_two_spellings_keeps_its_trusted_spelling(config, want) @L76  _fix_engine checks trust by exact spelling, so a repo that is both monitored_
- test_propose_fix_refuses_a_bad_issue_number(number) @L86  _A number that is not a positive integer is an error, not an exception, and_
- test_propose_fix_accepts_a_positive_issue_number(number) @L93  _Whole numbers in any JSON form become the int issue number._
- **class _Request** @L98
- **class _InlineThread** @L108
- routes() @L119  _Load real dispatch routes with isolated state and a recording fix runner._
- test_confirm_preserves_auto_routing_and_escalation_for_stored_proposals(routes, stored_preference) @L139  _Generic confirmation ignores legacy routing metadata and consumes its token._
- test_manual_trigger_preserves_operator_local_routing(routes) @L153  _A separate manual request can still explicitly choose local inference._
- test_confirm_refuses_a_stored_proposal_for_an_unmanaged_repo(routes) @L162  _A proposal for a repo outside the managed list (an older proposal, or a repo_
- test_confirm_runs_under_the_configured_repo_spelling(routes) @L173  _A stored proposal in URL or case-variant form passes the scope check and_
- test_confirm_refuses_a_stored_proposal_with_a_bad_issue_number(routes, number) @L185  _The same positive-integer rule holds for a proposal already stored._

### `tests/test_panel_cross_vendor` -- `tests/test_panel_cross_vendor.py`

_LOC~159 · funcs 16 · classes 0 · methods 0 · lambdas 0 · calls 71 · fan-in 0 · fan-out 0_

- _pool() @L21  _Allowlisted (frontier-policy) candidates across three vendor families._
- _key(model, provider='copilot') @L30
- _panel(candidates, builder_model=None, max_reviewers=2, logger=None, config=None) @L34
- test_anthropic_builder_is_never_reviewed_by_anthropic() @L46
- test_openai_builder_is_never_reviewed_by_openai() @L52
- test_builder_itself_is_still_excluded() @L58
- test_cross_vendor_filter_relaxes_rather_than_leaving_no_reviewer() @L63  _Only same-vendor reviewers exist -- a same-vendor review beats none._
- test_no_builder_means_no_vendor_filtering() @L75
- test_unknown_vendor_builder_does_not_filter_anyone_out() @L81  _An unrecognised model id maps to the 'other' family; filtering on it_
- test_opus_authored_fix_seats_exactly_one_reviewer(builder) @L94
- test_opus_authored_single_reviewer_is_cross_vendor() @L103
- test_opus_single_reviewer_decision_is_logged() @L109
- test_non_opus_author_still_gets_the_full_panel() @L115  _gpt is allowed to write code too, but its work keeps the dual panel._
- test_max_reviewers_one_is_not_widened_by_the_rules() @L126
- test_vendor_family_classification(model, family) @L138  __vendor_family is nested inside _select_review_panel, so it is exercised_
- test_rules_are_present_in_source() @L154  _Guard against the rules being silently dropped in a refactor._

### `tests/test_rules_digest` -- `tests/test_rules_digest.py`

_LOC~234 · funcs 21 · classes 0 · methods 0 · lambdas 14 · calls 107 · fan-in 0 · fan-out 3_

- test_rules_digest_non_empty_and_shorter() @L15
- test_rules_digest_max_chars() @L28
- test_fix_body_for_coder_with_digest_true(monkeypatch) @L33
- test_fix_body_for_coder_with_digest_false(monkeypatch) @L43
- test_digest_keeps_wrapped_and_bullet_wording() @L51  _Rules whose substance sits on later lines still carry it, and no line is empty …_
- test_digest_includes_unbolded_rules() @L60  _The AB section's rules have no bold title; they still reach the coder._
- test_digest_keeps_bullets_after_a_colon() @L66  _The caching rule's requirements sit in bullets after a colon; they must reach t…_
- test_rules_quoted_in_the_issue_do_not_block_the_issue_cap(monkeypatch) @L73  _Rules pasted into the issue are left alone and the issue prefix is still capped._
- _stub_fix_env(monkeypatch, identify_result) @L89  _Stub the network and model-ladder edges of apply_ai_fix; record what localizati…_
- test_localization_text_locates_files_and_windows_but_coder_keeps_policy(monkeypatch, tmp_path, files_override) @L136  _Only the bug evidence locates files, windows and greps; the coder prompt keeps …_
- test_localization_none_falls_back_and_empty_stays_empty(monkeypatch, tmp_path, localization, expected) @L162  _None falls back to the issue body; an explicit empty string is not replaced._
- _process_single_issue_ast() @L173  _Parse the real fix_engine.py and return its source and the process_single_issue…_
- _is_fix_issue_assign(stmt) @L181  _True for the `fix_issue_text = ...` assignment._
- _compile_localization_slice() @L186  _Compile the real statements from `fix_issue_text =` up to the landed-fix preche…_
- test_process_single_issue_localization_keeps_bug_evidence_not_policy(monkeypatch, was_reopened) @L207  _The localization text carries title, bug logs and retry evidence, never skills …_
- test_process_single_issue_passes_localization_text_to_apply_ai_fix() @L229  _The real call to apply_ai_fix in process_single_issue passes localization_text …_

### `tests/test_selfupdate_dependency_sync` -- `tests/test_selfupdate_dependency_sync.py`

_LOC~203 · funcs 17 · classes 7 · methods 10 · lambdas 1 · calls 79 · fan-in 0 · fan-out 0_

- _extract(path, funcs) @L22
- **class _Logger** @L31
- _load(run_impl=None, cwd=None) @L42  _exec the extracted helpers against fake subprocess/sys/os/logger._
- **class _FakeRepo** @L82
- test_detects_requirements_change() @L96
- test_ignores_unrelated_changes() @L102
- test_empty_diff_is_no_change() @L108
- test_git_error_fails_safe_and_syncs_anyway() @L113  _A diff failure must not silently SKIP the dependency sync._
- **class _Proc** @L121
- test_sync_uses_the_running_interpreter_not_bare_pip() @L128  _Must be `sys.executable -m pip`, never a bare "pip" — the systemd unit's_
- test_sync_reports_failure_with_detail() @L146
- test_sync_reports_timeout_rather_than_raising() @L156
- test_sync_never_raises_on_unexpected_error() @L165
- test_selfupdate_calls_dependency_sync_before_restart() @L174  _Guard the wiring: the restart signal must come AFTER the sync, otherwise_
- test_ruff_is_declared_in_requirements() @L185  _lint_python's undefined-name pass depends on it._
- test_service_unit_puts_venv_bin_on_path() @L194  _The unit must export a PATH containing the venv bin dir so tools_

### `health_check` -- `health_check.py`

_LOC~534 · funcs 16 · classes 0 · methods 0 · lambdas 5 · calls 326 · fan-in 4 · fan-out 3_

- _module_for_command(command: str) -> str @L119
- _finding(kind: str, key: str, title: str, severity: str, module: str, evidence: List[str], detail: str) -> Dict[str, Any] @L123
- recent_lines(lines: List[str], window_s: float) -> List[str] @L130  _Lines no older than ``window_s`` before the newest timestamped line._
- counters(report: Dict[str, Any]) -> Dict[str, Any] @L151  _The hub's since-start counters from a report, saved between runs._
- since_last(report: Dict[str, Any], prev: Optional[Dict[str, Any]]) -> Dict[str, Any] @L162  _The report with its slow/timeout counters cut to what happened since the_
- _norm(line: str) -> str @L195  _A log line with its timestamp and numbers removed, for grouping repeats._
- evaluate(report: Optional[Dict[str, Any]], log_lines: List[str], cfg: Optional[Dict[str, Any]]=None) -> List[Dict[str, Any]] @L200  _Findings (most severe first) from a hub health report and recent log lines._
- render_issue(f: Dict[str, Any]) -> Dict[str, str] @L395  _analysis + log slice for ``file_escalated_issue``._
- _snapshot(report: Dict[str, Any]) -> Dict[str, Any] @L411  _The parts of a hub report the dashboard shows: host gauges and the worst offend…_
- status_of(result: Dict[str, Any]) -> str @L421  _unavailable (no report) | critical (any high finding) | degraded | healthy | pe…_
- last_result() -> Dict[str, Any] @L431
- dashboard(config: Optional[Dict[str, Any]]=None) -> Dict[str, Any] @L435  _Everything the Health page renders: last result, status, schedule, history, thr…_
- _load_baseline() -> Optional[Dict[str, Any]] @L454
- _save_baseline(data: Dict[str, Any]) -> None @L462
- scan_health(config: Dict[str, Any], force: bool=False) -> Dict[str, Any] @L472  _One health review: fetch, evaluate, file. Honours the enable flag and_

### `scripts/local_review` -- `scripts/local_review.py`

_LOC~412 · funcs 15 · classes 0 · methods 0 · lambdas 1 · calls 205 · fan-in 0 · fan-out 5_

- _git(repo, *args) @L67  _Run git in ``repo`` and return its stdout._
- _slug(repo) @L73  _owner/name of a checkout's origin remote (ssh or https form)._
- _changed_files(repo, base) @L79  _The change since ``base`` as PR-style files: [{filename, patch}]._
- _gh_json(*args) @L96  _Run `gh` and parse its JSON output; None on any failure._
- _reviewer_seats(repo_slug) @L105  _AB's seats for each panel on its latest review of that panel, e.g._
- _seats_in(text) @L150  _The distinct seats named in one panel's section; a seat label without_
- _fresh_votes(folder) @L163  _Start a round with an empty votes folder: a reply left from an earlier_
- vote_file(folder, panel, seat) @L176  _Where the reply of ``seat`` on ``panel`` is saved: one flat file per_
- _commits(repo, base) @L183  _The branch's commits since ``base`` with their parents, as AB reads them_
- _agents_context(text) @L196  _AB's specialist-agent checklists for this change (same loader, same source)._
- _read_json(path) @L215  _The JSON object in ``path``, or {} when the file is absent._
- _write_attestation(folder, panels) @L227  _Write the attestation for ``panels`` ({panel: (confidence, seats)} for_
- gate(folder) @L257  _AB's verdict for each panel from the saved replies; True when both Approve._
- attest(folder, model) @L304  _Attest a review run on the skill's ladder: True, with the attestation_
- main() @L326  _Write both panels' prompts and the reviewer models for a local change._

### `sim_session` -- `sim_session.py`

_LOC~1533 · funcs 16 · classes 1 · methods 38 · lambdas 3 · calls 723 · fan-in 4 · fan-out 4_

- extract_spec(text) @L277  _Split an assistant message into (display_text, spec_dict_or_None, choices)._
- normalize_spec(obj) @L302  _Coerce an agent-produced spec into the canonical shape._
- path_allowed(repo, path, allowed_paths) @L362  _True when repo-relative `path` is inside the simulation build surface._
- needs_client_ip(spec) @L371  _True when the spec must say whether clients keep an IP: a new sim, or any_
- spec_problems(spec, repos=None, allowed_paths=None, known_sims=None) @L378  _Guardrail findings that block Submit (empty list == within scope)._
- spec_is_ready(spec, problems=None) @L451  _Submit gate: the agent says ready, the spec is complete, it is a build_
- build_copilot_command(binary, prompt, session_id, resume, workspace, model='', reasoning_effort='') @L463  _argv for one non-interactive, read-only Copilot CLI turn._
- _relativize(path, workspace) @L481  _Show workspace paths repo-relative ("cs/clients/…"); handles symlinked_
- event_from_cli(obj, workspace='') @L501  _Map one Copilot CLI JSONL event to a UI event dict (or None to skip)._
- _client_ip_lines(client_ip) @L539  _Issue-body lines saying whether clients keep an IP, and what cs quarantine need…_
- render_issue_body(sess, repo_short, repo_full, sibling_links=None) @L557  _The feature-request issue body for one repo. Carries the marker_
- **class SimSessionManager** @L658
    _Owns session records, the shared read-only workspace, and turn threads._
- _default_gh(config) @L1472  _Return a GitHub client using the configured token._
- get_manager() @L1492  _Return the shared manager, creating it on first use._
- handle_command(cmd_type, data, manager=None) @L1504  _Dispatch one SIM_SESSION_* hub command. Always returns a COMMAND_RESULT_

### `tests/test_admin_ops` -- `tests/test_admin_ops.py`

_LOC~143 · funcs 15 · classes 0 · methods 0 · lambdas 4 · calls 63 · fan-in 0 · fan-out 5_

- loop(monkeypatch) @L19  _A loopback client, with the token set through the env override._
- test_non_loopback_peer_gets_404_even_with_token(monkeypatch) @L25
- test_loopback_without_or_with_wrong_token_gets_403(loop) @L33
- test_correct_token_pings_without_a_session(loop) @L38
- test_state_counts_and_needs_you(loop, monkeypatch) @L44
- _log_to(monkeypatch, tmp_path, text) @L59  _Point the log route at a temp file holding ``text``._
- test_log_grep_is_literal_and_lines_are_capped(loop, monkeypatch, tmp_path) @L66
- test_log_since_filters_by_timestamp(loop, monkeypatch, tmp_path) @L79
- test_log_output_masks_secrets(loop, monkeypatch, tmp_path) @L85
- test_llm_reports_health_state(loop, monkeypatch) @L92
- test_token_file_minted_0600_and_never_logged(monkeypatch, tmp_path, caplog) @L100
- test_underscored_secret_names_are_masked() @L114  _OPENAI_API_KEY=short style values are masked even though word boundaries miss t…_
- test_spaced_quoted_secret_is_fully_masked() @L122  _A secret with spaces after "is" is masked to the end of the line._
- test_cloud_access_key_is_masked() @L129  _AWS_ACCESS_KEY_ID=... style values are masked._
- test_retry_validates_and_calls_the_dashboard_retry(loop, monkeypatch) @L135  _POST /admin/ops/retry rejects a bad id and otherwise runs routes._retry_issue_w…_

### `tests/test_ai_spend` -- `tests/test_ai_spend.py`

_LOC~225 · funcs 17 · classes 1 · methods 2 · lambdas 11 · calls 102 · fan-in 0 · fan-out 6_

- **class _Log** @L28
    _Collects ai_spend's log lines by level._
- log(tmp_path, monkeypatch) @L41  _A $10 gate with a $5 step, its policy and ledger in tmp_path, on a fixed day._
- test_cost_prices_cached_input_at_the_cache_read_rate() @L54  _Cached input costs the cache-read price; the rest the input and output prices._
- test_unlisted_models_and_missing_token_counts_err_high() @L61  _An unlisted model costs the dearest listed row; a reply with no counts is sized…_
- test_free_and_self_hosted_models_cost_nothing() @L72  _Free-tier and self-hosted calls add nothing, so they never close the gate._
- test_gate_closes_once_and_a_person_reopens_it(log) @L80  _Paid calls stop at the gate with one WARNING (not ERROR, so no issue is_
- test_gate_turned_off_in_settings_never_closes(log) @L95  _AI_SPEND_GATE off: spend is still counted, but nothing waits and nothing is log…_
- test_spend_survives_a_restart_and_resets_the_next_day(monkeypatch) @L105  _Today's spend and a reopened gate are on disk; a new local day starts from noth…_
- test_a_broken_gate_fails_open(log, monkeypatch, tmp_path) @L117  _An unreadable policy uses the defaults; a gate check that raises lets calls run…_
- _fake_provider(sent) @L130  _A _call_provider stand-in that reports $6 of usage and records each call._
- test_call_path_counts_paid_calls_then_refuses_them_before_sending(monkeypatch) @L140  __call_provider_timed adds each paid call's cost; once the gate is closed it_
- test_continue_route_reopens_the_gate(monkeypatch) @L158  _POST /ai_spend/continue opens the gate for one more step, and GET /ai_spend sho…_
- footer(monkeypatch) @L171  _Render the dashboard's footer for a logged-in user and a given config._
- test_footer_shows_spend_and_offers_continue_only_once_the_gate_closes(footer) @L185  _The pill shows spend against the gate with Continue hidden; once the gate_
- test_footer_spend_refresh_tracks_open_closed_and_disabled_states() @L201  _A live gate change updates the pill and Continue without a reload._

### `tests/test_promotion_soft_score_no_remediate` -- `tests/test_promotion_soft_score_no_remediate.py`

_LOC~126 · funcs 15 · classes 0 · methods 0 · lambdas 0 · calls 36 · fan-in 0 · fan-out 1_

- _rec(**kw) @L28
- test_approve_with_no_findings_is_not_actionable() @L37  _The exact lm#1063 record: 0 findings, all Approve, low confidence._
- test_confidence_is_never_consulted() @L42  _Confidence describes the reviewers, not the diff, at any value._
- test_empty_and_missing_records_are_not_actionable() @L48
- test_external_only_findings_are_not_actionable() @L53  _Cross-repo twin findings cannot be cleared by editing this checkout._
- test_unparseable_counts_are_not_actionable() @L62  _Garbage in the counters must not be read as 'there is a defect'._
- test_denial_is_actionable() @L69
- test_denial_is_actionable_despite_high_confidence() @L74  _A reviewer 95% sure the PR is wrong is a 0% approval, not a 95% one._
- test_verdict_match_is_case_and_space_insensitive() @L79
- test_in_repo_tier1_findings_are_actionable() @L84
- test_mixed_internal_and_external_findings_are_actionable() @L89  _Only an ALL-external record is inert; one in-repo finding is repairable._
- _src(path) @L96
- test_auto_remediate_guard_consults_the_helper() @L101  _The flag alone must no longer be the whole condition in pr_remediate._
- test_fix_one_pr_guard_consults_the_helper() @L114  _pr_review carries a twin guard; both read the same flag, so both narrow._
- test_promotion_head_match_still_gates_both_guards() @L122  _Narrowing must not let the guard fire on ordinary feature branches._

### `tests/test_submission_publish` -- `tests/test_submission_publish.py`

_LOC~359 · funcs 19 · classes 3 · methods 10 · lambdas 15 · calls 178 · fan-in 0 · fan-out 2_

- _git(directory, *args, input=None) @L16  _Run Git against a test repository._
- submission(tmp_path) @L23  _Create a key and one quarantined submission._
- test_publication_switch_and_claim_are_scoped_and_atomic(submission) @L33  _Only one worker can claim enabled, authorized work._
- test_publication_waits_for_enabled_review_and_never_uses_reject(submission) @L55  _An enabled preliminary review must finish with two approvals._
- test_enabling_review_fences_an_existing_publication_claim(submission) @L70  _A settings change prevents an unreviewed patch from being published._
- test_publication_requires_enabled_pr_review(submission, monkeypatch) @L80  _Missing PR review configuration defers instead of silently publishing._
- test_review_disabled_during_preparation_prevents_push(submission, monkeypatch) @L99  _A review configuration change fences a claim before its first remote write._
- test_interrupted_publication_never_replays_and_keeps_quota(submission, monkeypatch) @L149  _Unknown writes remain held and continue consuming pending capacity._
- test_failed_publication_can_be_discarded(submission) @L166  _A failed patch does not permanently consume the per-key quota._
- test_build_commit_applies_patch_without_running_code(tmp_path) @L176  _A real Git index applies the exact patch without checking out or executing it._
- test_clone_url_rejects_non_github_or_mismatched_paths() @L204  _The service credential is never sent to an arbitrary host._
- test_fetch_failure_is_retryable_but_patch_failure_is_not(tmp_path, monkeypatch) @L215  _Transient Git fetch errors retry without treating invalid patches as transient._
- test_publisher_reports_confirmed_pr(submission, monkeypatch) @L231  _The submitter can see a confirmed PR after publication._
- test_end_to_end_opens_dev_pr_from_git_format_patch(tmp_path, monkeypatch) @L244  _A commit patch is published to dev without executing submitted code._
- test_uncertain_push_is_not_replayed(submission, monkeypatch) @L347  _A remote write whose outcome is unknown remains held._

### `tests/test_triage_sentinel` -- `tests/test_triage_sentinel.py`

_LOC~161 · funcs 19 · classes 1 · methods 2 · lambdas 25 · calls 105 · fan-in 0 · fan-out 0_

- _analyze_issue(call_llm) @L8
- **class _Issue** @L26
- test_sentinel_with_code_cause_stays_actionable() @L39
- test_sentinel_operational_analysis_is_not_actionable() @L43
- test_sentinel_empty_verdict_fails_safe_to_the_fixer() @L50
- test_no_change_hands_the_issue_to_ops_and_redacts_the_reason(monkeypatch) @L55
- test_sentinel_prompt_ignores_the_strict_evidence_rule() @L92
- test_sentinel_prompt_does_not_ask_for_more_information() @L102
- test_public_reason_redacts_credentials_and_identities() @L112
- test_null_request_becomes_text() @L127
- test_sentinel_false_that_is_not_operational_stays_with_the_fixer() @L132
- test_sentinel_operational_verdict_needs_a_request() @L137
- test_non_sentinel_reply_without_actionable_is_not_actionable() @L142
- test_sentinel_triage_fails_safe_to_the_fixer() @L146
- test_triage_prompt_says_the_fixer_has_the_code() @L154

### `agent_orchestrator` -- `agent_orchestrator.py`

_LOC~577 · funcs 14 · classes 3 · methods 0 · lambdas 0 · calls 121 · fan-in 2 · fan-out 2_

- **class AgentTask** @L96
    _One node in the plan: a job for a single best-suited LLM._
- **class AgentResult** @L111
    _The outcome of running one AgentTask._
- **class OrchestrationResult** @L128
    _The whole run: the final synthesised answer plus per-agent detail._
- _coerce_task(raw, seen_ids) @L143  _Best-effort turn one planner dict into an AgentTask; None if unusable._
- _sanitize_dag(tasks, max_tasks) @L165  _Drop dangling deps, break cycles, and cap the task count so a bad plan_
- plan_tasks(request, config, call_llm_fn, max_tasks=DEFAULT_MAX_TASKS) @L182  _Ask the planner LLM to decompose *request* into an AgentTask DAG._
- _extract_json_obj(text) @L248  _Parse a JSON object from an LLM response, tolerating prose/code fences._
- _topological_waves(tasks) @L275  _Kahn layering: return a list of waves (each a list of AgentTask whose_
- _lease_models(ready_tasks, config, select_model_fn, candidates, perf) @L300  _Assign each ready task a DISTINCT available endpoint when possible._
- _build_agent_prompt(task, dep_results) @L336  _Compose one agent's prompt: its goal plus any dependency outputs._
- _run_agent(task, dep_results, leased_key, config, call_llm_fn, task_id=None) @L354  _Run one agent end-to-end on its best-suited model. A pinned agent whose_
- _key_label(key) @L411  _Human label for a ModelKey tuple (provider, base_url, model)._
- _evaluate_and_merge(request, tasks, results, config, call_llm_fn) @L424  _Synthesise the per-agent outputs into one final answer and lightly_
- orchestrate(request, config=None, *, call_llm_fn=None, select_model_fn=None, enumerate_fn=None, perf_fn=None, max_parallel=None, max_tasks=None, progress_cb=None, task_id=None) @L468  _Run *request* as a multi-agent DAG and return an OrchestrationResult._

### `auto_scale` -- `auto_scale.py`

_LOC~287 · funcs 14 · classes 0 · methods 0 · lambdas 1 · calls 134 · fan-in 3 · fan-out 1_

- _cfg(config: Optional[Dict[str, Any]]) -> Dict[str, Any] @L58
- _capacity(spec: Dict[str, Any]) -> float @L64  _CPU the size can use all day without running out of credits, in vCPUs._
- _cheapest(sizes: List[Dict[str, Any]]) -> Optional[Dict[str, Any]] @L69
- decide(vm: Dict[str, Any], allowed: List[str], cfg: Dict[str, Any], last_resize_ts: float=0.0, now: Optional[float]=None) -> Dict[str, Any] @L73  _What to do with one VM row from ``collect``. Pure._
- _json(res: Dict[str, Any]) -> Any @L129
- _series(rows: Any, name: str, field: str) -> List[float] @L138
- collect(config: Dict[str, Any]) -> Optional[List[Dict[str, Any]]] @L145  _One row per VM: name, size, 2h free memory/CPU series, credits, 7-day_
- load_state() -> Dict[str, Any] @L182
- _save_state(data: Dict[str, Any]) -> None @L191
- known_vms(config: Optional[Dict[str, Any]]=None) -> List[Dict[str, str]] @L201  _VMs for the settings picker: the last run's VMs plus any with saved choices._
- _top_processes(vm: str, config: Dict[str, Any]) -> str @L209
- _finding(vm: Dict[str, Any], d: Dict[str, Any], title: str, detail: str, severity: str, extra: Optional[List[str]]=None) -> Dict[str, Any] @L214
- run(config: Dict[str, Any], now: Optional[float]=None) -> List[Dict[str, Any]] @L226  _Collect, decide, resize at most one VM, save the state for the Health_
- dashboard(config: Optional[Dict[str, Any]]=None) -> Dict[str, Any] @L282  _The Health page's Platform Auto Scale panel: last decisions and resize history._

### `batch` -- `batch.py`

_LOC~418 · funcs 14 · classes 0 · methods 0 · lambdas 0 · calls 147 · fan-in 4 · fan-out 1_

- load_config() @L45  _Stand-in config loader used when main cannot be imported; returns no settings._
- register_handler(kind, fn) @L64  _Register a result handler for a task kind. fn(context, text)._
- _load_state() @L71  _Load the persisted queue/batch state, or an empty state if the file is missing/…_
- _save_state(st) @L82  _Save the queue/batch state atomically; failures are logged, not raised._
- enqueue(kind, context, provider, model, system, prompt) @L96  _Park a cloud LLM request for batch processing. Returns the custom_id._
- _submit_anthropic(items, key) @L120  _Submit items as one Anthropic Message Batch; returns the batch id._
- _poll_anthropic(batch_id, key) @L143  _Return {custom_id: text} if the batch has ended, else None._
- _submit_gemini(items, key, model) @L185  _Submit items as one inline Gemini batch for model; returns the operation name._
- _poll_gemini(op_name, key) @L206  _Return {custom_id: text} once the Gemini batch operation is done, else None._
- _provider_key(provider, config) @L233  _Return the API key configured for provider in any of the four provider slots, o…_
- flush(config) @L244  _Form + submit a batch per provider when the queue is big enough or old enough._
- poll_and_dispatch(config) @L301  _Poll every submitted batch and hand finished results to their registered handle…_
- run_batched(provider, model, system, prompt, config, max_wait=None) @L348  _Submit a single-request batch and BLOCK-poll until it returns (or times out)._
- batch_worker() @L400  _Periodic flush + poll. Off unless batch_enabled. Best-effort; never dies._

### `model_selection` -- `model_selection.py`

_LOC~525 · funcs 13 · classes 2 · methods 0 · lambdas 7 · calls 148 · fan-in 33 · fan-out 1_

- **class LlmRequirements** @L40
    _What one LLM call needs: hard filters (must match) plus soft ranking preference…_
- **class Selection** @L77
    _The model chosen for one call, plus why it was chosen and fallback alternatives._
- _canon_key(k) @L90  _Canonicalise a ModelKey for comparison. Candidate keys are tuples_
- is_excluded(c, exclude_models) @L108  _Is candidate ``c`` in ``exclude_models``? An entry is either a ModelKey,_
- _passes_restriction(candidate, restrict) @L119  _Return True if the candidate is allowed under the caller's local/cloud/claude r…_
- _routing_exclusion(c, reqs) @L137  _First failed routing gate, shared by ranking, the safety floor and diagnostics._
- _passes_capability(caps, reqs) @L157  _Return True if the model's capabilities meet every hard requirement of the call._
- _rank_tier(tier_candidates, perf, reqs, min_samples) @L181  _Returns tier_candidates' stats, best-first. Each stat dict:_
- _apply_exhaustion(ranked_stats, slow_factor, min_samples) @L290  _Drops a candidate that is reachable but measurably too slow RELATIVE_
- _select_pass(reqs, candidates, perf, slow_factor, min_samples, allow_unknown) @L320  _Run one selection pass; allow_unknown admits models with an unclassified cost t…_
- select_model(reqs, candidates, perf=None, tuning=None) @L394  _The public entry point. `candidates` — each a dict with at least_
- safety_floor(candidates, reqs=None) @L415  _Return the first configured candidate that passes the routing gates._
- _exclusion_reason(c, reqs, allow_unknown) @L424  _The FIRST gate a candidate fails, in the same order _select_pass_
- explain_selection(reqs, candidates, perf=None, tuning=None) @L453  _Dry-run picker: run select_model over `candidates`, then classify EVERY_

### `tests/test_failed_retry` -- `tests/test_failed_retry.py`

_LOC~147 · funcs 14 · classes 1 · methods 3 · lambdas 2 · calls 88 · fan-in 0 · fan-out 2_

- _rec(**kw) @L16
- test_recurring_failure_is_retried_after_the_wait() @L23
- test_no_retry_without_a_new_recurrence_or_before_the_wait() @L27
- test_after_the_cap_it_goes_to_a_human_once() @L34
- test_known_fix_failures_retry_without_recurrence_but_handoffs_do_not() @L43
- test_local_issue_routing_is_not_blocked_by_cloud_cooldowns() @L54
- **class _Issue** @L61
- _store(monkeypatch, rec) @L73
- test_a_retry_is_charged_only_when_dispatched(monkeypatch) @L79
- test_cap_labels_and_comments_once(monkeypatch) @L88
- test_a_comment_failure_leaves_the_label_off_so_the_next_scan_retries(monkeypatch) @L100  _The label makes the scan skip an issue, so it is only added after the comment p…_
- test_handoff_comment_says_to_remove_the_label_before_retry(monkeypatch) @L113
- test_a_failed_hand_off_is_tried_again(monkeypatch) @L123
- test_every_unfinished_record_write_keeps_the_retry_budget() @L130  _A record rewritten without auto_retries reset the budget, so a failed_

### `tests/test_merge_only_pr_context` -- `tests/test_merge_only_pr_context.py`

_LOC~127 · funcs 10 · classes 4 · methods 6 · lambdas 1 · calls 45 · fan-in 0 · fan-out 0_

- _extract(name, src=SRC) @L33
- **class _NoLog** @L41
- _ctx() @L46
- **class _Commit** @L52
- **class _Commits** @L57
    _Stands in for PyGithub's PaginatedList, which supports slicing._
- **class _PR** @L67
- test_all_merge_commits_gets_the_context_block() @L78
- test_the_block_names_the_exact_unsatisfiable_critique() @L84  _The reviewers' rejection wording is the thing being pre-empted, so the_
- test_a_single_ordinary_commit_gets_no_block() @L94
- test_one_authored_commit_among_merges_disqualifies_the_pr() @L98  _A promotion PR (promote/dev-to-qa) carries the feature commits_
- test_no_commits_gets_no_block() @L105  _An empty list must not vacuously satisfy 'every commit is a merge'._
- test_an_api_failure_degrades_to_no_block() @L110  _This only ever ADDS context; it must never be able to fail a review._
- test_the_block_is_actually_fed_to_the_broad_panel() @L117  _Extracted-and-tested but never called is the failure mode this pins._
- test_the_state_logic_panel_is_left_alone() @L123  _Panel 2 judges state coverage and reachability only -- it makes no_

### `tests/test_oidc` -- `tests/test_oidc.py`

_LOC~199 · funcs 16 · classes 0 · methods 0 · lambdas 2 · calls 108 · fan-in 0 · fan-out 2_

- ab_env(tmp_path, monkeypatch) @L18  _Point auth at a temp dir and inject an in-memory config store._
- test_config_from_store_and_env(ab_env, monkeypatch) @L48
- test_not_ready_without_credential(ab_env) @L60
- test_state_cookie_roundtrip_and_tamper(ab_env) @L69
- test_state_cookie_expiry(ab_env, monkeypatch) @L77
- test_pkce_challenge_matches_verifier(ab_env) @L85
- test_authorize_url_has_pkce_params(ab_env) @L93
- _make_cert_and_key(tmp_path) @L102
- test_client_assertion_is_valid_rs256(ab_env, tmp_path) @L119
- test_verify_id_token_end_to_end(ab_env, tmp_path) @L134
- test_group_gate(ab_env) @L151
- test_provision_entra_user_creates_passwordless_account(ab_env) @L161
- test_local_account_not_converted_to_sso(ab_env) @L179
- test_save_config_redacts_and_preserves_secret(ab_env) @L187

### `tests/test_syntax_regression_guard` -- `tests/test_syntax_regression_guard.py`

_LOC~144 · funcs 14 · classes 0 · methods 0 · lambdas 0 · calls 48 · fan-in 0 · fan-out 0_

- _load(fname, func) @L32  _Extract one top-level function without importing the module._
- test_truncated_replacement_is_a_regression() @L56
- test_clean_edit_is_not_a_regression() @L60
- test_identical_content_is_not_a_regression() @L65
- test_non_python_files_are_never_blocked() @L69  _A guard that fired on Markdown or YAML would block legitimate fixes._
- test_python_suffix_match_is_case_insensitive() @L75
- test_already_broken_file_is_not_a_regression() @L79  _We only own files we broke. Repairing toward a still-broken state is_
- test_repairing_a_broken_file_is_allowed() @L86
- test_brand_new_file_is_not_a_regression() @L90  _ast.parse("") SUCCEEDS, so an empty `old` would otherwise look like a_
- test_new_file_with_valid_content_is_not_a_regression() @L97
- test_guard_never_raises() @L101  _This runs inside the fix-apply path; an exception here would abort a_
- test_deletion_to_empty_is_a_regression() @L110  _Emptying a real module is not a legitimate targeted edit._
- test_size_is_irrelevant_only_parseability_matters() @L117  _The existing shrink guard keys on SIZE; this one must not. The lm#1047_
- test_guard_is_wired_into_both_write_paths() @L126  _A helper nothing calls fixes nothing. Both the targeted-edit write and_

### `admin_ops` -- `admin_ops.py`

_LOC~271 · funcs 13 · classes 0 · methods 0 · lambdas 0 · calls 119 · fan-in 2 · fan-out 6_

- _token_dirs() @L53  _Directories to try for the token file, persistent location first._
- _write_token(path, token) @L59  _Write the token to ``path`` created 0600 (never wider, even under a lax umask)._
- load_or_mint_token() @L70  _Return the admin-ops token: env override, else the token file, else mint one._
- _guard(request: Request) @L114  _Both gates: loopback peer (else 404) AND a matching token (else 403)._
- _redact(value) @L133  _Redact identities and secret-looking text in a string (non-strings pass through…_
- _read_log_tail(path, grep, since) @L145  _Return the lines of the last _LOG_CHUNK bytes of ``path`` matching the filters._
- ops_ping(request: Request) @L173  _Liveness and auth check: both gates passed._
- ops_state(request: Request) @L180  _Processed-issue counts by status plus the records that need a person._
- ops_mission_control(request: Request) @L201  _The same data as GET /api/mission-control, without a session._
- _redact_tree(value) @L210  _Redact every string inside nested dicts/lists._
- ops_log(request: Request, lines: int=_LOG_LINES_DEFAULT, grep: str='', since: str='') @L220  _Tail of the AB log: ``lines`` (max 2000), literal ``grep``, optional ``since`` …_
- ops_llm(request: Request) @L241  _LLM health: per-endpoint reachability, the any-online rollup and the legacy slo…_
- ops_retry(request: Request) @L253  _Start the manual retry of one issue (``{"issue_id": "owner/repo:123"}``), like …_

### `branch_policy` -- `branch_policy.py`

_LOC~326 · funcs 13 · classes 0 · methods 0 · lambdas 0 · calls 74 · fan-in 18 · fan-out 0_

- slugify_branch_desc(text, max_len=50) @L61  _Lowercase, hyphen-separated, git-ref-safe rendering of free text for_
- auto_branch_name(kind, issue=None, description=None) @L81  _The branch name AppBuilder gives its own automated work._
- parse_names(value) @L110  _Accept a list, or a comma/space/newline-separated string, from config._
- protected_branches(config=None, repo_default_branch=None) @L122  _Every branch name AppBuilder must never force-push or delete._
- auto_branch_prefixes(config=None) @L142  _Prefixes that mark a branch as AppBuilder-created, hence disposable._
- release_locked_branches(config=None) @L150  _Branches under a manual release lock._
- is_release_locked(ref, config=None) @L167  _True if ``ref`` is under a manual release lock (see release_locked_branches)._
- is_protected(ref, config=None, repo_default_branch=None) @L173  _True if ref is a branch AppBuilder must never force-push or delete._
- is_auto_created(ref, config=None) @L179  _True if ref starts with one of the prefixes AppBuilder uses for its own branche…_
- may_delete(ref, config=None, repo_default_branch=None) @L186  _(ok, reason) -- may AppBuilder delete this merged head branch?_
- may_force_push(ref, config=None, repo_default_branch=None) @L211  _(ok, reason) -- may AppBuilder force-push this branch?_
- integration_branch(config=None, repo_obj=None) @L229  _The branch AppBuilder integrates its work into -- always ``dev``._
- may_direct_push(ref, config=None, repo_default_branch=None) @L271  _(ok, reason) -- may AppBuilder push commits straight at this branch,_

### `codebase_audit/boundary_tests/test_attack_vector_boundary` -- `codebase_audit/boundary_tests/test_attack_vector_boundary.py`

_LOC~184 · funcs 11 · classes 2 · methods 3 · lambdas 0 · calls 48 · fan-in 0 · fan-out 0_

- _check_allowlisted(command: str) @L30
- **class DummySigner** @L46
- **class DummyControlPlane** @L51
- test_decode_frame_truncated_or_empty() @L79
- test_decode_frame_unsigned_injection_blocked() @L88
- test_json_recursion_bomb_handling() @L101
- test_command_runner_blocks_all_shell_metacharacters() @L114
- test_command_runner_blocks_disallowed_binaries() @L123
- test_command_runner_allows_safe_allowlisted_binaries() @L131
- test_git_config_option_injection_gap() @L138
- test_null_byte_smuggling() @L147
- test_os_update_pkg_regex_rejects_injection() @L160
- test_os_update_username_regex_rejects_injection() @L178

### `ollama_setup` -- `ollama_setup.py`

_LOC~611 · funcs 15 · classes 0 · methods 0 · lambdas 1 · calls 191 · fan-in 2 · fan-out 1_

- _llm_setup_log(line, replace_last=False) @L42  _Append a line to the LocalLLMSetup task stream._
- _ollama_reachable(base_url=OLLAMA_BASE_URL, timeout=5) @L66  _True if the Ollama HTTP API answers at {base_url}/api/tags._
- _watchdog_active() @L76  _True/False if we could determine ab-watchdog.service's active state,_
- _wait_for_ollama(base_url, timeout=60) @L92  _Poll {base_url}/api/tags until it answers 200 (or timeout). Returns True if rea…_
- _ollama_tags(base_url=OLLAMA_BASE_URL) @L103  _Return the set of model names via GET /api/tags (empty on failure)._
- _ollama_models_detailed(base_url=OLLAMA_BASE_URL) @L121  _Return [{name, size, size_gb, modified}] for the models on an ollama_
- _ollama_delete(name, base_url=OLLAMA_BASE_URL) @L150  _Delete a model via DELETE /api/delete. Returns (ok, message)._
- _ollama_bin_path() @L165  _Locate the ollama binary, checking common install paths (not just PATH)._
- _ollama_http_pull(model, log_fn, base_url=OLLAMA_BASE_URL) @L184  _Pull a model via POST /api/pull, streaming JSON progress into the log._
- _ollama_http_create(name, modelfile, log_fn, base_url=OLLAMA_BASE_URL) @L235  _Create a derived model via POST /api/create, streaming status._
- _gb(b) @L317  _Format a byte count as gigabytes with one decimal._
- run_local_llm_setup(model, num_ctx, cores) @L322  _Background pipeline for the one-click local (CPU-only) LLM setup._
- run_local_llm_pull(model, base_url=OLLAMA_BASE_URL) @L566  _Background: pull a single model onto an ollama endpoint, streaming progress_

### `tests/test_dashboard_activity` -- `tests/test_dashboard_activity.py`

_LOC~218 · funcs 16 · classes 1 · methods 3 · lambdas 3 · calls 102 · fan-in 0 · fan-out 5_

- page(monkeypatch) @L23  _The dashboard rendered with Mission Control OFF, so everything asserted_
- _rows(html) @L50  _Each All activity row's markup, up to the next row._
- test_sidebar_counters_moved_onto_the_filter_chips(page) @L55
- test_an_issue_row_is_one_line_with_one_chip_a_primary_and_a_menu(page) @L67
- test_pr_row_shows_one_status_chip_panel_chips_and_the_hold_reason(page) @L79
- test_bulk_actions_menu_and_no_inline_handlers(page) @L88
- test_working_on_now_start_time_carries_its_utc_offset(page) @L103  _A naive start_time read by a browser in another timezone than the server_
- test_active_count_is_the_rows_the_active_filter_shows(page) @L116  _The Active chip counts the rendered rows that are not closed/resolved;_
- test_why_line_only_on_open_prs(page) @L127
- test_pr_chip_follows_mission_control_state() @L133  _The row's filter key, chip and Why come from _pr_state, so an approved_
- test_approved_prs_that_need_a_person_are_pending_rows_and_counts(page, monkeypatch) @L158
- **class _Ancestors** @L184 `(HTMLParser)`
    _Records, for each ⋯ menu inside #activity, the classes of its ancestors_
- test_no_ancestor_clips_the_activity_menus(page) @L210  _overflow-hidden on the card clipped the ⋯ menu of the last row, often_

### `tests/test_integration_branch` -- `tests/test_integration_branch.py`

_LOC~131 · funcs 9 · classes 4 · methods 5 · lambdas 0 · calls 39 · fan-in 0 · fan-out 1_

- **class _Repo** @L26
    _A repo where every branch asked for exists._
- **class _GithubError** @L35 `(Exception)`
    _Stands in for PyGithub's GithubException, which carries ``.status``._
- **class _RepoWithoutDev** @L43 `(_Repo)`
- **class _RepoFlaky** @L48 `(_Repo)`
    _GitHub could not answer: the error says nothing about the branch._
- test_defaults_to_dev() @L58
- test_honours_a_renamed_dev_branch() @L64
- test_default_branch_is_ignored_as_a_base() @L68  _The whole bug: default_branch is main, and main is not a base._
- test_never_returns_main_while_dev_exists() @L74
- test_blank_dev_branch_config_still_yields_dev() @L80  _An empty string in config must not collapse the branch name to ''._
- test_missing_dev_branch_falls_back_and_says_so() @L86
- test_transient_github_errors_keep_dev() @L93  _A rate limit, a 5xx or a network error must never aim work at main._
- _assignments_to(path, target) @L105  _Every source line assigning to `target` in the file._
- test_call_sites_derive_their_base_from_the_policy() @L122  _base_branch must come from integration_branch, never from default_branch._

### `tests/test_llm_client_requirements_path` -- `tests/test_llm_client_requirements_path.py`

_LOC~668 · funcs 17 · classes 4 · methods 3 · lambdas 11 · calls 318 · fan-in 0 · fan-out 2_

- _load_ns() @L26
- _check(label, cond) @L134
- _entry(id_, provider, model, api_key='k', base_url='', rpm=0, enabled=True) @L139
- test_diagnostics_preserve_nonboolean_routing_overrides(field, value, provider, expected) @L153  _Dry-run diagnostics apply the same pins, exclusions and local opt-ins as routin…_
- test_diagnostics_report_malformed_routing_override(field, value) @L167  _Invalid override types produce a named diagnostic error, not a coerced routing …_
- test_safety_floor_does_not_route_local_when_cloud_unavailable() @L176  _Unavailable cloud capacity never causes automatic GPU fallback._
- test_safety_floor_uses_available_cloud_only(provider) @L191  _Fallback keeps cloud session and hosted Ollama providers eligible._
- test_call_fails_without_local_opt_in_and_respects_unavailable_pin() @L202  _Local inference requires opt-in and an unavailable pin cannot be bypassed._
- test_failed_cloud_attempt_does_not_retry_on_local() @L223  _A failed cloud call cannot add a local retry candidate._
- test_closed_spend_gate_parks_paid_models_and_keeps_free_ones() @L239  _Fleet rule 1.10: a closed AI spend gate parks paid models only, and the call us…_
- test_closed_spend_gate_with_only_paid_models_waits_like_a_cooldown() @L250  _With only paid models behind a closed gate nothing is sent, and callers see a c…_
- test_gate_closing_mid_chain_fails_over_without_tripping_a_breaker() @L261  _A call refused by a gate that closed after selection fails over, and no breaker…_
- main() @L274

### `tests/test_openrouter_free_first` -- `tests/test_openrouter_free_first.py`

_LOC~481 · funcs 19 · classes 2 · methods 4 · lambdas 20 · calls 133 · fan-in 0 · fan-out 2_

- _extract_funcs(path, func_names, assign_names=()) @L12  _AST-extract selected top-level functions and assignments from a module._
- **class _NoLog** @L25
    _Silent logger stub._
- test_nemotron_free_registry_rules_and_idempotent_upgrade() @L31  _OpenRouter Nemotron :free models resolve to free tier with large/128k caps._
- _load_llm_free_helpers(candidates, try_fn, lm_fn=None) @L68  _Extract OpenRouter :free routing helpers and call_llm from llm_client.py._
- test_openrouter_free_cooldown_bounds() @L97  _OpenRouter :free cooldown defaults to 5m and clamps Retry-After to 1m..15m._
- test_openrouter_free_ordering_rotation_and_lm_fallback() @L107  _Nemotron :free runs first, rotates on 429/exhaustion, then falls back to LM wor…_
- _load_review_ladder(cands, policy_path) @L165  _Extract review ladder helpers from fix_engine.py._
- test_review_ladder_filters_are_lm_only_and_openrouter_never_reviews(tmp_path) @L200  _OpenRouter :free models are not reviewers: the LM passes run, then the frontier…_
- test_openrouter_free_first_knob_and_requirements_forwarding() @L270  _openrouter_free_first=False opts out cleanly; call_llm honors LlmRequirements._
- test_try_candidate_openrouter_free_credit_and_429_cool_model_only() @L336  _OpenRouter :free quota/429 trips per-model rate CB (5-15m), never the 1h endpoi…_
- test_openrouter_free_rotation_cap_and_402_short_circuit() @L381  _Rotation stops at openrouter_free_max_attempts and short-circuits immediately o…_
- test_coding_route_still_tries_openrouter_free_first() @L416  _Review exclusion leaves the OpenRouter :free route for non-review tasks (coding…_
- test_try_openrouter_free_receives_fix_schema_in_local_first_path(tmp_path) @L433  _apply_ai_fix's local_first branch passes json_schema=_FIX_GENERATION_JSON_SCHEMA_

### `tests/test_pr_review_fast_lane` -- `tests/test_pr_review_fast_lane.py`

_LOC~149 · funcs 8 · classes 5 · methods 8 · lambdas 3 · calls 47 · fan-in 0 · fan-out 3_

- **class _Ref** @L12
    _A PR head/base: a branch name and a commit SHA._
- **class _Comment** @L21
    _A PR comment: its body, posted by AB as the repo owner._
- **class _PR** @L31
    _The few PyGithub PullRequest attributes the fast lane reads._
- _reviewed(pr) @L48  _Give ``pr`` AB's review comment for its current head and description._
- **class _Repo** @L55
    _A fake repo that lists its open PRs._
- **class _GH** @L69
    _A fake Github client with one repo._
- lane(monkeypatch) @L82  _Stub the fast lane's collaborators and record which PRs get reviewed._
- test_unreviewed_promotion_head_is_reviewed(lane) @L99  _A promotion PR whose head has no review yet goes through _review_one._
- test_already_reviewed_head_is_skipped(lane) @L106  _A promotion PR whose current head was already reviewed costs nothing._
- test_non_promotion_pr_is_ignored(lane) @L115  _Feature, fix and back-merge PRs are left to the hourly scan._
- test_interval_zero_disables_the_lane(lane) @L123  _pr_review_fast_interval_s = 0 turns the fast lane off._
- test_skips_while_the_hourly_scan_holds_the_lock(lane) @L130  _The fast lane never reviews alongside a running scan_open_prs._
- test_edited_description_or_queued_retry_is_reviewed_again(lane) @L138  _Same head is not enough: an edited description or a review queued for_

### `tests/test_promote_unit_conflict_skip` -- `tests/test_promote_unit_conflict_skip.py`

_LOC~230 · funcs 13 · classes 0 · methods 0 · lambdas 0 · calls 85 · fan-in 0 · fan-out 0_

- _git(cwd, *args) @L38
- _repo(tmp_path) @L43
- _run(repo, src, tgt, out_file, split='1') @L59
- _tsa_shape(tmp_path) @L67  _Reproduce the exact live state of tsa/kvm/pxmx._
- test_the_full_merge_really_is_clean(tmp_path) @L105  _Anchors the premise: the fixture is NOT a genuine divergence. If this_
- test_promotion_survives_a_unit_that_conflicts_in_isolation(tmp_path) @L115  _THE regression. This exited 1 on every run before the fix._
- test_the_skipped_unit_is_still_carried(tmp_path) @L126  _Skipping must BATCH, never DROP. Advancing to a later endpoint has to_
- test_the_skip_is_reported_as_a_warning_not_an_error(tmp_path) @L140  _A recoverable skip annotated ::error:: marks a green run red, which is_
- test_a_genuine_divergence_still_fails_loudly(tmp_path) @L149  _The guard must not become a way to paper over a real conflict: when_
- test_a_real_conflict_is_not_reported_as_nothing_to_promote(tmp_path) @L167  _The failure mode the `conflicted` flag exists to prevent: falling_
- test_isolated_conflict_then_noop_tip_is_nothing_to_promote(tmp_path) @L184  _An early unit conflicts in isolation, but the tip of $SRC is a clean_
- test_nothing_to_promote_is_unaffected(tmp_path) @L215  _No units at all must still be the quiet no-op, not a conflict._
- test_batched_mode_is_unaffected(tmp_path) @L223  _PROMOTE_SPLIT=0 has a single endpoint (all of $SRC); the new skip path_

### `tests/test_remediation_merge_eligible` -- `tests/test_remediation_merge_eligible.py`

_LOC~129 · funcs 13 · classes 0 · methods 0 · lambdas 0 · calls 42 · fan-in 0 · fan-out 1_

- _rec(conf1=0.91, conf2=0.905, verdict1='Approve', verdict2='Approve', **kw) @L34
- test_the_exact_nw134_livelock_no_longer_remediates() @L49  _The production case: 0.91/0.905 against a 0.90 bar and a 0.95 target._
- test_merge_eligible_pr_is_not_held_back_from_merging() @L57  _remediation_pending delegates to should_remediate, so the hold lifts._
- test_score_between_the_bars_still_remediates_when_automerge_is_off() @L63  _Default threshold is 1.0 ("off"): behaviour is exactly as before._
- test_below_the_merge_bar_still_remediates() @L71
- test_a_reject_verdict_still_remediates_even_with_high_confidence() @L77  _A confident Reject is not merge-eligible; it must still be repaired._
- test_a_panel_that_could_not_run_is_not_an_approval() @L83
- test_exactly_at_the_bar_clears_it() @L88
- test_a_hair_under_the_bar_does_not_clear_it() @L94
- test_missing_confidence_is_not_an_approval() @L99
- test_helper_never_raises_on_junk() @L104  _Junk confidences and thresholds must degrade to "does not clear", not blow up._
- test_a_zero_threshold_is_honoured_not_rewritten_to_one() @L117  _0.0 is falsy; reading it with `or 1.0` would silently mean "auto-merge off"._
- test_threshold_is_clamped_into_range() @L125

### `tests/test_remediation_panel_states` -- `tests/test_remediation_panel_states.py`

_LOC~152 · funcs 13 · classes 0 · methods 0 · lambdas 0 · calls 24 · fan-in 0 · fan-out 1_

- test_deny_survives_the_other_panel_erroring() @L32  _Panel 1 DENIED with a real verdict; panel 2 was unavailable. There IS a_
- test_deny_survives_when_it_is_the_second_panel_that_ran() @L43
- test_low_score_survives_the_other_panel_erroring() @L50  _Not just denials -- a surviving Approve below target is still actionable._
- test_errored_panel_confidence_is_never_counted() @L60  _A stale confidence left on a panel that errored must not drag the score_
- test_both_panels_erroring_still_does_nothing() @L70  _The original behaviour is preserved where it was right: with no usable_
- test_no_verdict_and_no_status_still_reports_no_verdict() @L80
- test_approve_without_a_confidence_number_is_not_remediated() @L90
- test_missing_confidence_does_not_inflate_the_deficit_on_a_denial() @L100  _A denial with no number is still a denial, floored at the full target --_
- test_unparseable_confidence_is_treated_as_unknown_not_zero() @L108
- test_tier1_findings_still_win_when_confidence_is_unknown() @L116  _Unknown confidence must not swallow a real Tier-1 finding._
- test_unrated_seat_is_an_open_concern() @L128
- test_unrated_seat_is_ignored_when_address_all_concerns_is_off() @L137
- test_fully_rated_unanimous_panel_still_clears() @L145

### `tests/test_request_activity` -- `tests/test_request_activity.py`

_LOC~252 · funcs 26 · classes 0 · methods 0 · lambdas 4 · calls 89 · fan-in 0 · fan-out 6_

- isolated_activity(monkeypatch) @L12  _Keep process-local observations out of neighboring tests._
- test_provider_candidate_is_one_seat_not_two_and_free_cloud_is_cloud() @L20  _Waiting and dispatch share one seat; free hosted inference is not local._
- test_timeout_does_not_assert_that_a_remote_worker_stopped() @L46  _A returned timeout keeps unknown activity instead of reporting zero workers._
- test_mixed_local_cloud_seats_and_worker_proof() @L68  _A local executor and a cloud request are separate current observations._
- test_pool_unknown_and_legacy_running_remain_unproven() @L95  _Unknown dispatch retains uncertainty and cannot become an executing worker._
- test_scan_owner_is_frozen_and_panels_match_only_the_exact_pr(monkeypatch) @L114  _Moving a scan to its next subject cannot relabel a previous call._
- test_held_card_without_observations_is_unknown() @L133  _Persisted holds are not stopped jobs or an inferred zero-worker count._
- _no_rows(*args, **kwargs) @L146  _Fail the test if a disabled observation still reads or allocates activity state._
- test_disabled_knob_candidate_and_provider_run_original_without_rows(monkeypatch) @L151  _With the knob off, candidate and provider forward unchanged and allocate no row._
- test_disabled_knob_pool_forwards_progress_and_completion_without_rows(monkeypatch) @L175  _Pool has no config argument, so it reads the knob itself and passes callbacks t…_
- test_knob_defaults_to_enabled_when_unset(monkeypatch) @L201  _A config without the knob keeps observation on, for both an explicit and a load…_
- test_disabled_build_keeps_cards_but_omits_activity(monkeypatch) @L218  _With the knob off, build reads no activity; cards keep Now, steps and timing, m…_
- test_mission_route_passes_the_saved_knob_to_build(monkeypatch) @L241  _routes._mission forwards dashboard_mission_control to mission_control.build as …_

### `tests/test_reviewer_assistant_cap` -- `tests/test_reviewer_assistant_cap.py`

_LOC~180 · funcs 12 · classes 2 · methods 3 · lambdas 5 · calls 59 · fan-in 0 · fan-out 0_

- _extract(names) @L30
- _constant(name) @L39  _Read an int module constant without importing fix_engine._
- **class _Logger** @L49
- _build(dispatch_results) @L59  _Exec _run_reviewer_turn in a synthetic namespace._
- _tool_turn(text) @L108  _A turn that narrates and then asks for a file — never a verdict._
- _run(dispatch_results) @L118
- _cap() @L125
- _assistant_msgs(calls, which=-1) @L129
- test_long_assistant_turn_is_capped_in_the_conversation() @L133  _The exact live failure shape: a reasoning model rambles per turn and the_
- test_text_at_or_below_the_cap_passes_through_unchanged() @L144
- test_tool_calls_are_not_truncated() @L151  _Only the prose copy is capped — the structured calls must survive_
- test_wrapup_fallback_returns_the_full_text_not_the_capped_copy() @L161  _last_text feeds the verdict fallback — the cap must not leak into it._
- test_verdict_in_a_long_narration_turn_returns_in_full() @L174  _A verdict is parsed from the FULL text before any cap applies._

### `tests/test_show_log_details` -- `tests/test_show_log_details.py`

_LOC~225 · funcs 13 · classes 0 · methods 0 · lambdas 0 · calls 57 · fan-in 0 · fan-out 1_

- _fragment(task) @L17  _Render the real working fragment using its real task-card projection._
- test_no_details_hides_the_button_without_inventing_activity(fields) @L29  _A phase and stepper alone do not enable an empty log._
- test_step_already_visible_in_now_does_not_enable_the_button(stream) @L40  _A recorded step is already on the card, not additional log content._
- test_model_output_is_preserved_only_when_it_adds_to_now(step, stream, expected) @L58  _Suppress duplicate Now text, including its stream-tail fallback, not extra outp…_
- test_stream_repeating_the_scoped_now_line_does_not_enable_a_log() @L65  _A scope prefix does not turn the visible activity line into new details._
- test_issue_784_generating_fix_step_with_no_output_has_no_log_button(stream) @L75  _Reproduce #784 using the real task updates, route and working-card template._
- test_route_follows_real_within_phase_updates_and_preserves_existing_fields() @L92  _The existing task mechanisms, not fabricated phase history, drive details._
- _working_source() @L177  _Extract the actual working-card controller without unrelated page code._
- _click(**payload) @L184  _Execute Show log and optionally its next refresh in Node, without a server._
- test_show_log_click_uses_activity_details_as_inert_text_and_hide_does_not_fetch() @L192  _Clicking must consume the details field even when the stream says none._
- test_open_log_survives_refresh_only_while_details_exist(has_log) @L202  _An empty refreshed card must not reopen an empty log or throw on its missing bu…_
- test_details_disappearing_between_fragment_and_click_remove_the_button() @L211  _The fetch race does not leave a blank or none log open._
- test_finished_and_failed_log_requests_keep_existing_feedback(payload, expected) @L222  _Task completion and transient network failures keep their explicit messages._

### `tests/test_submission_store` -- `tests/test_submission_store.py`

_LOC~159 · funcs 13 · classes 0 · methods 0 · lambdas 1 · calls 99 · fan-in 0 · fan-out 1_

- store(tmp_path) @L18  _Use a private throwaway store._
- issue(store, name, repositories) @L23  _Generate a high-entropy test key before registering its verifier._
- test_key_is_one_time_and_scope_is_enforced(store) @L30  _The verifier is never returned, and a key cannot submit elsewhere._
- test_revocation_and_submission_ownership(store) @L46  _Only the current valid key may read its own submissions._
- test_retry_is_idempotent_and_conflicting_reuse_rejected(store) @L60  _A retry cannot replace the content previously associated with an ID._
- test_corrupt_store_never_creates_a_new_key(store) @L75  _Unreadable state cannot be replaced with an empty store._
- test_corrupt_scope_cannot_authorize_substring_matches(store) @L84  _A malformed scope cannot become a substring-based allowlist._
- test_unauthenticated_lookup_does_not_read_patch_store(store) @L94  _Untrusted requests cannot force the patch store to be parsed._
- test_pending_quota_is_per_key_and_rejection_frees_capacity(store, monkeypatch) @L101  _A key cannot fill the whole quarantine and rejection releases a slot._
- test_total_patch_size_is_bounded(store, monkeypatch) @L114  _A bounded queue cannot accumulate arbitrary amounts of patch data._
- test_invalid_input_and_unknown_keys_fail_closed(store) @L123  _Reject malformed scopes, requests, and credentials._
- test_concurrent_retries_make_only_one_record(store) @L138  _Concurrent requests with the same idempotency key cannot duplicate work._
- test_rejection_retains_audit_and_retry_status(store) @L149  _Rejection removes the patch but cannot reopen it via an idempotent retry._

### `tests/test_worker_activity` -- `tests/test_worker_activity.py`

_LOC~150 · funcs 13 · classes 0 · methods 0 · lambdas 1 · calls 81 · fan-in 0 · fan-out 1_

- isolated(monkeypatch) @L8  _Keep process-local telemetry and the test clock deterministic._
- test_exact_owner_and_each_review_seat_stay_separate() @L15  _Sharing a model or panel scope does not collapse concurrent request seats._
- test_legacy_running_is_not_execution_or_a_serving_model() @L28  _Old hubs report a reservation, not worker acceptance or generation._
- test_execution_proof_and_phase_transitions_clear_old_assignment() @L39  _A later queue/wait state cannot inherit a prior worker node or serving model._
- test_unscoped_or_invalid_queue_count_is_not_displayed(scope, count) @L58  _No hub-global cross-tenant count or coerced input reaches the new badges._
- test_cached_status_age_and_expiry_do_not_gain_freshness(field, state, extra) @L71  _Cached status is dated by its original observation, not repeated delivery._
- test_invalid_proof_age_stays_unknown(state, field, age) @L85  _Invalid cached ages cannot prolong or manufacture execution proof._
- test_unsafe_node_names_are_not_exposed(value) @L99  _Worker metadata cannot expose address/opaque-ID fields or raw markup._
- test_generic_keepalive_cannot_refresh_an_execution_observation() @L106  _Transport liveness does not keep an old worker observation current._
- test_noncontract_execution_state_is_not_worker_proof() @L115  _Only running plus the explicit worker-state contract counts as execution._
- test_extremely_old_integer_age_is_stale_not_a_numeric_overflow() @L122  _Large JSON integers cannot break progress callbacks or revive old proof._
- test_terminal_unknown_absent_and_held_are_distinct() @L130  _No observations means unknown, while a timeout is retained as uncertainty._
- test_snapshots_and_summaries_do_not_mutate_registry_or_expose_internal_tokens() @L144  _Display callers cannot alter live records or receive internal call identities._

### `feature_drive` -- `feature_drive.py`

_LOC~647 · funcs 16 · classes 0 · methods 0 · lambdas 0 · calls 198 · fan-in 3 · fan-out 10_

- _meta(issue) -> dict @L73  _Human-readable identity of a feature request, stored on its record so the_
- _is_feature_request(body) @L150  _True if the issue body carries the feature-request marker._
- _fix_context_block(body) @L156  _Best-effort hub screenshot/console context via the same helper_
- classify(issue_title, issue_body, config) @L170  _Stage A (deterministic) then Stage B (one LLM call). Returns:_
- _model_label(used_model) @L260  _Return "provider/model" for the model that ran, or "" if unknown._
- _is_classifier_error_record(rec) @L268  _True for a record parked only because the CLASSIFIER failed — the_
- _flag_classifier_exhausted(gh_repo, issue, rec) @L286  _Park an issue whose classification failed on every attempt. Unlike_
- _already_commented(issue, marker_prefix) @L317  _True if a trusted comment carrying `marker_prefix` already exists — the_
- _flag_issue(gh_repo, issue, result, force_comment=False) @L334  _Labels + comments a boundary-crossing request. No code touched, issue_
- _clarify_marker(questions) @L371  _Content-hash the questions into the marker so a re-run with the SAME_
- _clarify_issue(gh_repo, issue, result) @L381  _Labels + comments an under-specified (but not risky) request with_
- scan_feature_requests(gh, config) @L414  _Feature auto-drive's intake worker — see module docstring. Classifies_

### `pr_review_score` -- `pr_review_score.py`

_LOC~441 · funcs 12 · classes 0 · methods 0 · lambdas 0 · calls 137 · fan-in 8 · fan-out 1_

- _marker() @L73  _The pre-review marker, sourced from pr_review when importable._
- _gh_json(repo, pr, fields) @L83  _Return `gh pr view` JSON for the given fields, or raise RuntimeError._
- is_trusted_comment(c) @L109  _True if a PR or issue comment was written by the repo's owner._
- _latest_review_comment(comments) @L122  _The most recent AppBuilder pre-review comment body, or None._
- _section_bounds(body) @L142  _Yield (title_line, start, end) for each panel section in the comment._
- parse_review(body) @L154  _Parse a pre-review comment body into a structured score report._
- _concern_snippets(body, panel_title) @L210  _Pull the dissenting-reviewer critique bullets for a panel (for humans)._
- read_pr_review(pr) @L240  _Parse the pre-review AppBuilder posted on a PyGithub PR._
- dissent_feedback(report, body, min_pct=90) @L263  _Turn a parsed review into actionable retry guidance for the fix engine._
- render_human(report, body, min_pct) @L309  _Render a parsed review as plain text for the terminal._
- fetch_report(repo, pr, want_head=None, watch=False, timeout=600, interval=20) @L345  _Fetch (optionally waiting for a review of `want_head`) and parse the review._
- main(argv=None) @L380  _CLI entry point: report the PR's review score and return a gate exit code._

### `repo_tools` -- `repo_tools.py`

_LOC~1071 · funcs 11 · classes 4 · methods 20 · lambdas 0 · calls 406 · fan-in 11 · fan-out 0_

- **class RepoToolExecutor** @L75
    _Runs the read-only repo tools inside one checkout, refusing paths that escape i…_
- _tool_name_and_args(tool_call: Dict[str, Any]) -> tuple[str, Dict[str, Any]] @L234  _Pull the tool name and arguments from a tool call, in either of its two shapes._
- _augment_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]] @L253  _Copy the messages and add the tool instructions to the system prompt._
- _result_text(result: Any) -> str @L265  _Return the text of an LLM result, whether a dict or a plain value._
- run_agentic_fix(call_llm_fn: Callable[[List[Dict[str, Any]], Optional[List[Dict[str, Any]]]], Any], messages: List[Dict[str, Any]], repo_checkout_path: str, *, max_iterations: int=8, max_result_chars: int=12000, logger: Any=None) -> str @L278  _Run a bounded read-only tool loop and return the model's final text._
- check_file_syntax(path: str, timeout_s: int=60) -> Dict[str, Any] @L456  _Language-aware syntax check of one file. Returns {"ok": bool,_
- **class MutatingRepoToolExecutor** @L502 `(RepoToolExecutor)`
    _RepoToolExecutor plus edit_file/create_file/check_syntax. Remembers_
- _compact_history(messages: List[Dict[str, Any]], budget_chars: int, keep_recent: int=8) -> None @L782  _Elide the oldest tool results once the conversation outgrows the_
- run_mutating_agent(call_llm_fn: Callable[[List[Dict[str, Any]], Optional[List[Dict[str, Any]]]], Any], messages: List[Dict[str, Any]], repo_checkout_path: str, *, max_iterations: int=40, max_result_chars: int=12000, context_budget_chars: int=160000, logger: Any=None, checkpoint=None, resume_state=None) -> str @L802  _Bounded build loop for a function-calling model: the model edits the_
- **class LocalFixError** @L911 `(ValueError)`
    _A local model did not complete a usable tool-based fix._
- **class LocalFixRollbackError** @L915 `(RuntimeError)`
    _A temporary fix checkout could not be restored safely._
- run_local_fix_agent(call_llm_fn, messages, repo_checkout_path, *, max_iterations=40, max_result_chars=12000) @L919  _Turn guarded temporary edits into the normal fix response, then restore the tre…_

### `tests/test_az_console_shell_vetting` -- `tests/test_az_console_shell_vetting.py`

_LOC~437 · funcs 12 · classes 1 · methods 0 · lambdas 2 · calls 24 · fan-in 0 · fan-out 1_

- test_attack_is_blocked_in_read_only_mode(label, cmd) @L347
- test_bypass_is_blocked_in_read_only_mode(label, cmd) @L354
- test_read_only_hole_is_blocked(label, cmd) @L361
- test_legitimate_diagnostic_is_allowed(cmd) @L368
- test_mutation_mode_still_permits_anything() @L373  _Hardening read-only mode must not change the explicit opt-in path._
- test_empty_command_is_refused() @L379
- test_unparseable_command_is_refused() @L385
- test_interpreters_are_not_on_the_read_allowlist() @L391  _Belt and braces: the two sets must never overlap again._
- test_fetch_target_only_accepts_loopback() @L397
- _invoke_argv(monkeypatch, config) @L409  _The az argv run_server_shell builds for `tail -f`, with login and_
- test_read_only_script_is_time_limited_on_the_vm(monkeypatch) @L424  _The local timeout only stops `az`; the VM would keep running a command_
- test_mutation_script_is_sent_unwrapped(monkeypatch) @L433  _With mutation on, a long command (an upgrade) may outlive the call._

### `tests/test_feature_build` -- `tests/test_feature_build.py`

_LOC~617 · funcs 14 · classes 15 · methods 30 · lambdas 12 · calls 254 · fan-in 0 · fan-out 3_

- _load_ns() @L38
- **class _FakeGitCmd** @L220
- **class _FakeIndex** @L233
- **class _FakeRemote** @L241
- **class _FakeRemotes** @L252
- **class _FakeHead** @L257
- **class _FakeRepoGit** @L265
- **class _FakeGhIssue** @L279
- **class _FakePR** @L292
- **class _FakeGhRepo** @L301
- _check(label, cond) @L315
- main() @L320

### `tests/test_fix_apply` -- `tests/test_fix_apply.py`

_LOC~493 · funcs 12 · classes 3 · methods 4 · lambdas 2 · calls 219 · fan-in 0 · fan-out 0_

- _load_funcs() @L30
- _check(label, cond) @L74
- test_unclosed_json_logs_thread_and_length_not_generated_code(tmp_path, caplog) @L79  _Malformed model output can be correlated with completion metadata without echoi…_
- test_invalid_json_diagnostics_are_safe_and_reset(tmp_path) @L97  _A failed parse records only the first decoder category and position._
- main() @L113
- test_an_edit_stub_for_a_file_written_by_fixes_is_not_an_error() @L356  _ab#539: the model listed a new test file as an edit with search/replace_
- test_edit_path_with_repo_name_prefix_is_resolved(tmp_path) @L376  _Local models write "lm/core/src/x.py" for "core/src/x.py"; only leading_
- test_unsafe_repo_targets_remain_rejected(tmp_path) @L396  _Log filtering must never turn an absolute or escaping path into a write._
- test_symlinks_escaping_repo_are_rejected(tmp_path) @L407  _A symlinked parent directory or a relative final symlink must not escape._
- test_empty_search_rejects_batch_before_any_writes(tmp_path) @L432  _Empty anchors surface retry feedback without partially applying a batch._
- test_fix_apply() @L469  _pytest entry point. CI runs `pytest -q .`, which collects nothing from a_
- test_no_change_reply_is_reported_not_retried_as_no_edits() @L482  _A coder that finds no code cause answers {"no_change": why, "edits": []}; the_

### `tests/test_fix_button_promotion_guard` -- `tests/test_fix_button_promotion_guard.py`

_LOC~137 · funcs 12 · classes 0 · methods 0 · lambdas 0 · calls 32 · fan-in 0 · fan-out 0_

- _extract(name, src=SRC) @L41
- _promotion_re() @L51  _Use the REAL regex from pr_remediate, so this test tracks the shipped_
- test_fix_one_pr_refuses_promotion_branches() @L65
- test_the_guard_reuses_pr_remediates_pattern_not_a_copy() @L70  _Two independently maintained definitions of 'is this a promotion_
- test_pr_remediate_is_imported_in_the_function() @L78  _pr_remediate imports pr_review, so a module-level import would be a_
- test_guard_precedes_the_push() @L86  _Refusing after a fix was generated would still burn a model budget, and_
- test_guard_precedes_fix_generation() @L92
- test_guard_shares_the_automated_paths_config_flag() @L98
- test_the_branches_that_broke_the_fleet_are_matched() @L104
- test_ordinary_branches_are_still_fixable() @L111  _The Fix button must keep working for the PRs it exists for._
- test_the_refusal_explains_the_fix_forward_route() @L121  _"Refused" with no route is what makes an operator reach for the manual_
- test_description_repair_still_runs_for_promotion_prs() @L133  _fix_pr_description edits the PR body, never the branch, so it cannot_

### `tests/test_ghost_alerts` -- `tests/test_ghost_alerts.py`

_LOC~148 · funcs 10 · classes 5 · methods 10 · lambdas 4 · calls 58 · fan-in 0 · fan-out 3_

- _body(line, mod='ab-core') @L7  _An AB-filed issue body carrying a log line._
- test_refused_edit_is_ghost() @L13  _AB's own refused-edit line is a ghost._
- test_llm_outage_ghost_only_when_online() @L18  _An LLM outage alert is a ghost only while an endpoint is online._
- test_person_report_and_real_error_are_not_ghosts() @L26  _Human reports and other modules' errors stay open._
- **class _Issue** @L32
    _Minimal GitHub issue stub._
- **class _Repo** @L50
    _Minimal repo stub._
- test_sweep_closes_only_ghosts(monkeypatch) @L66  _The sweep closes ghosts, comments why, and leaves real issues._
- test_unrelated_noise_in_body_is_not_ghost() @L77  _Other self-scan noise lines (e.g. a persistence failure) are real faults, not g…_
- test_phrase_outside_evidence_is_not_ghost() @L84  _A real fault whose surrounding text quotes a refused edit stays open._
- test_sweep_skips_pull_requests(monkeypatch) @L90  _A labelled PR is never closed by the sweep._
- test_requeue_stale_holds_caps_and_needs_llm(monkeypatch) @L99  _Held-for-no-model records become failed (retry lane), at most `limit` per call,…_
- test_clear_needs_human_label_removes_label() @L122  _The requeue drops ab-needs-human from the issue; a missing issue is swallowed._

### `tests/test_os_updates_ab` -- `tests/test_os_updates_ab.py`

_LOC~136 · funcs 14 · classes 0 · methods 0 · lambdas 6 · calls 68 · fan-in 0 · fan-out 2_

- ab(tmp_path, monkeypatch) @L15
- _check(monkeypatch) @L25
- test_check_is_patchable_when_the_helper_is_installed(ab, monkeypatch) @L37
- test_watchdog_does_not_clear_package_state_blocker(ab, monkeypatch) @L44  _Installing the helper does not finish an interrupted transaction._
- test_watchdog_does_not_clear_helper_probe_failure(ab, monkeypatch) @L51  _A failed helper probe is not a sudo-access blocker the watchdog can clear._
- test_watchdog_keeps_legacy_helper_recovery_blocker(ab, monkeypatch) @L60  _AB cannot use LM's Fix access action to replace its older helper._
- test_without_the_helper_apply_is_blocked(ab, monkeypatch) @L70
- test_apply_and_reboot_go_through_the_watchdog(ab, monkeypatch, cmd, data, expected) @L83
- test_gives_up_when_the_watchdog_never_answers(ab, monkeypatch) @L102
- test_watchdog_records_a_failure(ab, monkeypatch) @L110
- test_hub_agent_dispatches_os_update_commands_off_the_receive_loop() @L120
- test_vendored_copies_match_lm_when_checked_out_side_by_side(mine, lms) @L131

### `tests/test_pr_merge_ledger` -- `tests/test_pr_merge_ledger.py`

_LOC~152 · funcs 12 · classes 0 · methods 0 · lambdas 2 · calls 52 · fan-in 0 · fan-out 0_

- _load(path, *names) @L25
- env() @L40  __record_merge_milestone / pr_merge_totals wired to a fake state + a_
- test_merge_is_recorded(env) @L56
- test_auto_merge_is_its_own_bucket(env) @L61  _An auto-merged PR carries BOTH flags; the template renders it as_
- test_recording_the_same_pr_twice_does_not_double_count(env) @L68  _PR records are rewritten on every poll — the tally must be idempotent._
- test_non_merge_updates_do_not_touch_the_ledger(env) @L75
- test_ledger_only_persists_when_it_actually_changed(env) @L82
- test_total_survives_ring_buffer_eviction(env) @L89  _THE REGRESSION. Merge 150 PRs while the capped pr_reviews store only_
- test_the_old_tally_is_what_regressed(env) @L114  _Pin the actual bug: tallying the capped store under-counts once it has_
- test_seed_backfills_from_surviving_records(env) @L129  _Upgrading must not reset the badges to zero._
- test_seed_is_a_union_not_a_replace(env) @L142  _Re-seeding on every boot must not drop keys already in the ledger whose_
- test_seed_survives_a_junk_store(env) @L150

### `tests/test_promote_ops` -- `tests/test_promote_ops.py`

_LOC~296 · funcs 16 · classes 5 · methods 6 · lambdas 1 · calls 102 · fan-in 0 · fan-out 1_

- _isolated(fn) @L25
- _fresh_promote_ops(config_dir) @L40  _Import promote_ops with a stub `main` (for CONFIG_DIR) so the state file_
- _now() @L49
- _install_fake_routes(promotable) @L53  _Stub the routes module promote_ops reaches into at runtime._
- test_due_routes() @L66
- test_state_roundtrip() @L92
- test_run_cycle() @L115
- test_run_cycle_isolates_repo_failures() @L155  _A per-repo failure must not abort the fan-out, and the timer still resets_
- _fake_github_module() @L180  _A stub `github` module whose Github records create_dispatch calls._
- test_dispatch_contract() @L212
- test_run_cycle_skips_repo_without_promote_workflow_quietly() @L239  _A monitored repo with no promote.yml (GitHub 404 — e.g. an empty repo)_
- main() @L276

### `tests/test_remediation_objective` -- `tests/test_remediation_objective.py`

_LOC~178 · funcs 12 · classes 0 · methods 0 · lambdas 0 · calls 24 · fan-in 0 · fan-out 1_

- test_empty_record_does_not_remediate() @L14
- test_human_override_stops_automatic_remediation() @L22
- test_panel_unavailable_does_not_remediate() @L30
- test_no_verdict_recorded_does_not_remediate() @L46
- test_deny_verdict_triggers_remediation() @L62
- test_reject_verdict_is_case_insensitive() @L77
- test_approve_below_target_triggers_remediation() @L91
- test_approve_at_target_is_left_alone() @L106
- test_tier1_findings_trigger_remediation_even_at_target() @L121
- test_custom_target_score_respected() @L135
- test_malformed_target_falls_back_to_default() @L150
- test_target_score_is_clamped() @L165

### `tests/test_repo_tools_build_agent` -- `tests/test_repo_tools_build_agent.py`

_LOC~162 · funcs 16 · classes 0 · methods 0 · lambdas 0 · calls 84 · fan-in 0 · fan-out 1_

- _repo(name) @L16
- _tc(name, idx=0, **args) @L26
- test_edit_file_requires_unique_exact_match() @L30
- test_edit_reports_syntax_error() @L44
- test_writes_refused_outside_sandbox_and_in_protected_dirs() @L51
- test_rollback_restores_edits_and_removes_created_files() @L62
- test_check_file_syntax_json_and_unknown(tmp_path=None) @L74
- test_run_mutating_agent_edits_then_returns_summary() @L82
- test_summary_before_any_edit_is_nudged() @L103
- test_provider_error_rolls_back_partial_work() @L122
- test_iteration_cap_forces_final_summary_without_tools() @L142
- test_history_compaction_elides_old_tool_output() @L157

### `tests/test_review_file_context_headers` -- `tests/test_review_file_context_headers.py`

_LOC~130 · funcs 12 · classes 0 · methods 0 · lambdas 0 · calls 40 · fan-in 0 · fan-out 0_

- _extract(path, funcs, assigns) @L27
- ns() @L40
- test_pr_review_header_style_is_found(ns) @L68  _The regression: this returned [] and blinded every PR pre-review._
- test_git_header_style_still_works(ns) @L74
- test_unified_diff_a_prefix_is_not_captured(ns) @L78  _`--- a/x` is a real unified-diff header; the git pattern owns it, and it_
- test_mixed_styles_are_both_found_without_duplicates(ns) @L84
- test_duplicate_paths_are_collapsed(ns) @L90
- test_limit_is_respected(ns) @L95
- test_empty_and_none_prompts_are_safe(ns) @L99
- test_a_removed_line_is_not_mistaken_for_a_header(ns) @L104  _A deleted line renders as '-<content>'; only a real '--- path' header_
- test_pr_review_diff_text_still_emits_the_matched_style() @L110  _Pin the producer against the consumer: if _pr_diff_text ever stops using_
- test_full_file_context_uses_the_shared_helper() @L122  __full_file_context must go through _diff_context_paths, not re-implement_

### `tests/test_truncated_fix_fence` -- `tests/test_truncated_fix_fence.py`

_LOC~198 · funcs 12 · classes 0 · methods 0 · lambdas 0 · calls 63 · fan-in 0 · fan-out 0_

- _load() @L44
- _extract_raw(content) @L60  _Reproduce parse_and_apply's `raw` binding exactly._
- _fixture(fence=True, indent=2) @L69  _One COMPLETE edit followed by a second cut mid-"search" string._
- _salvaged_edits(text) @L102
- test_fenced_truncation_is_salvaged_via_raw() @L109  _The regression: a FENCED truncated response must still salvage._
- test_unfenced_truncation_still_salvaged() @L128  _The path that already worked must keep working (no regression)._
- test_salvage_survives_fence_with_any_indent() @L135  _Indentation is a formatting choice; salvage must not depend on it._
- test_partial_edit_is_never_applied() @L143  _A half-written edit must be dropped, not closed into a deletion._
- test_nothing_complete_yields_none() @L156  _Cut before the FIRST edit closes -- there is nothing to salvage._
- test_complete_response_is_left_alone() @L163  _Not truncated -- a different repair applies; must return None._
- test_call_site_passes_raw_not_content() @L170  _Pin the call site itself, so the bug cannot be reintroduced._
- test_repair_never_raises() @L181  _Contract: a repair failure degrades, it does not raise._

### `codebase_audit/audit_db` -- `codebase_audit/audit_db.py`

_LOC~279 · funcs 11 · classes 0 · methods 0 · lambdas 0 · calls 101 · fan-in 0 · fan-out 1_

- compute_code_hash(code_content: str) -> str @L21
- get_db(db_path: str=DEFAULT_DB_PATH) -> sqlite3.Connection @L26
- _create_tables(conn: sqlite3.Connection) @L33  _Creates tables and indexes if they do not exist._
- init_db(db_path: str=DEFAULT_DB_PATH) @L93  _Initializes findings, mutes, and attack_scenarios tables, auto-seeding if empty._
- seed_db(db_path: str=DEFAULT_DB_PATH, force: bool=False) -> Tuple[int, int] @L101  _Seeds the database from bundled JSON data files in data/ if empty or forced._
- export_db(db_path: str=DEFAULT_DB_PATH, target_dir: Optional[str]=None) -> Tuple[int, int] @L165  _Exports findings and attack scenarios from the database to JSON files in data/._
- is_muted(code_hash: str, title: str, db_path: str=DEFAULT_DB_PATH) -> Tuple[bool, Optional[str]] @L183
- mute_finding(code_hash: str, title: str, reason: str, muted_by: str='operator', db_path: str=DEFAULT_DB_PATH) @L194
- unmute_finding(code_hash: str, db_path: str=DEFAULT_DB_PATH) @L213
- record_finding(repo: str, file_path: str, start_line: int, end_line: int, function_name: str, panel: str, severity: str, title: str, description: str, code_content: str, db_path: str=DEFAULT_DB_PATH) -> int @L225
- list_findings(repo: Optional[str]=None, status: Optional[str]=None, panel: Optional[str]=None, db_path: str=DEFAULT_DB_PATH) -> List[Dict] @L262

### `setup/coordinator_env/pr_loop` -- `setup/coordinator_env/pr_loop.py`

_LOC~388 · funcs 11 · classes 0 · methods 0 · lambdas 0 · calls 158 · fan-in 0 · fan-out 0_

- get_db() @L28
- is_coordinator_dispatched(repo: str, pr_number: int) -> Tuple[bool, Optional[str]] @L47  _Checks if a PR was dispatched/worked on by this coordinator._
- track_dispatched_pr(repo: str, pr_number: int, model_name: str=None, desc: str='') -> None @L75  _Registers a PR as dispatched by this coordinator._
- untrack_dispatched_pr(repo: str, pr_number: int) -> None @L87  _Removes or closes a tracked PR._
- list_dispatched_prs() -> list @L99  _Returns list of all active coordinator-dispatched PRs._
- run_cmd(cmd: list) -> Tuple[int, str, str] @L111  _Runs a shell command and returns (code, stdout, stderr)._
- scan_open_prs(repos: list=None) -> list @L120  _Scans repositories for open PRs._
- parse_pr_feedback(repo: str, pr_number: int) -> dict @L140  _Extracts App Builder skeptical review and state-logic panel feedback._
- generate_fix_spec(repo: str, pr_number: int) -> str @L218  _Builds a standalone, cited worker specification to fix a rejected PR._
- trigger_rework_loop(repo: str, pr_number: int, author_model: str=None) -> dict @L254  _Penalizes the previous model if known, selects the next best worker, and output…_
- main() @L301

### `tests/test_auto_scale` -- `tests/test_auto_scale.py`

_LOC~121 · funcs 12 · classes 0 · methods 0 · lambdas 4 · calls 62 · fan-in 0 · fan-out 2_

- _vm(name='LM-HUB', size='Standard_B2als_v2', free_gb=2.0, cpu=5.0, credits=300.0, **kw) @L10
- test_short_of_memory_grows_to_the_cheapest_larger_allowed_size() @L17
- test_short_but_nothing_larger_allowed_needs_work_not_a_resize() @L22
- test_one_low_sample_is_not_sustained() @L28
- test_burstable_out_of_credits_above_baseline_needs_more_cpu_capacity() @L34
- test_cooldown_and_lm_ab_are_not_resized() @L43
- test_resize_vm_refuses_lm_ab_before_running_anything(monkeypatch) @L50
- test_shrink_is_recommended_only_with_a_full_week_and_2x_headroom() @L56
- test_run_resizes_one_vm_per_run_and_files_what_it_cannot_fix(monkeypatch, tmp_path) @L64
- test_collect_uses_read_only_az_and_reads_series(monkeypatch) @L92
- test_settings_save_allowed_sizes_per_vm() @L111

### `tests/test_fix_outcomes` -- `tests/test_fix_outcomes.py`

_LOC~173 · funcs 12 · classes 0 · methods 0 · lambdas 4 · calls 83 · fan-in 0 · fan-out 4_

- config_dir(tmp_path, monkeypatch) @L27  _Point CONFIG_DIR at a fresh tmp_path so each test has its own fix_outcomes.json…_
- test_summary_rolls_up_attempts_passes_feedback_cost_and_reasons() @L33  _Two m1 attempts and one m2 attempt roll up per model, sorted by model, with rat…_
- test_summary_skips_garbage_lines_and_records_older_than_the_window() @L53  _An unparsable line and a record from 2000 are ignored; only the recent record c…_
- test_summary_of_a_missing_file_is_empty() @L66  _With no outcomes recorded yet the summary is an empty list, not an error._
- test_tally_counts_this_threads_paid_calls_only(monkeypatch) @L71  _start_tally() sums the paid calls made on this thread; another thread sees no t…_
- test_record_tolerates_missing_note(tmp_path, monkeypatch) @L95  _A panel reject with no critique (note None) is still recorded, never raised._
- test_unscored_attempt_counts_cost_but_not_attempts_passes_or_reasons() @L102  _An unscored attempt (review or verification never ran) adds its cost and an_
- test_malformed_fields_never_raise_and_good_record_still_counts() @L119  _A non-numeric usd, a non-list reasons and a non-string result are ignored_
- test_file_is_trimmed_to_the_newest_records_once_it_passes_the_line_cap() @L133  _Past _MAX_LINES the file is cut to the newest _KEEP_LINES, the new record inclu…_
- test_summary_skips_unknown_result_and_unknown_reason() @L153  _A record with an unknown result is not an attempt; an unknown reason is not cou…_
- test_knob_off_records_nothing_and_summary_is_empty(config_dir, monkeypatch) @L165  _FIX_OUTCOMES_ENABLED false: record writes no file; an existing file is not summ…_

### `tests/test_hub_log_mirror` -- `tests/test_hub_log_mirror.py`

_LOC~105 · funcs 9 · classes 3 · methods 5 · lambdas 2 · calls 48 · fan-in 0 · fan-out 0_

- _ns(tmp_path, **extra) @L19
- test_tail_lines_reads_only_the_newest_lines(tmp_path) @L30
- test_persist_dedups_and_caps(tmp_path) @L38
- test_stale_mirror_files_are_pruned(tmp_path) @L46
- **class _Issue** @L56
- **class _Repo** @L61
- **class _Gh** @L69
- _verify(tmp_path, mirror_text) @L77
- test_evidence_still_in_a_spoke_named_file_is_not_clean(tmp_path) @L89
- test_evidence_gone_starts_cooling_period(tmp_path) @L96
- test_nothing_awaiting_skips_all_work(tmp_path) @L101

### `tests/test_merge_transient` -- `tests/test_merge_transient.py`

_LOC~120 · funcs 6 · classes 5 · methods 10 · lambdas 5 · calls 43 · fan-in 0 · fan-out 0_

- **class GithubException** @L18 `(Exception)`
- **class _PR** @L24
- **class _Repo** @L37
- **class _GH** @L45
- **class _Logger** @L53
- _merge_pr() @L58  _merge_pr and its helpers, bound to stubs; returns (fn, review updates)._
- test_a_required_check_still_running_is_retried_not_refused() @L78
- test_a_merge_already_in_progress_is_retried_not_refused() @L87
- test_a_pr_merged_by_a_concurrent_attempt_is_a_success() @L94
- test_a_real_rule_violation_is_still_a_refusal() @L102
- test_a_running_check_next_to_a_real_blocker_is_still_a_refusal() @L111  _GitHub lists every violation; one transient line must not hide the rest._

### `tests/test_pr_actions_branch_deletion` -- `tests/test_pr_actions_branch_deletion.py`

_LOC~119 · funcs 7 · classes 6 · methods 9 · lambdas 1 · calls 44 · fan-in 0 · fan-out 1_

- **class _Ref** @L22
- **class _Repo** @L30
- **class _Head** @L39
- **class _PR** @L44
- _load_delete_pr_branch(config) @L49  _Extract _delete_pr_branch from source, bound to stub collaborators._
- test_merging_a_pr_from_a_shared_branch_does_not_delete_it(ref) @L72
- test_appbuilder_branches_are_still_cleaned_up(ref) @L81
- test_unrecognised_branch_is_kept() @L88
- test_fork_head_is_never_touched() @L95
- test_cleanup_disabled_by_config_keeps_everything() @L103
- test_delete_failure_is_swallowed_not_raised() @L110  _Cleanup must never turn a successful merge into an error._

### `tests/test_promote_pr_create_hardening` -- `tests/test_promote_pr_create_hardening.py`

_LOC~149 · funcs 11 · classes 0 · methods 0 · lambdas 0 · calls 39 · fan-in 0 · fan-out 0_

- _pr_step() @L53
- _code_lines() @L62  _The step's shell, minus comment and blank lines -- so a rule about what_
- test_the_step_still_exists_and_is_valid_shell() @L73
- test_no_eval_anywhere_in_the_step() @L85  _$title is an attacker-influencable commit subject; eval would execute it._
- test_gh_calls_pass_arguments_as_separate_words() @L93
- test_there_is_a_bounded_retry() @L99
- test_pr_create_is_not_blindly_retried() @L107  _A create that landed server-side but flaked in transit must not run twice._
- test_pr_create_failure_is_tested_with_if_not_dollar_question() @L115  _The step runs under `bash -e`, where `$?` is never reached._
- test_a_flaked_create_rechecks_before_failing() @L125
- test_command_substitutions_tolerate_failure_under_bash_e() @L134  _`existing=$(find_existing)` aborts the whole step under bash -e when the_
- test_a_genuine_failure_is_still_a_loud_failure() @L145  _Retrying must not turn a real, persistent failure into a silent pass._

### `tests/test_remediation_guardrails` -- `tests/test_remediation_guardrails.py`

_LOC~138 · funcs 7 · classes 7 · methods 4 · lambdas 3 · calls 42 · fan-in 0 · fan-out 1_

- **class _F** @L12
- **class _PR** @L17
- **class _Head** @L21
- **class _Repo** @L25
- test_ordinary_security_dir_change_is_not_blocked() @L41
- test_security_dir_change_with_psk_keyword_is_blocked() @L48
- test_security_dir_change_mentioning_shared_secret_is_blocked() @L55
- test_boundary_path_with_unreadable_patch_fails_closed() @L62
- test_guardrail_block_holds_on_the_same_head() @L69
- test_guardrail_block_clears_when_the_head_moves() @L93
- test_denied_panel_triggers_remediation() @L117

### `tests/test_repo_tools_agentic_fix` -- `tests/test_repo_tools_agentic_fix.py`

_LOC~274 · funcs 16 · classes 3 · methods 1 · lambdas 5 · calls 101 · fan-in 0 · fan-out 3_

- _scratch(name) @L25
- test_repo_tool_sandbox_rejects_path_escape() @L32
- test_agentic_fix_loop_executes_tool_call_round_trip() @L49
- test_agentic_fix_loop_nudges_prose_only_reply_for_json() @L80
- test_agentic_fix_loop_prose_nudge_is_bounded() @L98
- test_tools_disabled_final_reply_keeps_new_file_fixes() @L118  _The forced tools-disabled reply keeps the fixes map; the loop writes no files i…_
- test_fix_loop_instructions_and_nudge_offer_fixes() @L151  _The fix-loop instructions and prose nudge both keep the optional new-file fixes…_
- _load_llm_ns() @L157
- _entry(id_, provider, model, api_key='k', base_url='', rpm=0, enabled=True) @L240
- test_call_llm_requirements_path_does_not_send_tools_when_native_tools_disabled() @L245
- test_call_llm_requirements_path_uses_repo_tools_when_native_tools_enabled() @L260

### `codebase_audit/cli` -- `codebase_audit/cli.py`

_LOC~199 · funcs 10 · classes 0 · methods 0 · lambdas 0 · calls 109 · fan-in 0 · fan-out 1_

- cmd_run(args) @L26
- cmd_test(args) @L39  _Runs the deterministic 0ms boundary test suite._
- cmd_scenarios(args) @L48  _Lists registered attack scenarios._
- cmd_findings(args) @L62  _Lists findings from audit.db._
- cmd_seed(args) @L77  _Seeds the database from bundled data files._
- cmd_export(args) @L83  _Exports the database to bundled JSON data files._
- cmd_sizing(args) @L89  _Displays fleet slice sizing metrics and context headroom rules._
- cmd_mute(args) @L123
- cmd_unmute(args) @L128
- main() @L133

### `feature_allowlist` -- `feature_allowlist.py`

_LOC~295 · funcs 10 · classes 0 · methods 0 · lambdas 0 · calls 45 · fan-in 6 · fan-out 0_

- _path_hit(path, patterns) @L92  _True if path matches any of the glob patterns._
- _added_lines(patch) @L98  _Content lines the diff ADDS (leading '+', excluding the '+++' header)._
- _removed_lines(patch) @L109  _Content lines the diff REMOVES (leading '-', excluding the '---'_
- _is_pure_log_added_line(text) @L127  _True if an added line is blank, a comment, or a single logging call._
- _is_pure_tooltip_line(text) @L148  _True if a changed (added or removed) line only carries tooltip/label_
- _all_docs(files) @L171  _True if there are files and every one of them is a documentation file._
- _all_log_only(files) @L177  _Purely additive logging across EVERY changed file: no deletions_
- _all_tooltip_only(files) @L205  _Only tooltip/label copy changed across EVERY changed file. Both added_
- classify(files, allowlist=None) @L236  _Classify a PR's real changed-file records into at most ONE additive_
- files_from_pr_files(pr_files) @L279  _Normalise an iterable of PyGithub PR file objects (pr.get_files())_

### `fix_outcomes` -- `fix_outcomes.py`

_LOC~169 · funcs 10 · classes 0 · methods 0 · lambdas 0 · calls 64 · fan-in 3 · fan-out 2_

- _file() @L43  _Where the fix attempts are kept (CONFIG_DIR is read at call time so tests can m…_
- enabled() @L48  _True unless the FIX_OUTCOMES_ENABLED setting is off (default on)._
- record(repo, number, attempt, model, result, reasons=(), usd=None, from_feedback=False, note='') @L53  _Append one fix attempt's outcome. Never raises: bookkeeping must not break a fi…_
- _trim(path) @L74  _Keep only the newest _KEEP_LINES lines once the file has more than _MAX_LINES (…_
- _read_records() @L87  _Every parsable record in the file; garbage lines are skipped, a missing file is…_
- _new_row(model) @L105  _An empty per-model roll-up row._
- _usd(rec) @L111  _The record's paid cost as a float; a missing, non-numeric or non-finite value c…_
- _add(row, rec) @L120  _Fold one record into its model's roll-up row; a malformed field is ignored, nev…_
- _finish(row) @L145  _Turn the counts into the rates and rounded totals the page shows._
- summary(days=30) @L157  _Per-model fix results for the last ``days`` days, sorted by model._

### `hub_agent` -- `hub_agent.py`

_LOC~2276 · funcs 15 · classes 4 · methods 51 · lambdas 7 · calls 688 · fan-in 11 · fan-out 8_

- set_log_level(enabled) @L48  _Fallback: set the root logger and every named logger to DEBUG or INFO._
- **class HubNotReadyError** @L61 `(RuntimeError)`
    _A hub request could not be dispatched because the connection was not ready._
- **class _HubLogRelayHandler** @L65 `(logging.Handler)`
    _Captures INFO+ records into a bounded ring buffer for relay to the hub as_
- _hub_unreachable(exc: BaseException) -> bool @L135  _True when the connection failed because the hub never answered._
- **class MessageSigner** @L160
    _HMAC-SHA256 over the canonical JSON of a message (signature excluded)._
- encode_frame(signer, msg: Dict[str, Any]) -> str @L211  _Wire form ``<sig>.<body>`` — body serialized ONCE, sig over those exact_
- split_frame(wire: str) @L220  _Split ``<sig>.<body>`` → (sig, body) on the FIRST '.'; unsigned = ('', body)._
- _normalize_hub_ws_url(url: Optional[str]) -> Optional[str] @L227  _Fill in a pinned HUB_WS_URL's scheme/port/path with sane defaults._
- **class HubAgentClient** @L274
    _Persistent Hub WebSocket agent for AppBuilder._
- start_agent_from_config(config: dict, on_status=None, on_secret=None, on_hub_secret=None, on_connection=None, on_recovery_psk=None) -> Optional[HubAgentClient] @L2245  _Build and start the Hub agent from a AppBuilder config dict._

### `os_updates_ab` -- `os_updates_ab.py`

_LOC~265 · funcs 10 · classes 0 · methods 0 · lambdas 0 · calls 88 · fan-in 4 · fan-out 1_

- handle_command(cmd_type: str, data: Dict[str, Any]) -> Dict[str, Any] @L60  _Handle one hub OS-update command and return the hub-facing result dict._
- _publish_json(path: str, data: Dict[str, Any], *, exclusive: bool=False) -> None @L90  _Publish a complete file, optionally refusing to replace a queued request._
- _remove_private(path: str) -> None @L110  _Remove only our private handoff file, logging a cleanup failure._
- _read_request(path: str) -> tuple[Dict[str, Any], float] @L120  _Read one request and the publication time of that exact opened file._
- _request_expiry(request: Dict[str, Any], modified: float) -> float @L130  _Validate a lease, deriving a bounded deadline for older producers._
- _claim_request(kind: str) -> Optional[str] @L149  _Atomically win a queued file against the consumer or timeout withdrawal._
- _cancel_queued(req_id: str, kind: str='cancel') -> bool @L159  _Withdraw only the matching request; preserve foreign files for diagnosis._
- _delegate(action: str, packages: Optional[List[str]], wait_s: float) -> Dict[str, Any] @L176  _Serialize producer lifetimes, including withdrawal, across threads/processes._
- _delegate_locked(action: str, packages: Optional[List[str]], wait_s: float) -> Dict[str, Any] @L190  _Publish under producer ownership and wait without extending a queued lease._
- run_request() -> None @L237  _Claim once, reject expired work and publish the result before releasing ownersh…_

### `promote_ops` -- `promote_ops.py`

_LOC~324 · funcs 10 · classes 0 · methods 0 · lambdas 0 · calls 63 · fan-in 2 · fan-out 2_

- _route_key(source, target) @L64  _Return the "src->tgt" string used as the key for a route in the state file._
- _as_int(val, default) @L69  _Convert ``val`` to an int, returning ``default`` when it is missing or not nume…_
- dispatch_promote_workflow(token, repo_name, source, target, is_override) @L81  _Dispatch promote.yml in ``repo_name`` for the ``source -> target`` hop._
- due_routes(cfg, last_runs, now) @L128  _Which forward routes are due to be promoted, given the last-run times._
- _state_path() @L156  _Return the path of the JSON file recording when each route last ran._
- load_schedule_state() @L164  _route-key -> aware datetime of last dispatch. Empty on any read problem._
- save_schedule_state(runs) @L188  _Persist {route-key: datetime} atomically as ISO-8601 UTC strings._
- _clean_repo(name) @L204  _Minimal 'owner/name' normaliser for the single-repo schedule scope._
- _resolve_repos(cfg) @L226  _The repo list a scheduled promotion fans out to._
- run_scheduled_promotions(cfg, now=None) @L245  _Dispatch promote.yml for every route whose cadence has elapsed._

### `skills_loader` -- `skills_loader.py`

_LOC~273 · funcs 10 · classes 0 · methods 0 · lambdas 0 · calls 80 · fan-in 8 · fan-out 1_

- _parse_description(body) @L38  _Pull `description:` out of a SKILL.md YAML frontmatter (handles a `>-`_
- load_skills(gh, config, force=False) @L75  _Fetch + cache the skills. Returns {name: {name, description, instructions,_
- _frontmatter_value(body, key) @L143  _One scalar from a markdown file's YAML frontmatter (also nested one level,_
- _load_agents(repo, path) @L162  _{name: entry} for every ``*.agent.md`` under ``path`` in ``repo``._
- matching_agents(text, max_agents=2) @L187  _Names of loaded agents whose ``ab-match`` regex matches ``text`` (an_
- agents_context(text, max_chars=20000) @L204  _Full instructions of the agents matching ``text``, for a fix/build/review_
- get_loaded() @L215  _The last-loaded skills dict (no fetch)._
- skill_files(name) @L221  _The raw {"SKILL.md": ..., "reference.md": ...} for one loaded skill_
- skill_instructions(name, max_chars=40000) @L239  _SKILL.md + reference.md concatenated for one skill, for in-prompt_
- skills_context(max_chars=4000) @L258  _Compact 'project skills — follow these' block for injecting into a fix/build_

### `tests/test_fix_failure_classification` -- `tests/test_fix_failure_classification.py`

_LOC~277 · funcs 16 · classes 1 · methods 1 · lambdas 14 · calls 55 · fan-in 0 · fan-out 4_

- test_classify_no_files_identified_is_underspecified() @L23  _Localization naming no file is underspecified whatever the failure kind:_
- test_classify_merit_failure_on_localized_target_is_complex() @L34  _A fix attempted and failed on merit is complex, not underspecified._
- test_classify_diagnostic_failures_are_underspecified() @L47  _Provider errors and nothing-applicable replies are diagnostic gaps: the_
- test_classify_other_kinds_need_a_localization_signal() @L57  _Malformed-JSON and similar kinds are complex only with a localized_
- test_rotated_requirements_reset_exclusions_and_keep_the_rest() @L73  _Rotation resets exclude_models only; every other requirement — including_
- _load_apply_ai_fix(identify_result, call_llm_stub) @L97  _Extract apply_ai_fix with the localization and LLM edges stubbed (the_
- test_apply_ai_fix_reports_localization_and_survives_the_dead_end(monkeypatch, tmp_path) @L136  _The files_identified signal is written before the LLM call, so a picker_
- test_underspecified_issue_escalates_asking_for_detail(monkeypatch) @L167  _An issue that could not be localized escalates for the missing detail:_
- test_complex_fix_gets_one_rotated_attempt_before_escalating(monkeypatch) @L204  _A review-rejected (well-specified) fix that dead-ends the picker is not_
- test_complex_fix_rotation_runs_even_when_the_gates_would_stop(monkeypatch) @L244  _The granted rotation attempt is not cut short by the normal loop gates:_

### `tests/test_fix_update_receipts` -- `tests/test_fix_update_receipts.py`

_LOC~112 · funcs 12 · classes 0 · methods 0 · lambdas 7 · calls 46 · fan-in 0 · fan-out 2_

- receipts(tmp_path, monkeypatch) @L13  _Keep the request journal and hub status fake entirely private to the test._
- _row(scope, number=1, **extra) @L23  _Construct a valid tracked request without an actual dispatch._
- _write(path, *rows) @L28  _Publish a valid journal snapshot._
- test_empty_completed_and_non_fix_receipts_do_not_hold_update(receipts) @L33  _Old results and unrelated PR panel activity are not running fixes._
- test_unresolved_fix_status_fails_closed(receipts, reply, expected) @L47  _Missing and unknown status never become an idle result._
- test_status_exception_and_disconnected_hub_fail_closed(receipts, monkeypatch) @L55  _Transport failure and no client remain uncertain._
- test_completed_receipts_are_cached_one_per_check(receipts) @L69  _Bound each check and converge without re-querying an already completed turn._
- test_corrupt_journal_raises_instead_of_reporting_idle(receipts) @L85  _The updater must catch this and defer, not restart._
- test_wrapped_unknown_done_reply_never_clears_the_update(receipts) @L93  _The hub's "done" wrapper around dispatch_outcome_unknown is not proof a fix sto…_
- test_legacy_cached_unknown_fix_result_still_defers_the_update(receipts) @L104  _An older build's cached unknown envelope reads as unresolved, so self-update wa…_

### `tests/test_gh_actions_health` -- `tests/test_gh_actions_health.py`

_LOC~104 · funcs 11 · classes 1 · methods 1 · lambdas 2 · calls 36 · fan-in 0 · fan-out 1_

- _reset(monkeypatch) @L14
- _advance(clock, minutes) @L29
- test_healthy_actions_holds_nothing() @L33
- test_status_page_outage_backs_off_and_grows_then_resets(_reset) @L37
- test_zero_job_failures_alone_trigger_backoff() @L56
- test_old_sightings_expire(_reset) @L64
- test_one_stuck_run_polled_repeatedly_is_not_an_outage(_reset) @L71  _A run that can never start (e.g. a workflow YAML error) is seen on every_
- test_a_stuck_run_is_not_recounted_after_the_window(_reset) @L84  _Re-seeing an old stuck run must not pair with one new run to fake an outage._
- test_disabled_never_holds(_reset) @L94
- test_unreachable_status_page_is_not_an_outage(monkeypatch) @L100

### `tests/test_operational_route_workers` -- `tests/test_operational_route_workers.py`

_LOC~332 · funcs 25 · classes 0 · methods 0 · lambdas 14 · calls 169 · fan-in 0 · fan-out 0_

- _load_source(ns, filename, names) @L25  _Bind selected actual functions without importing application startup._
- _case(tmp_path, *, pause=None, error=None) @L32  _Bind the actual endpoints and claim helpers to isolated operation traces._
- _bind_actual_startup(case, configured, callback_status) @L85  _Run actual worker startup/status callbacks with a delayed or immediate fake cli…_
- test_actual_startup_cannot_retain_previous_client_snapshot(tmp_path, configured, callback_status, failure, expected) @L132  _Cover delayed/rapid callbacks, no URL and handled startup failures through real…_
- test_registration_work_runs_off_the_asgi_loop_with_an_unrelated_fix_active(tmp_path) @L164  _Offload every setup effect without globally blocking unrelated issue claims._
- test_diagnostics_io_runs_off_the_asgi_loop(tmp_path) @L186  _Run the actual startup-file and git paths through native FastAPI dispatch._
- test_busy_registration_has_no_setup_effects(tmp_path) @L205  _Refuse the same action before clearing or restarting anything._
- test_existing_handled_startup_status_contract_is_unchanged(tmp_path, startup_status) @L230  _Do not invent a synchronous startup/connection guarantee while moving execution._
- test_registration_keeps_its_claim_through_overlap_and_http_cancellation(tmp_path, cancel_owner) @L257  _Only the live worker can release admission, even after its HTTP task disappears._
- test_unexpected_setup_failure_releases_registration_claim(tmp_path, phase) @L316  _Retain the existing explicit failure response and permit a later fresh attempt._

### `tests/test_remediation_latch_recovery` -- `tests/test_remediation_latch_recovery.py`

_LOC~105 · funcs 7 · classes 3 · methods 4 · lambdas 1 · calls 25 · fan-in 0 · fan-out 1_

- **class _Head** @L28
- **class _PR** @L34
- **class _Repo** @L50
- _run(rec, sha='newhead0000') @L54
- setup_module(_module) @L63
- teardown_module(_module) @L67
- test_legacy_latch_without_a_stored_head_is_cleared() @L71  _THE REGRESSION: no auto_remediate_blocked_head at all (a pre-change_
- test_latch_for_a_different_head_is_cleared() @L80
- test_latch_for_the_current_head_still_holds() @L88  _The latch must still do its job on the commit that actually tripped it,_
- test_latch_holds_when_the_pr_has_no_head_sha() @L97  _With no head to compare against there is no evidence the diff changed,_

### `tests/test_secrets_scan` -- `tests/test_secrets_scan.py`

_LOC~132 · funcs 9 · classes 1 · methods 1 · lambdas 0 · calls 24 · fan-in 0 · fan-out 1_

- **class _F** @L35
    _Minimal stand-in for a PyGithub File (only .filename/.patch are read)._
- test_unquoted_prefixed_credentials_are_caught(line) @L55
- test_fernet_key_is_named_as_an_encryption_key() @L59  _The finding must say it's an encryption key: leaking one means every_
- test_one_secret_line_yields_exactly_one_finding() @L66  _Three rules can match a single .env line; a reviewer must not see the_
- test_existing_signatures_still_fire(line) @L80
- test_ordinary_config_lines_stay_quiet(line) @L102
- test_check_secrets_flags_an_added_env_line() @L108
- test_removed_lines_are_not_flagged() @L116  _Deleting a secret is the fix, not the offence._
- test_the_secret_value_is_never_echoed_in_full() @L122  _Findings are posted as PUBLIC PR comments — re-publishing the secret_
- test_binary_or_patchless_files_are_skipped_not_raised() @L131

### `tests/test_settings_token_and_repo_suggest` -- `tests/test_settings_token_and_repo_suggest.py`

_LOC~344 · funcs 12 · classes 0 · methods 0 · lambdas 0 · calls 124 · fan-in 0 · fan-out 0_

- _check(label, cond) @L30
- _read(path) @L35
- _find_function(table, name) @L40  _Depth-first lookup of a nested function symtable by name._
- _extract_block(src, start_anchor, end_anchor) @L51  _Return the source between two unique anchors, asserting uniqueness so_
- case_repo_suggest_binds_helper() @L66
- case_template_hides_token() @L102
- case_blank_token_preserved() @L162
- case_render_context_excludes_token() @L217
- case_token_state_flags() @L283
- main() @L324

### `tests/test_submission_routes` -- `tests/test_submission_routes.py`

_LOC~324 · funcs 11 · classes 0 · methods 0 · lambdas 12 · calls 153 · fan-in 0 · fan-out 3_

- client(tmp_path, monkeypatch) @L20  _Create an isolated app with explicit test-only session handling._
- test_admin_only_key_lifecycle_and_submitter_scope(client) @L41  _A submission key cannot manage keys or access other submissions._
- test_unmanaged_and_non_dev_repositories_are_rejected(client) @L88  _Reject unmanaged repositories and any non-dev target._
- test_retry_survives_dev_moving_and_scope_checked_before_lookup(client, monkeypatch) @L113  _Existing retries do not need a live dev lookup, and out-of-scope repos cannot p…_
- test_dev_head_is_limited_to_the_keys_repository(client, monkeypatch) @L131  _Submitters can discover dev only within their key's managed scope._
- test_submission_reports_own_last_observed_merge_state(client, monkeypatch) @L149  _Only the key owner can read the cached outcome of its own PR._
- test_submission_ui_javascript_parses() @L186  _Keep the inline settings handler syntactically valid._
- test_submission_ui_generates_key_without_sending_plaintext() @L196  _The browser registers only a verifier and retains the locally generated key._
- test_submission_ui_rejects_with_inline_confirmation_and_feedback() @L244  _Rejection requires a second click, handles errors, and does not double-submit._
- test_real_app_session_boundary(tmp_path, monkeypatch) @L301  _The actual middleware protects admin routes while keys access only intake._

### `review_progress` -- `review_progress.py`

_LOC~115 · funcs 9 · classes 0 · methods 0 · lambdas 0 · calls 26 · fan-in 6 · fan-out 0_

- _knob(cfg, key, default, cast, lo, hi=None) @L24  _``cfg[key]`` cast and clamped to lo..hi; ``default`` when missing or malformed._
- stall_limit(cfg=None) @L33  _Heads in a row without progress that count as thrash (0 turns the stop off)._
- min_gain(cfg=None) @L38  _Lowest-confidence gain over the best that counts as progress, 0..0.5._
- rework_limit(cfg=None) @L43  _Consolidated reworks allowed before a thrashing change goes to a human,_
- fail_limit(cfg=None) @L50  _Consecutive failed fix attempts (a fix that never reached a push: rejected_
- rework_defer_hours(cfg=None) @L59  _Hours a consolidated rework may wait for a model that is cooling down,_
- made_progress(score, best, gain_needed=MIN_GAIN) @L70  _True when ``score`` beats ``best`` by the progress rule (module docstring)._
- upsert(rounds, key, entry, keep=None) @L84  _``rounds`` with ``entry`` replacing the round whose ``key`` matches, else_
- rework_rounds(rec, head_sha) @L97  _The rounds a consolidated rework works from, oldest first: the PR_

### `submission_publish` -- `submission_publish.py`

_LOC~192 · funcs 8 · classes 1 · methods 1 · lambdas 0 · calls 94 · fan-in 2 · fan-out 4_

- **class PublicationError** @L19 `(Exception)`
    _A submission cannot be published; uncertain writes must not be replayed._
- _clone_url(repo) @L28  _Allow credentials only to GitHub's HTTPS URL for the resolved repository._
- _git(command, git_dir, env, *, patch=None, timeout=60, failure_status='publication_failed') @L39  _Run Git without a shell or repository checkout; never log its output._
- _git_environment(directory, token, identity) @L54  _Isolate Git configuration and provide credentials only to its child process._
- _prepare_commit(directory, url, token, identity, claim) @L70  _Apply the patch to an index only, without checking out or running code._
- _pr_body(claim, summary) @L91  _Render the fleet template without trusting submitted Markdown as metadata._
- _review_configured(config, repository) @L105  _Require the ordinary PR reviewer and both panels for a monitored repo._
- publish(store, claim) @L114  _Open one dev PR through AB's GitHub identity; never run submitted code._
- process_one(store) @L176  _Publish one eligible submission and persist its result._

### `tests/test_ai_fix_ci_repair` -- `tests/test_ai_fix_ci_repair.py`

_LOC~139 · funcs 9 · classes 1 · methods 2 · lambdas 4 · calls 31 · fan-in 0 · fan-out 4_

- **class _PR** @L27
    _An open PR on the given head branch._
- run(monkeypatch) @L41  _maybe_auto_remediate on one record; returns (pushed?, reason, repairs, ci_reads…_
- test_red_build_on_approved_fix_pr_is_recorded_not_dispatched(run) @L62  _Both panels approve this head, CI fails: the failure is recorded, no coder runs._
- test_no_repair_unless_ci_actually_failed(run, ci) @L76  _Green, pending, infra and unknown CI never trigger a CI-driven fix._
- test_only_appbuilder_fix_prs(run, ref) @L83  _Feature, human and promotion PRs keep the existing hold-for-a-person policy._
- test_existing_containment_still_applies(run, change) @L109  _Every gate that stops a panel-driven fix also stops a CI-driven one._
- test_kill_switch_stops_it(run) @L115  _pr_auto_remediate_enabled=false: nothing runs, CI is not even read._
- test_ready_check_is_pure_and_explains_itself() @L121  _ai_fix_ci_repair_ready names why it refuses._
- test_ci_readiness_and_should_remediate_share_one_hold_list(hold) @L133  _A mixed record (one panel Deny, one held) is held by both triggers alike._

### `tests/test_branch_policy_settings` -- `tests/test_branch_policy_settings.py`

_LOC~102 · funcs 9 · classes 0 · methods 0 · lambdas 0 · calls 29 · fan-in 0 · fan-out 1_

- _save(**overrides) @L24  _Submit the settings form and return the config that was persisted._
- test_protected_branches_persist_as_a_list() @L50
- test_auto_prefixes_persist_as_a_list() @L55
- test_checked_box_enables_cleanup() @L60
- test_unchecked_box_disables_cleanup() @L64  _An unchecked checkbox is omitted by the browser, not sent as "off"._
- test_saved_config_actually_governs_deletion() @L69  _The whole point: what the form saves is what the policy enforces._
- test_disabling_cleanup_protects_even_auto_branches() @L85
- test_saved_config_governs_force_push() @L90  _The same config must also stop fix_engine force-pushing a shared branch._
- test_blank_fields_fall_back_to_safe_defaults() @L97  _A user who clears the boxes must not thereby unprotect dev/qa._

### `tests/test_desc_fix_budget_persists` -- `tests/test_desc_fix_budget_persists.py`

_LOC~103 · funcs 8 · classes 1 · methods 5 · lambdas 1 · calls 33 · fan-in 0 · fan-out 0_

- _extract(path, funcs) @L20
- **class _DummyLogger** @L27
- pr_env() @L36
- test_desc_fixes_survives_a_re_review(pr_env) @L53
- test_budget_binds_after_the_cap_is_reached(pr_env) @L61  _The actual livelock: the count must reach the ceiling and stay there._
- test_a_new_head_gets_a_fresh_budget(pr_env) @L75
- test_stale_head_entries_are_pruned(pr_env) @L83  _The persisted map must not grow one entry per commit._
- test_desc_fixes_is_always_a_dict(pr_env) @L92
- test_corrupt_desc_fixes_does_not_raise(pr_env) @L98

### `tests/test_feature_publication_recovery` -- `tests/test_feature_publication_recovery.py`

_LOC~426 · funcs 9 · classes 12 · methods 20 · lambdas 30 · calls 134 · fan-in 0 · fan-out 4_

- **class _FakeCommit** @L31
- **class _FakeBranch** @L37
- **class _FakePR** @L43
- **class _FakeIssue** @L64
- **class _FakeRepo** @L81
- test_two_cycle_recovery_of_published_feature_pr(monkeypatch, tmp_path) @L122  _Cycle 1 builds and publishes PR, but _mark_built hits ProcessedStoreError._
- test_two_cycle_recovery_of_branch_only_publication(monkeypatch, tmp_path) @L256  _Cycle 1 pushes a branch, but PR creation fails and _mark_failed hits ProcessedS…_
- test_two_cycle_recovery_of_merged_and_closed_prs(monkeypatch) @L316  _If an open PR was merged or closed before the next cycle reconciles it,_
- test_recovery_resilient_to_storage_error_in_cycle_2(monkeypatch) @L375  _If storage is still failing with ProcessedStoreError during Cycle 2 recovery,_

### `tests/test_feature_settings_roundtrip` -- `tests/test_feature_settings_roundtrip.py`

_LOC~301 · funcs 13 · classes 5 · methods 6 · lambdas 1 · calls 134 · fan-in 0 · fan-out 1_

- _load_ns(env_path=None) @L36
- **class _FakeFormData** @L120 `(dict)`
    _Mimics Starlette's FormData well enough for save_settings: dict(form_data)_
- **class _FakeRequest** @L132
- _check(label, cond) @L141
- _run(coro) @L146
- _base_pairs(**overrides) @L153
- test_local_repo_tools_settings_roundtrip(tmp_path) @L172  _The checkbox is reversible and an older form cannot erase its value._
- test_human_override_setting_roundtrip_and_old_form(tmp_path) @L186  _The override is opt-in and old settings forms do not erase it._
- main() @L199

### `tests/test_install_root_helpers` -- `tests/test_install_root_helpers.py`

_LOC~125 · funcs 9 · classes 0 · methods 0 · lambdas 0 · calls 39 · fan-in 0 · fan-out 0_

- _helper(name) @L18  _The body of the heredoc that install.sh writes to /usr/local/bin/<name>._
- _fake_bin(tmp_path, log, names) @L25  _A directory of fake commands that log their argv and succeed._
- _run(script, args, path_dir, **extra_env) @L37  _Run a helper script with bash and the fake bin dir first on PATH._
- _sandbox(tmp_path) @L44  _ab-sandbox with /opt/ab replaced by a temp root; returns (script, root, log, bi…_
- test_sandbox_mounts_a_directory_under_the_root(tmp_path) @L53  _The normal call runs docker with the resolved checkout mounted at /app._
- test_sandbox_refuses_escaping_cwd_and_option_image(tmp_path) @L67  _'..', a symlink out of the root, the root itself, a ':' path and an_
- _ollama(tmp_path) @L89  _ab-ollama-setup with its override dir moved to a temp dir._
- test_ollama_setup_writes_override_for_valid_args(tmp_path) @L98  _Numeric counts and a host:port bind address are written as given._
- test_ollama_setup_refuses_injected_args(tmp_path) @L108  _A newline, quote or non-number in any argument is refused before any_

### `tests/test_marker_comment_trust` -- `tests/test_marker_comment_trust.py`

_LOC~111 · funcs 7 · classes 2 · methods 5 · lambdas 2 · calls 56 · fan-in 0 · fan-out 6_

- **class Comment** @L26
    _A PyGithub-shaped issue comment._
- **class PR** @L37
    _A PyGithub-shaped PR or issue holding comments._
- test_trust_reads_all_three_comment_shapes() @L53
- test_a_strangers_later_review_copy_is_not_read_as_abs_review() @L65
- test_find_marker_comment_skips_a_strangers_earlier_copy() @L75
- test_recurrence_ignores_a_strangers_marker_comment() @L81
- test_local_review_seats_ignore_a_newer_strangers_comment(monkeypatch) @L89
- test_a_strangers_marker_does_not_stop_abs_boundary_comment() @L98
- test_prior_fix_commit_comes_only_from_trusted_comments() @L104

### `tests/test_pr_review_ref_backfill` -- `tests/test_pr_review_ref_backfill.py`

_LOC~189 · funcs 5 · classes 5 · methods 9 · lambdas 0 · calls 98 · fan-in 0 · fan-out 0_

- **class _FakeRef** @L17
- **class _FakePR** @L22
- **class _FakeRepo** @L28
- **class _FakeGH** @L40
- **class _Logger** @L49
- _load(state, updates) @L60  _Extract the backfill function + its constant against injected fakes._
- _check(label, cond) @L89
- _rec(repo, number, **extra) @L94
- main() @L100

### `tests/test_remediation_fail_loop` -- `tests/test_remediation_fail_loop.py`

_LOC~92 · funcs 8 · classes 3 · methods 3 · lambdas 0 · calls 18 · fan-in 0 · fan-out 2_

- **class _PR** @L13
- **class _Repo** @L34
- _run(rec, ok=False, msg='Fix rejected by the pre-push review', config=None) @L38  _Drive auto_remediate_pr once with a fix_fn that fails (or succeeds)._
- test_second_failure_in_a_row_parks_the_pr_for_a_cli_session() @L57
- test_first_failure_only_counts() @L65
- test_limit_zero_turns_the_guard_off() @L72
- test_a_landed_fix_resets_the_streak() @L77
- test_parked_pr_is_not_remediated_again() @L82
- test_fail_limit_is_clamped(raw, expected) @L89

### `tests/test_reviewer_confidence_contract` -- `tests/test_reviewer_confidence_contract.py`

_LOC~94 · funcs 9 · classes 0 · methods 0 · lambdas 0 · calls 18 · fan-in 0 · fan-out 0_

- prompt_text() @L31  _The reviewer prompt as the MODEL sees it._
- test_the_original_reject_side_rule_survives(prompt_text) @L49
- test_approve_below_threshold_is_forbidden(prompt_text) @L53  _The missing half of the contract._
- test_confidence_is_defined_as_safe_to_merge(prompt_text) @L58
- test_non_blocking_caveats_must_not_depress_the_score(prompt_text) @L62  _Pins the exact vocabulary the held reviews used on themselves._
- test_a_real_blocking_doubt_must_still_reject(prompt_text) @L69  _The rule must not read as 'always score high' -- genuine doubt still_
- test_threshold_is_not_lowered_anywhere(prompt_text) @L76  _Standing constraint: 0.90 is the bar. This change is about what the_
- test_automerge_threshold_constant_is_still_090() @L85  _Belt-and-braces: the gate itself, not just the prompt._
- test_unlikely_fail_safe_corner_cases_are_follow_ups_not_blockers(prompt_text) @L91  _Both panels use reviewer_prompt: it carries the rule 1.9 blocking criteria._

### `tests/test_script_selftests` -- `tests/test_script_selftests.py`

_LOC~184 · funcs 9 · classes 0 · methods 0 · lambdas 0 · calls 41 · fan-in 0 · fan-out 0_

- _is_main_guard(node) @L46  _True for a top-level ``if __name__ == "__main__":`` statement._
- _is_script_selftest(path) @L60  _A file that does work when run as a script: it has a top-level_
- _discover() @L75  _Names of the test files to run as scripts. Never this module: given a_
- test_script_selftests_are_discovered() @L86  _Guards the discovery itself._
- test_any_file_with_a_main_block_is_run_as_a_script(tmp_path, src, runs) @L114  _Files are picked by their top-level ``__main__`` block, whatever the_
- test_script_selftest(script) @L123
- _discover_shell_selftests() @L142  _The same invisibility problem, in the shell scripts under .github/._
- test_shell_selftests_are_discovered() @L161
- test_shell_selftest(script) @L169

### `tests/test_stage_models` -- `tests/test_stage_models.py`

_LOC~74 · funcs 9 · classes 0 · methods 0 · lambdas 8 · calls 32 · fan-in 0 · fan-out 4_

- _cands(*models) @L6
- test_diagnostic_marker_detection() @L10
- test_patterns_default_override_and_blank(monkeypatch) @L15
- test_exclusions_keep_only_matching_models(monkeypatch) @L22
- test_exclusions_never_empty_the_pool(monkeypatch) @L34
- test_settings_rows_and_save_clear_default() @L39
- test_used_up_stage_falls_back_to_the_given_floor(monkeypatch) @L47
- test_a_model_tried_by_name_is_used_up(monkeypatch) @L58
- test_ladder_lists_local_models_before_cloud(monkeypatch) @L66

### `tests/test_submission_review` -- `tests/test_submission_review.py`

_LOC~162 · funcs 12 · classes 0 · methods 0 · lambdas 9 · calls 79 · fan-in 0 · fan-out 4_

- queued(tmp_path, monkeypatch) @L31  _Create an enabled, authorized quarantined submission._
- test_private_preliminary_review_never_executes_patch(queued, monkeypatch) @L47  _Both local roles review the exact patch; approval never publishes it._
- test_disabled_and_stale_dev_never_dispatch_review(queued, monkeypatch) @L68  _The off switch and changed dev head hold work before model dispatch._
- test_review_deferral_retries_but_unknown_dispatch_does_not(queued, monkeypatch) @L81  _Capacity waits are retryable, but ambiguous dispatches must not replay._
- test_completed_seat_is_not_replayed_when_next_seat_waits(queued, monkeypatch) @L99  _Persist completed local votes before deferring the next seat._
- test_invalid_reviewer_verdict_does_not_complete(queued, monkeypatch) @L122  _Malformed or contradictory model output cannot become a completed review._
- test_rejection_fences_inflight_review(queued, monkeypatch) @L132  _A rejected patch cannot receive a stale review result._
- test_interrupted_and_stale_attempts_are_held(queued) @L148  _Restart holds uncertain work and fences its old result._
- test_invalid_or_binary_patch_never_reaches_a_model() @L157  _Only parseable, text-only Git patches are eligible for preliminary review._

### `tests/test_tier1_merge_deadlock` -- `tests/test_tier1_merge_deadlock.py`

_LOC~124 · funcs 9 · classes 0 · methods 0 · lambdas 0 · calls 29 · fan-in 0 · fan-out 1_

- _approved_with_findings(**extra) @L37
- test_approved_pr_with_tier1_errors_is_still_remediated() @L47  _The exact lm#1058 state: unanimous Approve, confidence over the merge_
- test_approved_pr_with_only_tier1_warnings_is_still_remediated() @L56  _pr_review holds on errors OR warnings, so warnings alone deadlock too._
- test_tier1_reason_is_reported_not_merely_a_true_verdict() @L64  _Returning True for the wrong reason picks the wrong remediation tier and_
- test_clean_approved_pr_above_the_merge_bar_is_still_left_alone() @L73  _The guard must not become "always remediate". With no findings, a_
- test_findings_clearing_releases_the_pr_to_merge() @L83  _Termination: remediation must stop once the findings are gone, or the_
- test_findings_with_non_approve_verdict_keeps_the_full_target_floor() @L91  _A DENY that also carries findings is the most severe state there is; the_
- test_findings_with_dissent_keeps_the_half_target_floor() @L102
- test_no_state_is_both_unmergeable_and_unremediable() @L109  _The invariant the deadlock violated, checked across the whole grid:_

### `dedup` -- `dedup.py`

_LOC~200 · funcs 8 · classes 0 · methods 0 · lambdas 0 · calls 54 · fan-in 3 · fan-out 0_

- strip_boilerplate(text) @L75  _Remove the template wrapper + emoji common to every automated issue._
- _apply_aliases(token_text) @L90  _Map module-alias tokens to their canonical form, preserving order._
- _normalize_for_dedup(text) @L96  _Normalize text for duplicate comparison._
- _token_set(text) @L127  _Return the set of normalised words in text._
- _jaccard(a, b) @L133  _Return the Jaccard similarity (shared / total distinct items) of two sets, 0.0 …_
- _body_containment_match(new_body, ex_body) @L142  _True when one normalized body fully contains the other — the strongest_
- _body_signal_match(new_body, ex_body) @L159  _True when there is a BODY-level duplicate signal — containment OR high_
- _is_duplicate_match(new_title, new_body, ex_title, ex_body) @L175  _Returns True if a new error matches an existing issue, using normalized +_

### `gh_actions_health` -- `gh_actions_health.py`

_LOC~215 · funcs 8 · classes 0 · methods 0 · lambdas 0 · calls 57 · fan-in 6 · fan-out 0_

- _cfg(config, key) @L55  _Read one setting, falling back to the default._
- _status_page_down() @L62  _Return (down, text) from githubstatus.com, cached for a short time._
- note_infra_failure(repo_name, run_ids) @L89  _Record zero-job failed workflow runs, counting each (repo, run id) once._
- _symptom_down() @L109  _True when enough distinct zero-job failed runs were first seen recently._
- outage(config=None) @L118  _Return (in_backoff, reason)._
- snapshot() @L157  _Current backoff state for the dashboard / diagnostics._
- infra_failed_runs(repo_name, head_sha, token, timeout=10.0) @L166  _Return the ids of workflow runs on ``head_sha`` that failed without any job._
- rerun_infra_failed(repo_name, head_sha, token, timeout=10.0) @L198  _Re-run every zero-job failed run on ``head_sha``; return how many were restarte…_

### `llm_perf` -- `llm_perf.py`

_LOC~148 · funcs 8 · classes 0 · methods 0 · lambdas 0 · calls 40 · fan-in 3 · fan-out 0_

- _key_str(key) @L22  _ModelKey (provider, base_url, model) 3-tuple -> a JSON-object-safe string._
- _key_from_str(s) @L29  _Inverse of _key_str: parse "provider|base_url|model" back to a tuple, or None i…_
- new_store() @L38  _Return a new, empty performance store._
- record(store, key, latency_ms_wire, tps=None, source='api', error=False, now=None) @L43  _Appends one observation for `key`. `latency_ms_wire` is the successful-_
- _median(values) @L64  _Middle value of a list (upper middle for even lengths), or None if empty._
- snapshot(store, now=None, max_age_s=PERF_MAX_AGE_S) @L74  _{ModelKey: {"n": int, "tps": float|None, "latency_ms": float|None}} —_
- load(path) @L90  _Reads the v2 JSON store. Any other shape (missing/mismatched version,_
- save(path, store) @L129  _Atomic write (tmp + os.replace) so a crash mid-write never corrupts_

### `pr_template` -- `pr_template.py`

_LOC~203 · funcs 8 · classes 0 · methods 0 · lambdas 1 · calls 39 · fan-in 6 · fan-out 0_

- _visible(text) @L71  _``text`` as a reader sees it on GitHub, without its HTML comments._
- heading(name) @L77  _The exact heading line the template uses for ``name``._
- render(intent=None, solution=None, guardrails=None, verification=None) @L85  _Render a PR body in template order._
- _section_pattern(name) @L105  _Return a compiled regex that matches the heading line for section ``name``._
- extract(body, name) @L115  _Return the text under section ``name``, or "" when absent/empty._
- has_template(body) @L145  _True when the body carries at least the intent and solution headings._
- stated_intent(body) @L153  _The PR's own statement of intent._
- from_issue(number, title, body, url=None) @L176  _Build an intent section from the issue a fix PR was opened for._

### `tests/test_config_store_persistence_restart` -- `tests/test_config_store_persistence_restart.py`

_LOC~136 · funcs 7 · classes 1 · methods 4 · lambdas 0 · calls 37 · fan-in 0 · fan-out 0_

- **class _FakeLogger** @L18
    _Minimal logger that captures messages for assertion._
- _make_store(tmp_path) @L35  _Create a fresh store namespace with all persistent paths under tmp_path._
- test_config_persists_across_restart(tmp_path) @L49  _Config saved in one 'process' is fully available after a restart._
- test_processed_history_persists_across_restart(tmp_path) @L67  _Processed-issue history saved in one 'process' survives a restart._
- test_pr_reviews_persist_across_restart(tmp_path) @L82  _PR review data saved in one 'process' survives a restart._
- test_update_state_persists_across_restart(tmp_path) @L96  _Update-recovery state saved in one 'process' survives a restart._
- test_config_survives_multiple_sequential_restarts(tmp_path) @L110  _Config written across multiple simulated restarts accumulates correctly._
- test_empty_config_after_fresh_start(tmp_path) @L129  _A fresh start with no files on disk returns defaults, not errors._

### `tests/test_issue_reopen_propagation` -- `tests/test_issue_reopen_propagation.py`

_LOC~123 · funcs 8 · classes 0 · methods 0 · lambdas 8 · calls 50 · fan-in 0 · fan-out 2_

- recurrence(monkeypatch) @L15  _Keep actual issue creation and caller logic while faking external services._
- _escalate(recurrence) @L37  _Call the production tier-2 helper with an actual recurring issue._
- heartbeat(monkeypatch, recurrence) @L45  _Present one gave-up spoke with a warmed-up telemetry pipeline._
- test_failed_reopen_escalation_is_failure_then_successful_retry(monkeypatch, recurrence) @L60  _The real helper must not translate a failed reopen into a successful no-op._
- test_escalation_cooldown_remains_successful_noop(monkeypatch, recurrence) @L74  _A deliberate cooldown keeps its established handled/no-op contract._
- test_escalation_comment_failure_keeps_confirmed_reopen(monkeypatch, recurrence) @L82  _An optional comment failure is not a reopen failure at the escalation boundary._
- test_heartbeat_failed_reopen_is_not_latched_and_retries_once(monkeypatch, caplog, recurrence, heartbeat) @L91  _Failure must not permanently suppress the next heartbeat escalation attempt._
- test_heartbeat_cooldown_stays_latched_without_claiming_issue(monkeypatch, caplog, recurrence, heartbeat) @L113  _Benign suppression remains once per down-period but never counts a filed issue._

### `tests/test_llm_proxy_routing` -- `tests/test_llm_proxy_routing.py`

_LOC~145 · funcs 9 · classes 1 · methods 1 · lambdas 4 · calls 40 · fan-in 0 · fan-out 0_

- _load(names, extra_ns=None) @L34  _Exec the named llm_proxy functions with a capturing LlmRequirements stub._
- test_build_requirements_applies_routing_knobs_and_excludes_claude_cli() @L64
- test_build_requirements_defaults_when_knobs_absent() @L75
- test_clamp_caps_min_ctx_at_the_fleets_largest_window() @L84
- test_clamp_ignores_disabled_and_non_local_entries_under_restrict() @L94
- test_clamp_pin_selects_only_the_pinned_entry() @L107
- _stub_chat_and_github(monkeypatch, seen) @L121
- test_run_agentic_requirements_exclude_claude_cli(monkeypatch) @L135

### `tests/test_nvidia_provider` -- `tests/test_nvidia_provider.py`

_LOC~288 · funcs 9 · classes 3 · methods 5 · lambdas 15 · calls 71 · fan-in 0 · fan-out 2_

- _extract_from_file(rel_path, func_names=(), assign_names=()) @L10  _Extract top-level functions and assignments by AST from a repo module._
- _load_llm_client_helpers() @L28  _Load NVIDIA-relevant helpers from llm_client.py without importing FastAPI._
- _load_workers_helpers(fake_requests) @L87  _Load _probe_endpoint_online and _fetch_models_for_provider from workers.py._
- test_call_provider_nvidia_uses_isolated_breaker_and_forwards_args() @L126  __call_provider('nvidia', ...) uses NVIDIA_BASE_URL and isolated breaker key._
- test_credit_exhaustion_and_nokey_parity() @L155  _NVIDIA credit-exhaustion signals and nokey parity match expectations._
- test_workers_probe_online_and_fetch_models_nvidia() @L170  _workers.py probes NVIDIA /models and lists vendor-prefixed model IDs._
- test_model_registry_and_migration_nvidia() @L231  _model_registry resolves NVIDIA NIM models and upgrade_nvidia_model_rules migrat…_
- test_settings_template_registers_nvidia() @L278  _templates/index.html includes nvidia in all provider lists, dropdowns, and RPM …_

### `tests/test_promotion_confidence_bypass` -- `tests/test_promotion_confidence_bypass.py`

_LOC~371 · funcs 8 · classes 0 · methods 0 · lambdas 0 · calls 249 · fan-in 0 · fan-out 4_

- _src(name) @L43  _Read a sibling module's source. Absolute, not cwd-relative: this file is_
- _load_ns() @L51
- _check(label, cond) @L68
- _config(**overrides) @L73
- _rec(**overrides) @L88  _The lm#1070 record, verbatim in shape: panel 2 a hair under the bar,_
- _meta(**overrides) @L104
- main() @L111
- test_promotion_confidence_bypass() @L360  _pytest entry point. CI runs `pytest -q .` (see .github/workflows/ci.yml),_

### `tests/test_recurrence_comment` -- `tests/test_recurrence_comment.py`

_LOC~166 · funcs 8 · classes 2 · methods 6 · lambdas 8 · calls 53 · fan-in 0 · fan-out 2_

- **class Comment** @L17
- **class Issue** @L27
- test_redact_identity_masks_ids_but_keeps_log_numbers() @L45
- test_repeats_edit_one_comment_and_count_the_old_ones() @L59
- test_open_duplicate_updates_the_comment_redacts_and_stamps_the_record(monkeypatch) @L74
- test_closed_duplicate_comment_failure_keeps_successful_reopen(monkeypatch, caplog) @L92  _Optional comment failure does not invalidate a confirmed reopen._
- test_closed_duplicate_edit_succeeds_retry_restores(monkeypatch, caplog) @L116  _A failed reopen is not reported as success and remains retryable._
- test_happy_closed_duplicate_opens_issue_and_posts_comment(monkeypatch) @L153  _A confirmed reopen returns the issue and adds one recurrence comment._

### `tests/test_webui_render_escaping` -- `tests/test_webui_render_escaping.py`

_LOC~155 · funcs 8 · classes 0 · methods 0 · lambdas 0 · calls 27 · fan-in 0 · fan-out 0_

- _source() @L70  _The named top-level functions from index.html, without the rest of its script._
- _render(call, replies=None, fail=None, tps=None) @L85  _Run one render function with canned API replies; returns its innerHTML and hand…_
- _assert_inert(html) @L94  _No hostile tag or quote break-out survived into any rendered fragment._
- test_diagnostics_escapes_every_server_field() @L102  _Providers, certs, chain, EKU, SANs, restart log and the process table are text,…_
- test_diagnostics_error_and_missing_cert_path_are_escaped() @L126  _The catch-all error line and a missing cert's path are rendered as text._
- test_ollama_model_delete_gets_the_exact_name_without_an_inline_handler() @L135  _A model name with quotes cannot break out of an onclick; the click passes it ve…_
- test_user_remove_gets_the_exact_username_without_an_inline_handler() @L143  _An SSO username with quotes cannot break out of an onclick; the click passes it…_
- test_promote_repo_options_escape_repo_names() @L151  _Repo names from config land in option values and labels as text._

### `lint_python` -- `lint_python.py`

_LOC~267 · funcs 7 · classes 0 · methods 0 · lambdas 0 · calls 49 · fan-in 4 · fan-out 0_

- _fetch_full_content(repo, path, ref) @L43  _Full post-patch content of one file at the PR head SHA, or None if it_
- _ruff_executable() @L64  _Locate the ruff binary._
- _run_ruff(source, filename_hint) @L84  _Run ruff on one file's content in isolation (no repo config picked up,_
- _run_ruff_checked(source, filename_hint) @L132  _Like :func:`_run_ruff`, but also reports whether ruff ACTUALLY RAN._
- check_undefined_names_verified(repo, files, head_sha) @L191  _:func:`check_undefined_names`, plus the list of files ruff actually cleared._
- format_undefined_name_context(verified_paths) @L232  _Render the ruff result as reviewer context, or "" when nothing was verified._
- check_undefined_names(repo, files, head_sha) @L260  _Deterministic Tier-1 pass: for every changed .py file in this PR,_

### `tests/test_active_tasks_elapsed_and_pr_steps` -- `tests/test_active_tasks_elapsed_and_pr_steps.py`

_LOC~173 · funcs 6 · classes 1 · methods 1 · lambdas 2 · calls 73 · fan-in 0 · fan-out 0_

- **class _NoLog** @L31
- _extract(path, names, ns) @L36
- _check(label, cond) @L47
- _app_state_ns() @L52
- _routes_ns(state) @L63
- main() @L74
- test_active_tasks_elapsed_and_pr_steps() @L164  _pytest entry point (CI runs `pytest -q .`)._

### `tests/test_backmerge_covers_promotions` -- `tests/test_backmerge_covers_promotions.py`

_LOC~134 · funcs 7 · classes 0 · methods 0 · lambdas 0 · calls 43 · fan-in 0 · fan-out 0_

- promote_routes() @L48  _The (source, target) promotion edges declared in routes.py._
- backmerge_edges() @L63  _The (source, target) edges in backmerge.yml's job matrix._
- test_every_promotion_has_a_return_edge() @L77  _The invariant itself._
- test_back_merge_edges_are_not_self_loops() @L95  _A source==target entry would make the job a no-op that still reports_
- test_promotion_routes_are_not_self_loops() @L102
- test_the_docs_still_explain_why_flag_off_is_safe() @L107  _The flag-off configuration is only defensible alongside this reasoning._
- _main() @L119

### `tests/test_dedup_dismissed_rolling_window` -- `tests/test_dedup_dismissed_rolling_window.py`

_LOC~162 · funcs 5 · classes 5 · methods 7 · lambdas 4 · calls 47 · fan-in 0 · fan-out 0_

- _load_fn() @L28
- **class _Label** @L62
- **class _Issue** @L67
- **class _Repo** @L78
- **class _GhCurrent** @L86
- _check(label, cond) @L94
- main() @L99

### `tests/test_dedup_llm_adjudication` -- `tests/test_dedup_llm_adjudication.py`

_LOC~184 · funcs 7 · classes 5 · methods 7 · lambdas 10 · calls 68 · fan-in 0 · fan-out 0_

- _load_ns(call_llm_stub) @L31
- **class _Label** @L65
- **class _Issue** @L70
- **class _Repo** @L81
- **class _GhCurrent** @L89
- _check(label, cond) @L97
- main() @L102

### `tests/test_github_state_sync` -- `tests/test_github_state_sync.py`

_LOC~88 · funcs 5 · classes 2 · methods 4 · lambdas 0 · calls 31 · fan-in 0 · fan-out 2_

- **class Repo** @L13
- **class Gh** @L23
- _issue(state, *labels) @L33
- _run(monkeypatch, processed, gh, **kw) @L37
- test_closed_gone_and_ops_alert_issues_leave_the_failed_buckets(monkeypatch) @L43
- test_lookups_are_bounded_and_rotate_oldest_first(monkeypatch) @L69
- test_sync_updates_the_cycles_shared_store(monkeypatch) @L82

### `tests/test_hub_agent_help_ask_requirements` -- `tests/test_hub_agent_help_ask_requirements.py`

_LOC~161 · funcs 7 · classes 3 · methods 5 · lambdas 3 · calls 41 · fan-in 0 · fan-out 1_

- **class _NoLog** @L28
- _load_handle_message() @L33
- **class _FakeWs** @L57
- **class _FakeSelf** @L65
- _check(label, cond) @L75
- _run_help_ask(handle_message, call_llm_stub, tools, chat_pin='') @L80
- main() @L104

### `tests/test_landed_fix_precheck` -- `tests/test_landed_fix_precheck.py`

_LOC~283 · funcs 6 · classes 3 · methods 10 · lambdas 0 · calls 147 · fan-in 0 · fan-out 0_

- **class _Logger** @L38
- _load() @L49
- **class _Repo** @L66
    _The slice of GitPython's Repo that the pre-check actually uses._
- _mkrepo(tmp) @L84
- _check(label, cond) @L95
- main() @L100
- test_landed_fix_precheck() @L277

### `tests/test_lm_pool_provider` -- `tests/test_lm_pool_provider.py`

_LOC~139 · funcs 10 · classes 1 · methods 1 · lambdas 3 · calls 34 · fan-in 0 · fan-out 4_

- test_lm_pool_is_a_keyless_local_free_provider() @L8
- test_call_provider_sends_the_task_as_model_and_raises_on_a_miss(monkeypatch) @L20
- test_hub_exception_is_unknown_not_a_retryable_provider_failure(monkeypatch) @L38
- test_request_lm_pool_with_tools_sends_a_chat_job(monkeypatch) @L48  _Tools switch the job to chat format: normalized messages + OpenAI-shaped_
- test_lm_chat_messages_normalizes_internal_shapes() @L79  _None/dict content, nested and flat tool calls, and tool results are_
- test_lm_hub_request_chat_payload_shape(monkeypatch) @L102  _The chat kwarg builds {"task", "format": "chat", "chat"} and the_
- test_upgrade_lm_pool_chat_support_repairs_persisted_rule() @L123  _An install that persisted the old prompt-only lm-pool rule gets the_

### `tests/test_promote_split_coalesce` -- `tests/test_promote_split_coalesce.py`

_LOC~123 · funcs 7 · classes 0 · methods 0 · lambdas 0 · calls 48 · fan-in 0 · fan-out 0_

- _split(repo, out_file, src='dev', tgt='qa') @L28
- _units(r) @L35  _dev gains three units: two touching shared.py, one touching app.py._
- test_a_later_unit_fixing_the_same_file_is_carried_with_it(tmp_path) @L55  _The deadlock itself: unit 1's defect must never reach the review panel_
- test_an_unrelated_unit_is_still_left_behind(tmp_path) @L69  _Coalescing must not silently turn split promotion back into a batch._
- test_the_extension_is_reported_so_the_promotion_is_explainable(tmp_path) @L81
- test_the_leftover_unit_promotes_on_the_next_run(tmp_path) @L88  _After the coalesced promotion merges, the untouched unit is next --_
- test_split_still_promotes_one_unit_when_nothing_overlaps(tmp_path) @L107  _Two units touching different files stay separate promotions._

### `tests/test_push_or_raise` -- `tests/test_push_or_raise.py`

_LOC~85 · funcs 7 · classes 0 · methods 0 · lambdas 0 · calls 48 · fan-in 0 · fan-out 0_

- _load() @L15
- _run(*args, cwd) @L28
- repos() @L33
- _commit(path, name) @L54
- test_fast_forward_push_succeeds(repos) @L60
- test_non_fast_forward_push_raises(repos) @L66
- test_rebase_then_push_succeeds_after_rejection(repos) @L76

### `tests/test_retry_lane_worker` -- `tests/test_retry_lane_worker.py`

_LOC~94 · funcs 9 · classes 0 · methods 0 · lambdas 0 · calls 34 · fan-in 0 · fan-out 2_

- _rec(seconds_old, status='awaiting_review') @L20
- test_only_expired_awaiting_review_records_are_due() @L25
- test_selection_is_oldest_first() @L40
- test_threshold_boundary_matches_the_gate_in_process_single_issue() @L49
- test_pass_resumes_due_issues_oldest_first_up_to_the_cap(monkeypatch) @L55
- test_pass_continues_past_a_failing_resume(monkeypatch) @L77
- test_empty_and_missing_stores_are_quiet() @L91

### `tests/test_review_file_fetch` -- `tests/test_review_file_fetch.py`

_LOC~279 · funcs 5 · classes 6 · methods 8 · lambdas 1 · calls 119 · fan-in 0 · fan-out 0_

- _load() @L48
- _check(label, cond) @L72
- **class _Oversized** @L80
    _A ContentFile for a >1MB file: the Contents API gave us no content, so_
- **class _Blob** @L92
- **class _Repo** @L97
    _Records access so a test can prove the API was never consulted._
- _big_js() @L118  _A stand-in for lm's WebUI/main.js: >1MB, with the real signature far past_
- main() @L131

### `tests/test_unattended_chain_defaults` -- `tests/test_unattended_chain_defaults.py`

_LOC~123 · funcs 7 · classes 0 · methods 0 · lambdas 0 · calls 43 · fan-in 0 · fan-out 0_

- _tree() @L35
- _func(name) @L40
- _setdefault_keys(func) @L47  _Every literal key passed to a ``<something>.setdefault("key", ...)`` call_
- test_ensure_config_defaults_registers_the_promotion_flag() @L63
- test_settings_page_registers_the_promotion_flag() @L71
- test_default_is_closed() @L79  _Default ON (skip promotion PRs) in BOTH blocks. Remediating a promotion_
- test_registered_next_to_its_sibling_knob() @L101  _Keep the headless remediation knobs together: the pair is how a reader_

### `anthropic_proxy` -- `anthropic_proxy.py`

_LOC~244 · funcs 6 · classes 0 · methods 0 · lambdas 0 · calls 101 · fan-in 0 · fan-out 0_

- _lm_hub_request(task, prompt) @L52  _Send one LLM_COMPLETE job to the hub via HTTP; return its reply dict._
- _extract_text(system: Optional[str], messages: List[Dict[str, Any]]) -> str @L102  _Extract plain text from Anthropic system + messages for the hub pool._
- _estimate_tokens(text: str) -> int @L123  _Rough token estimate (~4 chars per token)._
- messages(request: Request) @L129  _POST /v1/messages — Anthropic Messages API endpoint._
- models() @L215  _GET /v1/models — list available models (Anthropic format)._
- health() @L230  _GET /health — health check._

### `feature_boundary` -- `feature_boundary.py`

_LOC~238 · funcs 6 · classes 0 · methods 0 · lambdas 0 · calls 29 · fan-in 15 · fan-out 0_

- _keyword_hit(text, keyword) @L137  _Case-folded whole-phrase match. Keywords may contain spaces (they are_
- _path_hit(path, patterns) @L146  _True if `path` matches any fnmatch glob in `patterns`. fnmatch's `*`_
- boundary_hits(paths, boundaries) @L156  _Match a list of concrete file paths (e.g. an actual PR diff's changed_
- prefilter(title, body, boundaries) @L177  _Deterministic Stage A — zero LLM cost, always runs first. Extracts no_
- _path_hit_any(paths, patterns) @L218  _True if any of the paths matches any of the glob patterns._
- render_boundaries_for_prompt(boundaries, max_chars=4000) @L224  _Render enabled boundaries as a numbered rule list for injection into_

### `fleet_guardrails` -- `fleet_guardrails.py`

_LOC~290 · funcs 6 · classes 0 · methods 0 · lambdas 0 · calls 90 · fan-in 2 · fan-out 0_

- _is_unified_diff(lines: List[str]) -> bool @L54  _Return True if the lines constitute a unified diff (hunk or file headers)._
- _extract_added_lines(raw_patch: str) -> str @L65  _Extract added lines from a unified diff patch._
- _extract_removed_lines(raw_patch: str) -> str @L83  _Extract removed lines from a unified diff patch._
- _is_unsafe_subprocess_call(added_text: str) -> bool @L96  _Scan added Python code for unsafe subprocess calls with shell=True._
- _is_dom_mutation_or_deletion(raw_patch: str) -> bool @L146  _Inspect JS diff patch for removal or overwrite of critical global DOM elements._
- check_fleet_invariants(pr: Any, files: Optional[List[Any]]=None, changed_paths: Optional[List[str]]=None) -> Tuple[bool, Optional[str]] @L193  _Deterministic validation of Lab Manager fleet invariants and guardrails._

### `llm_migrate` -- `llm_migrate.py`

_LOC~311 · funcs 7 · classes 0 · methods 0 · lambdas 0 · calls 95 · fan-in 3 · fan-out 1_

- _slot_entry_id(config, slot) @L56  _The entry id assigned to a legacy slot number (str or int), or None._
- _model_key_str(provider, base_url, model) @L63  _A stable ``provider|base_url|model`` key string (base_url normalised the_
- _chat_pin_from_slot(config) @L74  _Resolve the old ``chat_slot`` pin to a ModelKey string via its entry._
- _seed_registry_stubs(config) @L97  _Append auto-discovery stubs for every configured (provider, model) the_
- upgrade_registry(config, *, log=None) @L135  _Apply every idempotent, append-only model_registry top-up to *config*._
- migrate(config, *, log=None) @L268  _Upgrade *config* in place to schema version 2. Returns (config, changed)._

### `pr_local_hold` -- `pr_local_hold.py`

_LOC~163 · funcs 6 · classes 0 · methods 0 · lambdas 0 · calls 48 · fan-in 3 · fan-out 1_

- _key(repo, number) @L26  _Return the pr_reviews key for a PR._
- _record(app_state, repo, number) @L31  _Return the PR's review record, or None if missing. Call under the task-state lo…_
- begin_pr_fix(repo, number, head) @L36  _Mark a PR fix as in flight, persist the marker, and return its id._
- finish_pr_fix(repo, number, marker_id, status=None) @L70  _End the in-flight fix that ``marker_id`` started, and record its outcome._
- snapshot_pr_hold(repo, number) @L107  _Return a copy of the PR's local hold, or of its in-flight marker as unknown._
- acknowledge_pr_hold(repo, number, marker_id) @L128  _Clear the local hold and in-flight marker whose id is ``marker_id``._

### `request_activity` -- `request_activity.py`

_LOC~128 · funcs 10 · classes 0 · methods 0 · lambdas 0 · calls 45 · fan-in 4 · fan-out 5_

- _owner(task_id) @L17  _Freeze a scan's current subject before its next PR can replace that subject._
- _category(provider) @L26  _Classify execution location, not cost: free hosted APIs are still cloud._
- _enabled(config=None) @L34  _Return the dashboard_mission_control knob (default on), the switch for all obse…_
- candidate(function) @L43  _Track each selected seat while its per-model lock or provider call waits._
- provider(function) @L70  _Track actual provider-call lifetimes without counting LM pool calls twice._
- pool(function) @L98  _Associate progress only with the exact LM call that receives its callback._

### `stage_models` -- `stage_models.py`

_LOC~124 · funcs 6 · classes 0 · methods 0 · lambdas 1 · calls 57 · fan-in 3 · fan-out 3_

- ladder(config: Dict[str, Any], stage: str) -> list @L44  _The configured models this stage may use, in the order the picker tries them._
- is_diagnostic(issue_body: Any) -> bool @L72  _True when the issue was filed by the hub health check._
- _split(raw: Any) -> Tuple[str, ...] @L77
- patterns(config: Dict[str, Any], stage: str) -> Tuple[str, ...] @L83  _Active patterns for a stage: the operator's list, else the default._
- _allowed(model: Any, pats: Iterable[str]) -> bool @L91
- exclusions(config: Dict[str, Any], stage: str, existing: Iterable[Any]=(), fallback: Any=None) -> tuple @L96  _``existing`` plus every model key outside the stage's patterns._

### `submission_review` -- `submission_review.py`

_LOC~173 · funcs 4 · classes 2 · methods 0 · lambdas 0 · calls 96 · fan-in 2 · fan-out 7_

- **class ReviewUnavailable** @L18 `(Exception)`
    _A submission cannot safely receive this preliminary review._
- **class ReviewDeferred** @L22 `(Exception)`
    _The preliminary review is waiting for infrastructure._
- _validate_patch(patch) @L26  _Parse patch metadata with Git without checking out or executing code._
- _preliminary_review(store, claim) @L47  _Run the existing skeptical prompt on private LM seats only, without tools._
- process_one(store) @L124  _Review one claim and persist a fenced, explicitly preliminary result._
- submission_review_worker() @L153  _Process reviews and publication serially, holding interrupted attempts._

### `tests/test_attr_definition_lookup` -- `tests/test_attr_definition_lookup.py`

_LOC~169 · funcs 2 · classes 5 · methods 5 · lambdas 0 · calls 60 · fan-in 0 · fan-out 1_

- **class _F** @L20
- **class _ContentItem** @L26
- **class _FakeGh** @L32
    _Fake PyGithub Github client: search_code(query) returns a canned list_
- _check(label, condition) @L48
- **class _Repo** @L67
- main() @L71

### `tests/test_copilot_max_completion_tokens` -- `tests/test_copilot_max_completion_tokens.py`

_LOC~99 · funcs 6 · classes 0 · methods 0 · lambdas 0 · calls 38 · fan-in 0 · fan-out 0_

- _func_source(name) @L33
- _payload_keys(name) @L41  _Every string literal assigned into `payload[...]` or present in a payload_
- test_copilot_sends_max_completion_tokens() @L65
- test_copilot_never_sends_max_tokens() @L71  _The regression itself: gpt-5.4 400s on this field with an empty body._
- test_generic_openai_path_still_sends_max_tokens() @L79  __request_openai also serves ollama and LM Studio, which only understand_
- test_anthropic_path_still_sends_max_tokens() @L87  _The native Messages API requires max_tokens and has no such field._

### `tests/test_feature_automerge_gate` -- `tests/test_feature_automerge_gate.py`

_LOC~366 · funcs 6 · classes 0 · methods 0 · lambdas 0 · calls 291 · fan-in 0 · fan-out 3_

- _load_ns() @L34
- _check(label, cond) @L51
- _clean_config(**overrides) @L58
- _clean_rec(**overrides) @L76
- _clean_pr_meta(**overrides) @L86
- main() @L96

### `tests/test_fix_boundary_publication` -- `tests/test_fix_boundary_publication.py`

_LOC~216 · funcs 10 · classes 2 · methods 4 · lambdas 14 · calls 97 · fan-in 0 · fan-out 1_

- test_final_staged_tree_is_checked_after_publication_mutations(tmp_path, final_check) @L15  _The actual commit/direct-push sequence includes paths added by the version step._
- _publish(confidence, can_direct_push, boundary_result, existing=False, checkout=None) @L97  _Execute the actual boundary gate and fallback publication with offline fakes._
- test_boundary_or_failed_check_always_opens_topic_pr(confidence, can_direct_push, boundary_result) @L164  _Neither confidence nor direct-push eligibility bypasses a required human PR._
- test_boundary_publication_reuses_existing_topic_pr() @L176  _Retrying a boundary-forced publication reuses its open PR._
- test_existing_topic_branch_receives_current_fix_commit(tmp_path) @L184  _Reusing a real local topic branch must not leave the new fix on integration._
- test_unbounded_fallback_keeps_existing_confidence_behavior(confidence, expected) @L210  _An ordinary non-boundary fix preserves the intentional integration fallback._

### `tests/test_hub_agent_mtls_status` -- `tests/test_hub_agent_mtls_status.py`

_LOC~145 · funcs 3 · classes 3 · methods 5 · lambdas 2 · calls 58 · fan-in 0 · fan-out 0_

- **class _NoLog** @L33
- _load(names) @L38
- **class _FakeWs** @L57
- **class _FakeSelf** @L65
- _check(label, cond) @L80
- main() @L85

### `tests/test_hub_agent_shed_reply` -- `tests/test_hub_agent_shed_reply.py`

_LOC~183 · funcs 5 · classes 3 · methods 10 · lambdas 0 · calls 68 · fan-in 0 · fan-out 0_

- _load() @L37  __dispatch_slow only; hub_agent.py cannot be imported standalone._
- **class _Log** @L57
- **class _Logger** @L66
- **class _Agent** @L84
    _Minimal stand-in exposing exactly what _dispatch_slow touches._
- _check(label, cond, state) @L100
- main() @L105

### `tests/test_hub_agent_tls_verify_diagnostic` -- `tests/test_hub_agent_tls_verify_diagnostic.py`

_LOC~97 · funcs 6 · classes 0 · methods 0 · lambdas 0 · calls 28 · fan-in 0 · fan-out 1_

- _isolate_ab_paths(monkeypatch, tmp_path) @L30
- _client(monkeypatch, tmp_path, tls_verify, ca_cert=None) @L39
- test_verify_on_with_no_ca_cert_configured_logs_a_diagnostic(monkeypatch, tmp_path, caplog) @L51
- test_verify_on_with_a_missing_ca_cert_file_logs_a_diagnostic(monkeypatch, tmp_path, caplog) @L61
- test_verify_on_with_a_real_ca_cert_stays_silent(monkeypatch, tmp_path, caplog) @L71
- test_verify_off_stays_silent_and_unverified(monkeypatch, tmp_path) @L86  _Default posture (no LM_HUB_TLS_VERIFY): no diagnostic noise, and the_

### `tests/test_lint_python_ruff_resolution` -- `tests/test_lint_python_ruff_resolution.py`

_LOC~86 · funcs 6 · classes 0 · methods 0 · lambdas 6 · calls 40 · fan-in 0 · fan-out 1_

- _make_fake_ruff(dirpath) @L22
- test_prefers_ruff_next_to_the_running_interpreter(tmp_path, monkeypatch) @L30  _The venv's own ruff must win even when it is not on PATH at all._
- test_falls_back_to_path_when_not_in_venv(tmp_path, monkeypatch) @L43
- test_falls_back_to_bare_name_when_ruff_is_absent(tmp_path, monkeypatch) @L52  _Must still degrade gracefully (caller catches FileNotFoundError)._
- test_non_executable_candidate_is_ignored(tmp_path, monkeypatch) @L62
- test_missing_ruff_still_degrades_to_no_findings(tmp_path, monkeypatch) @L76  _A missing binary must yield [] rather than raising into the review._

### `tests/test_llm_client_instrumentation` -- `tests/test_llm_client_instrumentation.py`

_LOC~242 · funcs 7 · classes 2 · methods 2 · lambdas 8 · calls 78 · fan-in 0 · fan-out 1_

- _load_dispatch_ns() @L24  _Extracts _call_provider, exactly like_
- **class _FakeConfigStore** @L67
- **class _StubLogger** @L72
    _No-op logger for the extracted timeout branches (they log on expiry)._
- _load_timed_ns(perf_path) @L81  _Extracts the whole perf-telemetry block added in Phase 3_
- _check(label, cond) @L141
- main() @L146

### `tests/test_llm_queue_progress` -- `tests/test_llm_queue_progress.py`

_LOC~262 · funcs 12 · classes 4 · methods 6 · lambdas 5 · calls 69 · fan-in 0 · fan-out 7_

- _make_agent_client() @L18  _Construct a minimal HubAgentClient ready to send/receive framed messages._
- test_hub_agent_progress_refreshes_idle_timeout_and_enforces_hard_cap() @L36  _HUB_PROGRESS frames keep a queued request alive past its idle timeout up to max…_
- test_hub_progress_callback_error_and_unknown_id_do_not_break_receive_loop() @L112  _Faulty progress callbacks and unknown correlation IDs are safely ignored._
- test_lm_hub_request_opts_in_and_updates_mission_control_step(monkeypatch) @L149  __lm_hub_request sends notify_progress=True on capable clients and updates app_s…_
- test_local_requests_keeps_receipt_key_stable_and_forwards_status_queue_progress(monkeypatch, tmp_path, extra) @L187  _local_requests.complete adds notify_progress only on the wire and forwards stat…_
- test_lm_hub_request_keeps_cached_proof_for_a_client_without_progress_support(monkeypatch, tmp_path) @L231  _A client that cannot stream progress still hands status proof to the pool; requ…_

### `tests/test_model_provider_policy` -- `tests/test_model_provider_policy.py`

_LOC~62 · funcs 6 · classes 0 · methods 0 · lambdas 0 · calls 31 · fan-in 0 · fan-out 1_

- _candidate(provider, tier, *, available=True) @L6  _Build a candidate without configured endpoints or live provider calls._
- test_automatic_selection_excludes_local_in_both_passes(provider, tier) @L19  _Neither strict nor permissive automatic selection admits local models._
- test_automatic_selection_chooses_cloud_over_cheaper_gpu(provider, tier) @L27  _Cloud session and hosted providers remain eligible ahead of local GPUs._
- test_local_gpu_is_not_a_retry_alternative() @L41  _Automatic retries do not add a local inference candidate._
- test_local_pin_and_restriction_do_not_confuse_cloud_session_auth() @L48  _Explicit local routing works without treating cloud CLI auth as local._
- test_safety_floor_keeps_routing_exclusions() @L57  _Capability fallback still respects exclusions and explicit routing._

### `tests/test_pr_actions_conflict_resolve` -- `tests/test_pr_actions_conflict_resolve.py`

_LOC~121 · funcs 6 · classes 0 · methods 0 · lambdas 0 · calls 86 · fan-in 0 · fan-out 0_

- _load_ns() @L26
- _repo(tmp) @L41
- _write(tmp, name, text) @L49
- _fail(msg) @L54
- test_version_only_conflict_autoresolves_to_theirs() @L59
- test_code_conflict_aborts_for_human() @L88

### `tests/test_pr_review_panel_format` -- `tests/test_pr_review_panel_format.py`

_LOC~255 · funcs 6 · classes 0 · methods 0 · lambdas 0 · calls 157 · fan-in 0 · fan-out 0_

- check(name, cond, detail='') @L23
- _load_ns() @L31
- _real_fix_engine() @L63  _A fix_engine module holding only the real _norm_confidence, ast-extracted_
- render(review) @L74
- main() @L92
- test_pr_review_panel_format() @L249  _pytest wrapper so this runs in CI as well as standalone._

### `tests/test_probe_detection` -- `tests/test_probe_detection.py`

_LOC~102 · funcs 6 · classes 2 · methods 3 · lambdas 0 · calls 26 · fan-in 0 · fan-out 2_

- test_scanner_paths_flagged() @L28
- test_app_paths_not_flagged() @L34
- _client_with_loop(approved=True, ws=None) @L41
- test_report_probe_sends_http_probe_report() @L53
- test_report_probe_noop_when_not_approved() @L76
- test_report_probe_noop_without_connection() @L94

### `tests/test_read_file_pagination` -- `tests/test_read_file_pagination.py`

_LOC~107 · funcs 3 · classes 3 · methods 5 · lambdas 0 · calls 47 · fan-in 0 · fan-out 0_

- _load(names) @L21
- **class _FakeContents** @L31
- **class _FakeRepo** @L36
- **class _FakeGh** @L44
- _check(label, cond) @L52
- main() @L57

### `tests/test_review_desc_cache_key` -- `tests/test_review_desc_cache_key.py`

_LOC~190 · funcs 1 · classes 5 · methods 25 · lambdas 6 · calls 95 · fan-in 0 · fan-out 0_

- _load(*names) @L20  _pr_review.py can't be imported (circular import via main.py, and_
- **class _PR** @L37
- **class DescDigest** @L43 `(unittest.TestCase)`
- **class DescIsCurrent** @L80 `(unittest.TestCase)`
- **class Wiring** @L100 `(unittest.TestCase)`
    _The functions existing is not enough — they have to be *used*._
- **class DeletedCommentRecovery** @L159 `(unittest.TestCase)`
    _A review comment deleted mid-scan must not abort the PR's review._

### `tests/test_self_scan_noise` -- `tests/test_self_scan_noise.py`

_LOC~267 · funcs 7 · classes 1 · methods 1 · lambdas 2 · calls 67 · fan-in 0 · fan-out 0_

- _load_filter() @L28
- test_webui_ratchet_feedback_is_not_an_appbuilder_fault() @L58  _Drop candidate ratchet diagnostics without hiding runtime/check failures._
- test_rejected_syntax_edit_is_not_a_product_error() @L79  _Suppress successful guardrail rejections, not actual syntax failures._
- test_unsafe_fix_path_is_not_an_appbuilder_fault() @L99  _A refused model path must not create an issue about the safety guard._
- test_fleet_qa_test_failure_is_not_an_ab_fault() @L110  _A fleet repo's tests failing a candidate fix were filed in ab (ab#555)._
- main() @L120

### `tests/test_skills_loader` -- `tests/test_skills_loader.py`

_LOC~162 · funcs 6 · classes 0 · methods 0 · lambdas 0 · calls 64 · fan-in 0 · fan-out 0_

- _load_ns() @L24
- _check(label, condition) @L36
- main() @L42
- _load_agent_ns() @L115  _The agent helpers, extracted by source like _load_ns (no app boot)._
- test_agents_route_by_ab_match() @L129  _An agent's metadata.ab-match (YAML-escaped) picks it for matching issue_
- test_fleet_agents_parse() @L149  _Every fleet agent in a side-by-side lm checkout has a description and a_

### `tests/test_stage1_delivery` -- `tests/test_stage1_delivery.py`

_LOC~434 · funcs 3 · classes 5 · methods 20 · lambdas 7 · calls 138 · fan-in 0 · fan-out 2_

- **class TestCloseMergedAiFixes** @L17
    _Tests for close_merged_ai_fixes function._
- _merged_sweep(record, issue_state='closed', merged=True, pr_state=None, concurrent=None, config=None) @L144  _Run the real close_merged_ai_fixes on one record; return (result, record, issue…_
- **class TestMergedFixReconciliation** @L188
    _Fix PR records whose issue closed before the merge (ab#938 / #974, #881)._
- **class TestClosedUnmergedFixPr** @L228
    _A fix PR closed without merging must not strand its open issue._
- **class TestSweepCompareAndSet** @L338
    _The merged-PR outcomes apply only to the record identity the sweep read._
- **class TestFailedRetryDecisionTransient** @L373
    _Tests for failed_retry_decision transient failure handling._

### `attr_definition_lookup` -- `attr_definition_lookup.py`

_LOC~185 · funcs 5 · classes 0 · methods 0 · lambdas 0 · calls 29 · fan-in 2 · fan-out 0_

- _added_lines(patch) @L40  _Yield the text of every added ("+") line in a unified diff patch, without the "…_
- extract_getattr_names(files) @L55  _files: PyGithub File objects (pr.get_files()). Returns a deduped,_
- _snippet_around(content, needle) @L80  _Return a few lines of context around the first line containing needle, size-cap…_
- find_attr_definitions(gh, repo, attr_names, changed_paths=None) @L96  _For each attr name, GitHub-code-search THIS repo for its real_
- format_wiring_context(defs) @L163  _Render find_attr_definitions()'s result as a prompt-ready block, or ''_

### `azure_health` -- `azure_health.py`

_LOC~121 · funcs 5 · classes 0 · methods 0 · lambdas 0 · calls 57 · fan-in 2 · fan-out 1_

- _json(res: Dict[str, Any]) -> Any @L31  _Parsed stdout of an az result, or None when it failed or is not JSON._
- collect(config: Dict[str, Any]) -> Optional[List[Dict[str, Any]]] @L41  _One dict per VM: name, size, power, agent, credits, cpu_pct (None when unknown)._
- _finding(kind: str, name: str, title: str, severity: str, evidence: List[str], detail: str) -> Dict[str, Any] @L77
- evaluate(vms: Optional[List[Dict[str, Any]]], cfg: Optional[Dict[str, Any]]=None) -> List[Dict[str, Any]] @L85  _Findings for a list of VM rows from ``collect``. Pure._
- findings(config: Dict[str, Any]) -> List[Dict[str, Any]] @L111  _Collect and evaluate; empty when Azure access is off. Never raises._

### `check_test_regressions` -- `check_test_regressions.py`

_LOC~230 · funcs 5 · classes 0 · methods 0 · lambdas 0 · calls 41 · fan-in 3 · fan-out 1_

- _detect_test_cmd(path, repo_name=None, config=None) @L58  _Mirrors verify_fix's command choice: Priority 2 is the explicit_
- _clone_and_checkout(clone_url, token, ref, dest) @L103  _Clone clone_url into dest (using token if given) and check out ref; returns the…_
- _run_suite(path, repo_name=None, config=None) @L118  _Returns (ok, failure_set, note). ok=False + failure_set=None means the_
- _base_failures(repo_full_name, clone_url, token, base_sha, config=None) @L140  _Return the set of tests failing on the base commit (cached), or None if it can'…_
- check_test_regressions(repo, pr, config, token) @L168  _repo/pr: PyGithub Repository/PullRequest (same objects _review_one_

### `codebase_audit/slicer` -- `codebase_audit/slicer.py`

_LOC~248 · funcs 6 · classes 1 · methods 0 · lambdas 0 · calls 102 · fan-in 0 · fan-out 0_

- **class CodeSlice** @L15
- get_code_hash(code_content: str) -> str @L28
- extract_header_context(source_code: str, tree: ast.AST) -> str @L33  _Extracts top-of-file imports and module-level constants._
- slice_python_file(repo_name: str, file_path: str, repo_root: str, max_lines_per_slice: int=250) -> List[CodeSlice] @L54  _Parses a Python file and produces structured, bounded slices._
- slice_repository(repo_path: str, max_lines_per_slice: int=250) -> List[CodeSlice] @L221  _Slices all Python source files in a repository's src/ directory._

### `tests/test_agent_orchestrator` -- `tests/test_agent_orchestrator.py`

_LOC~244 · funcs 7 · classes 2 · methods 3 · lambdas 12 · calls 127 · fan-in 0 · fan-out 2_

- _check(label, cond) @L19
- **class FakeLLM** @L27
    _Routes call_llm by role (planner via json_schema, agent/merge via_
- _make_candidates(n) @L64
- _fake_select(candidates) @L71  _Return a select_model stand-in that hands out the first candidate whose_
- main() @L88

### `tests/test_close_shipped_features` -- `tests/test_close_shipped_features.py`

_LOC~64 · funcs 3 · classes 2 · methods 8 · lambdas 2 · calls 15 · fan-in 0 · fan-out 2_

- **class _Issue** @L11
- **class _Repo** @L25
- _run(monkeypatch, compare_status) @L44
- test_feature_on_main_is_closed_with_a_pr_link(monkeypatch) @L53
- test_feature_only_on_dev_stays_open(monkeypatch) @L61

### `tests/test_dismiss_background_retry` -- `tests/test_dismiss_background_retry.py`

_LOC~178 · funcs 8 · classes 4 · methods 5 · lambdas 4 · calls 81 · fan-in 0 · fan-out 0_

- _load_ns() @L26
- _check(label, cond) @L79
- _run(coro) @L84
- _wait_for(pred, timeout=5.0) @L88
- main() @L97

### `tests/test_feature_publication_context` -- `tests/test_feature_publication_context.py`

_LOC~158 · funcs 13 · classes 0 · methods 0 · lambdas 0 · calls 47 · fan-in 0 · fan-out 0_

- run_build(monkeypatch, failure=None) @L16  _Run the actual builder with isolated history and counted external fakes._
- test_confirmed_push_context_survives_later_completion_failure(monkeypatch, failure) @L107  _A later error is failed completion, not an unpublished or successful build._
- test_unconfirmed_publication_does_not_inherit_stale_artifacts(monkeypatch, failure) @L126  _No confirmed push means no new or retained publication claim._
- test_success_and_422_reuse_retain_confirmed_artifacts(monkeypatch, failure) @L137  _Normal publication and recovered PR races remain successful, once only._
- test_history_failure_still_reports_every_known_artifact(monkeypatch, caplog, failure) @L149  _Even failed failure-recording cannot erase the external outcome evidence._

### `tests/test_fix_engine_reviewer_panel` -- `tests/test_fix_engine_reviewer_panel.py`

_LOC~340 · funcs 12 · classes 6 · methods 14 · lambdas 8 · calls 102 · fan-in 0 · fan-out 1_

- **class _NoLog** @L54
- _load_ns(want_funcs, extra_ns=None) @L59
- _check(label, cond) @L93
- _candidate(provider, model, key=None) @L98
- main() @L109

### `tests/test_fix_engine_triage_identify_requirements` -- `tests/test_fix_engine_triage_identify_requirements.py`

_LOC~232 · funcs 5 · classes 2 · methods 3 · lambdas 15 · calls 81 · fan-in 0 · fan-out 0_

- **class _NoLog** @L28
- _load_fix_engine_ns(want_funcs, extra_ns=None) @L33
- _check(label, cond) @L51
- **class _FakeIssue** @L56
- main() @L65

### `tests/test_health_check_settings` -- `tests/test_health_check_settings.py`

_LOC~36 · funcs 5 · classes 0 · methods 0 · lambdas 0 · calls 14 · fan-in 0 · fan-out 1_

- _save(**overrides) @L6
- test_knobs_persist_and_coerce() @L12
- test_bad_or_blank_falls_back_and_unchecked_disables() @L19
- test_missing_or_bad_input_keeps_stored_value() @L26
- test_specific_titles_checkbox_saves_both_ways() @L34

### `tests/test_install_hub_bake` -- `tests/test_install_hub_bake.py`

_LOC~83 · funcs 5 · classes 0 · methods 0 · lambdas 0 · calls 36 · fan-in 0 · fan-out 0_

- _bake(config_file, ws='lm-hub.example', query='', prelude='') @L16  _Run install.sh's hub-bake heredoc against `config_file`; return the CompletedPr…_
- test_rewrite_keeps_the_old_owner_and_mode(tmp_path) @L25  _The replacement file takes the old file's owner and mode before it goes live._
- test_existing_keys_are_kept_and_hub_keys_set(tmp_path) @L51  _A re-run updates the two hub keys and keeps everything else, leaving no temp fi…_
- test_missing_and_empty_files_are_created(tmp_path) @L64  _Nothing to lose: a missing or zero-byte config gets just the hub keys._
- test_unreadable_config_is_refused_and_left_untouched(tmp_path) @L74  _Corrupt JSON and non-object JSON make the installer fail without writing._

### `tests/test_llm_credential_redaction` -- `tests/test_llm_credential_redaction.py`

_LOC~263 · funcs 7 · classes 4 · methods 5 · lambdas 2 · calls 99 · fan-in 0 · fan-out 0_

- _extract_redaction_source(src) @L29  _The two redaction Assign statements live INSIDE settings_page's body_
- _load_ns() @L61
- _check(label, cond) @L118
- _run(coro) @L123
- main() @L133

### `tests/test_login_failure_report` -- `tests/test_login_failure_report.py`

_LOC~104 · funcs 5 · classes 3 · methods 4 · lambdas 0 · calls 32 · fan-in 0 · fan-out 1_

- _client_with_loop(approved=True, ws=None) @L27
- test_report_login_failure_sends_app_login_failure() @L39
- test_report_login_failure_truncates_long_username() @L61
- test_report_login_failure_noop_when_not_approved() @L78
- test_report_login_failure_noop_without_connection() @L96

### `tests/test_model_selection` -- `tests/test_model_selection.py`

_LOC~339 · funcs 5 · classes 0 · methods 0 · lambdas 0 · calls 260 · fan-in 0 · fan-out 1_

- _check(label, cond) @L15
- _caps(cost_tier='free', complexity='small', context_window=32768, **overrides) @L20
- _cand(key, provider='openrouter', model='m', base_url='http://x', available=True, **caps_overrides) @L30
- _perf(lat, tps, n) @L37
- main() @L41

### `tests/test_model_selection_explain` -- `tests/test_model_selection_explain.py`

_LOC~130 · funcs 5 · classes 0 · methods 0 · lambdas 0 · calls 82 · fan-in 0 · fan-out 1_

- _check(label, cond) @L16
- _caps(cost_tier='free', complexity='small', context_window=32768, **overrides) @L21
- _cand(key, provider='openrouter', model='m', base_url='http://x', available=True, **caps_overrides) @L31
- _row(res, key) @L38
- main() @L42

### `tests/test_pr_description_fix` -- `tests/test_pr_description_fix.py`

_LOC~234 · funcs 1 · classes 4 · methods 35 · lambdas 0 · calls 96 · fan-in 0 · fan-out 0_

- _load(*names) @L24  _pr_review.py can't be imported (circular import via main.py, and_
- **class DetectorRoutesRealCritiques** @L43 `(unittest.TestCase)`
    _Every string here is real panel output or a close paraphrase._
- **class RepairPathGuards** @L124 `(unittest.TestCase)`
    _Read the source of fix_pr_description — it cannot be executed here_
- **class WiredIntoTheFixLoop** @L183 `(unittest.TestCase)`
- **class Regenerator** @L204 `(unittest.TestCase)`

### `tests/test_promotion_brief` -- `tests/test_promotion_brief.py`

_LOC~89 · funcs 6 · classes 0 · methods 0 · lambdas 2 · calls 28 · fan-in 0 · fan-out 3_

- _pr(head_ref, base_ref, body='', head_repo=_REPO, base_repo=_REPO) @L24  _A stand-in for a PyGithub pull request: only what the briefs read._
- _briefs(pr) @L35  _Panel 1's and panel 2's briefs for ``pr``._
- test_a_promotion_is_framed_as_one(head, base, source) @L45  _Both briefs say where the promotion comes from and goes; panel 1's says_
- test_a_promotion_carries_its_whole_description() @L61  _An intent far past the ordinary caps reaches the reviewers whole: in_
- test_a_look_alike_keeps_the_ordinary_brief(pr) @L84  _A branch that only resembles a promotion is reviewed as a human PR:_

### `tests/test_rendered_review_head` -- `tests/test_rendered_review_head.py`

_LOC~181 · funcs 5 · classes 0 · methods 0 · lambdas 5 · calls 96 · fan-in 0 · fan-out 1_

- test_all_approval_buttons_render_the_review_record_head(monkeypatch) @L20  _Render Mission Control and the actual history table with dashboard data._
- test_action_macro_scopes_and_escapes_review_head(action, head) @L91  _Both approval actions carry even a missing head; unrelated actions do not._
- test_every_macro_approval_call_supplies_rendered_review_head() @L106  _Prevent another approval macro call from silently defaulting to no SHA._
- test_both_real_approval_handlers_send_button_head(name, end) @L123  _Execute the actual JavaScript against a non-network fetch fake._
- test_override_button_shows_review_and_sends_only_confirmed_decision(confirmed, reason) @L150  _Run the actual override handler with a fake preview and confirmation._

### `tests/test_stage2_cli_parity` -- `tests/test_stage2_cli_parity.py`

_LOC~142 · funcs 2 · classes 5 · methods 8 · lambdas 0 · calls 67 · fan-in 0 · fan-out 2_

- **class TestRunTestsTool** @L8
- **class TestRunChecksTool** @L38
- **class TestRunLocalFixAgentProseFinal** @L56
- **class TestRunTestsDefaultPaths** @L112
- **class TestRunChecksModifiedFiles** @L126

### `tests/test_submission_key_ui` -- `tests/test_submission_key_ui.py`

_LOC~142 · funcs 5 · classes 0 · methods 0 · lambdas 0 · calls 18 · fan-in 0 · fan-out 0_

- _run_ui(scenario) @L13  _Run the actual settings handler against a small deterministic DOM._
- test_existing_keys_and_revoke_remain_after_page_reload() @L95  _Reload metadata without re-exposing the shown-once bearer credential._
- test_unrelated_failure_does_not_hide_keys_or_block_revocation(failed_path) @L110  _An unavailable secondary panel must not remove credential controls._
- test_key_load_failure_is_visible_and_preserves_known_rows() @L128  _A failed refresh must not masquerade as an empty or deleted registry._
- test_failed_revocation_keeps_key_active_and_retryable() @L140  _Only a successful revoke response may mark an existing key revoked._

### `tests/test_uncapped_free_loops` -- `tests/test_uncapped_free_loops.py`

_LOC~149 · funcs 5 · classes 0 · methods 0 · lambdas 0 · calls 61 · fan-in 0 · fan-out 2_

- test_is_free_provider_classification() @L6  _Classify OpenRouter :free, LM workers, and local Ollama/LM Studio as free; paid…_
- test_free_progress_churns_past_three_rounds_while_improving_and_stops_on_stall() @L23  _Free/local models keep iterating beyond 3 rounds while making measurable progre…_
- test_free_progress_safety_fuse_stops_runaway_at_max_rounds() @L53  _Safety fuse (default 20) halts free loops even if each step appears to improve._
- test_pr_remediate_strict_three_turn_cloud_cap_and_free_rounds_uncharged() @L63  _Premium/rework cannot exceed 3 cloud turns, while free rounds never consume clo…_
- test_can_continue_stops_free_only_loop_and_enforces_fuse_even_when_cloud_allowed() @L97  _Free-only / closed-spend-gate loops terminate cleanly instead of spinning forev…_

### `check_tooltips` -- `check_tooltips.py`

_LOC~129 · funcs 4 · classes 0 · methods 0 · lambdas 0 · calls 28 · fan-in 2 · fan-out 0_

- _added_lines(patch) @L32  _Yield (index_in_patch, text) for '+' lines in a unified diff patch,_
- _has_tooltip_nearby(lines, start_idx, window=2) @L50  _True if `title=` appears on the tag's own added line or within the_
- find_missing_tooltips(patch) @L67  _Scan one file's patch for added <button>/<input>/<select> tags with_
- find_missing_tooltips_in_files(files) @L94  _Scan a PR's changed files (PyGithub File objects, same list pr_review.py_

### `model_router` -- `model_router.py`

_LOC~140 · funcs 4 · classes 0 · methods 0 · lambdas 1 · calls 20 · fan-in 0 · fan-out 0_

- _family(provider) @L63  _Map a provider name to its cloud family, or None for local/unknown providers._
- task_tier(task_kind, config=None) @L76  _Return the tier (small/medium/large) for a task kind, honouring config override…_
- pick_model(task_kind, provider, config=None, default=None) @L91  _Model to use for ``task_kind`` on ``provider``._
- recommendations(config=None) @L123  _Task → tier → (anthropic model, gemini model) table — for docs/UI/tooltips._

### `pr_override_gate` -- `pr_override_gate.py`

_LOC~59 · funcs 3 · classes 1 · methods 0 · lambdas 0 · calls 26 · fan-in 3 · fan-out 3_

- **class OverrideBusy** @L6 `(Exception)`
    _The review or fix is still in progress._
- claim(repo, number, *, fix_claimed=False) @L11  _Claim PR work scopes, or defer without waiting._
- settled(repo, number) @L26  _Refuse unresolved work and checkpoints for different review inputs._
- matches_grant(repo, number, fingerprint) @L51  _Verify that the current displayed review is still the granted one._

### `secrets_scan` -- `secrets_scan.py`

_LOC~209 · funcs 4 · classes 0 · methods 0 · lambdas 0 · calls 55 · fan-in 3 · fan-out 0_

- _added_lines(patch) @L90  _Yield (line_no_in_patch, text) for '+' lines in a unified diff patch,_
- _scan_line(text) @L107  _Return a list of (signature_name, matched_text) for one added line._
- _redact(matched_text, keep=4) @L141  _Never echo the actual secret value back into a PUBLIC PR comment —_
- check_secrets(files) @L153  _Scan a PR's changed files (PyGithub File objects, same list pr_review.py_

### `tests/_history` -- `tests/_history.py`

_LOC~94 · funcs 3 · classes 1 · methods 7 · lambdas 2 · calls 48 · fan-in 0 · fan-out 0_

- **class DiskHistory** @L14 `(MutableMapping)`
    _Dictionary-shaped test fixture backed by the actual JSON transaction._
- bind_history(ns=None) @L39  _Install actual storage and ordered publication functions into a test namespace._
- patch_history(monkeypatch, module, initial) @L69  _Bind production callers to a real isolated store and its actual view publisher._
- bind_issue_actions(ns) @L80  _Load real claim/admission helpers without importing the application or workers._

### `tests/_workflows` -- `tests/_workflows.py`

_LOC~46 · funcs 4 · classes 0 · methods 0 · lambdas 0 · calls 17 · fan-in 0 · fan-out 0_

- caller(name) @L20  _Path of ab's own thin caller, e.g. caller("promote")._
- logic(name) @L25  _Path of lm's shared reusable workflow holding `name`'s logic._
- load(path) @L37  _Parsed YAML of a workflow file._
- triggers(path) @L43  _The `on:` block (yaml parses a bare `on` key as True)._

### `tests/test_apply_ai_fix_escalation_passthrough` -- `tests/test_apply_ai_fix_escalation_passthrough.py`

_LOC~185 · funcs 8 · classes 7 · methods 3 · lambdas 9 · calls 58 · fan-in 0 · fan-out 0_

- _check(label, cond) @L29
- _load_apply_ai_fix(call_llm_stub, llm_client_stub) @L34
- **class _LlmClientStub** @L80
- main() @L106

### `tests/test_bug_report_ack_retry` -- `tests/test_bug_report_ack_retry.py`

_LOC~136 · funcs 8 · classes 0 · methods 0 · lambdas 4 · calls 47 · fan-in 0 · fan-out 0_

- ingestion(caplog) @L15  _Run the real scanner with an offline hub and the existing issue-dedup contract._
- test_failed_ack_retries_existing_issue_then_skips_confirmed_report(ingestion, caplog, kind, duplicate, failure) @L82  _Every failed ACK stays retryable without falsely counting or permanently cachin…_
- test_failed_ack_does_not_block_later_report(ingestion, kind) @L112  _A failed report does not prevent another report's successful ACK in the same sc…_
- test_confirmed_ack_keeps_existing_success_path(ingestion, kind, duplicate) @L126  _An immediate successful ACK still caches, counts and links the report once._

### `tests/test_builder_json_repair` -- `tests/test_builder_json_repair.py`

_LOC~269 · funcs 5 · classes 0 · methods 0 · lambdas 0 · calls 121 · fan-in 0 · fan-out 0_

- _load() @L40
- _check(label, cond) @L57
- main() @L83
- test_builder_json_repair() @L259  _Collectable entrypoint._

### `tests/test_chat_requirements` -- `tests/test_chat_requirements.py`

_LOC~301 · funcs 12 · classes 1 · methods 1 · lambdas 44 · calls 89 · fan-in 0 · fan-out 1_

- **class _NoLog** @L28
- _load_ns(func_names, extra_ns) @L33
- _check(label, cond) @L47
- main() @L52

### `tests/test_copilot_poll_unsaveable` -- `tests/test_copilot_poll_unsaveable.py`

_LOC~58 · funcs 3 · classes 1 · methods 1 · lambdas 2 · calls 23 · fan-in 0 · fan-out 0_

- **class _Resp** @L13
    _GitHub's token reply for an authorized device code._
- poll(tmp_path, monkeypatch) @L23  _Run the actual poll loop and config transaction without starting main._
- test_unsaveable_credential_ends_the_flow_with_an_error(poll) @L39  _An unreadable config must not leave the UI 'pending' or show 'authorized'._
- test_saved_credential_reports_authorized(poll) @L49  _The normal path still ends 'authorized' and stores the token under the provider._

### `tests/test_dedup` -- `tests/test_dedup.py`

_LOC~195 · funcs 5 · classes 0 · methods 0 · lambdas 0 · calls 49 · fan-in 0 · fan-out 1_

- _opnsense_issue(title_extra, snippet) @L44  _An automated issue for the recurring opnsense 'time' import error._
- _pxmx_issue(snippet) @L51
- _check(label, condition) @L80
- main() @L86

### `tests/test_feature_drive_classify` -- `tests/test_feature_drive_classify.py`

_LOC~398 · funcs 13 · classes 4 · methods 10 · lambdas 16 · calls 169 · fan-in 0 · fan-out 2_

- _load_ns() @L26
- _check(label, cond) @L146
- main() @L158
- test_mark_built_and_failed_keep_title(monkeypatch) @L390

### `tests/test_findings_populated_to_empty` -- `tests/test_findings_populated_to_empty.py`

_LOC~68 · funcs 4 · classes 0 · methods 0 · lambdas 0 · calls 15 · fan-in 0 · fan-out 0_

- _findings_sha(findings) @L18  _Compute the SHA-256 used for findings snapshot comparison._
- test_empty_findings_sha_differs_from_non_empty() @L24  _The SHA-256 of an empty findings list is deterministic and distinct from_
- test_findings_populated_to_empty_triggers_invalidation() @L32  _When findings transition from populated to empty, the snapshot hash changes,_
- test_findings_empty_to_populated_and_back() @L52  _Round-trip: populated -> empty -> populated again restores the original hash,_

### `tests/test_fix_preference_preflight` -- `tests/test_fix_preference_preflight.py`

_LOC~123 · funcs 6 · classes 0 · methods 0 · lambdas 11 · calls 56 · fan-in 0 · fan-out 0_

- _load_claude_lookup(ns, extra_names=()) @L14  _Load real slot discovery and configuration predicates without provider I/O._
- test_missing_claude_provider_does_not_mark_processing_or_notify_hub(prior, slots) @L33  _Run the actual dispatcher and preserve both new and existing issue records._
- test_claude_discovery_skips_incomplete_slots_but_needs_no_api_key(slots, expected) @L85  _Select a usable later slot without mistaking a no-key provider for incomplete._
- test_configured_cli_outside_projection_is_not_discovered(slot) @L94  _Characterize the discovery gap, not a new selection policy._

### `tests/test_fix_progress` -- `tests/test_fix_progress.py`

_LOC~65 · funcs 4 · classes 0 · methods 0 · lambdas 0 · calls 44 · fan-in 0 · fan-out 1_

- test_stagnation_and_advancing_gates() @L5  _Two non-improving outcomes permit escalation; an advancing gate resets the coun…_
- test_infrastructure_and_identity_do_not_authorize_cloud() @L22  _Infrastructure is unscored and stale input cannot inherit escalation permission._
- test_cloud_failures_preserve_but_do_not_create_local_evidence() @L37  _Cloud failures cannot unlock escalation, but cannot undo the local evidence._
- test_recovered_receipt_cannot_count_as_a_second_local_failure() @L56  _A crash between progress persistence and receipt cleanup is not fresh stagnatio…_

### `tests/test_gemini_schema_sanitize` -- `tests/test_gemini_schema_sanitize.py`

_LOC~129 · funcs 4 · classes 0 · methods 0 · lambdas 0 · calls 66 · fan-in 0 · fan-out 0_

- _load() @L17
- _check(label, cond) @L34
- _keys_deep(node) @L39
- main() @L51

### `tests/test_hub_agent_console_accounts` -- `tests/test_hub_agent_console_accounts.py`

_LOC~53 · funcs 3 · classes 1 · methods 2 · lambdas 1 · calls 10 · fan-in 0 · fan-out 1_

- **class _FakeWs** @L17
    _Records every frame the agent tries to send._
- _client() @L28  _A connected, approved client built without __init__ (no network, no threads)._
- test_inbound_console_accounts_is_a_quiet_no_op(cmd_type, caplog) @L40
- test_dead_console_fan_out_is_removed() @L52

### `tests/test_hub_logs_page_nonblocking` -- `tests/test_hub_logs_page_nonblocking.py`

_LOC~156 · funcs 7 · classes 3 · methods 2 · lambdas 5 · calls 54 · fan-in 0 · fan-out 0_

- _load_ns(get_hub_logs_stub, total=0) @L32
- _check(label, cond) @L73
- _run(coro) @L78
- main() @L82

### `tests/test_hub_reregister_ui` -- `tests/test_hub_reregister_ui.py`

_LOC~103 · funcs 4 · classes 0 · methods 0 · lambdas 0 · calls 22 · fan-in 0 · fan-out 0_

- _run_handlers(action, observed=None) @L14  _Execute both actual browser handlers with only RPC, confirm and UI effects stub…_
- test_acknowledged_setup_displays_observed_status_not_assumed_pending(status) @L58  _A normal startup return can coexist with failure, no configuration or fast appr…_
- test_refused_or_unconfirmed_registration_does_not_change_connection_state(reply) @L77  _Only accepted setup may request a status refresh; every other RPC outcome is ex…_
- test_status_read_failure_preserves_acknowledgement_and_observed_state(observed) @L95  _A failed post-ack read is not a failed restart or evidence of any connection st…_

### `tests/test_issue_counter_recompute` -- `tests/test_issue_counter_recompute.py`

_LOC~246 · funcs 7 · classes 3 · methods 4 · lambdas 1 · calls 91 · fan-in 0 · fan-out 0_

- _load_ns() @L39
- _check(label, cond) @L109
- _run(coro) @L114
- main() @L118

### `tests/test_llm_proxy_agentic` -- `tests/test_llm_proxy_agentic.py`

_LOC~162 · funcs 6 · classes 1 · methods 2 · lambdas 3 · calls 58 · fan-in 0 · fan-out 0_

- _load_ns(names) @L31
- _check(label, cond) @L53
- test_autonomous_proxy_ignores_model_generated_preference(monkeypatch, model_preference) @L59  _A model-generated preference cannot override automatic fix dispatch._
- main() @L89

### `tests/test_lm_pool_parallel` -- `tests/test_lm_pool_parallel.py`

_LOC~32 · funcs 4 · classes 0 · methods 0 · lambdas 1 · calls 19 · fan-in 0 · fan-out 0_

- _sem_fn(cfg) @L7  _Extract _get_category_semaphore with a stubbed config._
- _slots(sem) @L17  _Count how many acquires succeed without blocking._
- test_pool_picker_limit_is_separate_from_the_cloud_limit() @L25
- test_pool_picker_limit_defaults_to_six() @L31

### `tests/test_no_security_issues` -- `tests/test_no_security_issues.py`

_LOC~42 · funcs 3 · classes 1 · methods 2 · lambdas 3 · calls 11 · fan-in 0 · fan-out 2_

- **class _Repo** @L10
    _Fake repo that records every issue AB tries to create._
- _file(monkeypatch, body) @L23  _Run create_automated_issue with dedup and cooldown stubbed; return the fake rep…_
- test_security_monitor_lines_are_never_filed(monkeypatch) @L33
- test_ordinary_errors_are_still_filed(monkeypatch) @L40

### `tests/test_pr_review_own_pr_skip` -- `tests/test_pr_review_own_pr_skip.py`

_LOC~52 · funcs 4 · classes 0 · methods 0 · lambdas 0 · calls 16 · fan-in 0 · fan-out 1_

- _review_one_source() @L22  _Source of _review_one, taken from the real module file._
- test_review_one_has_no_own_pr_title_or_branch_skip() @L30  _No "AI Fix #"/bug/ (or feature) prefix test decides whether a PR is reviewed._
- test_ai_fix_shortcut_merge_is_gone() @L39  _The separate AI Fix merge shortcut (approval without a head-bound record) is re…_
- test_branch_kinds_still_distinct() @L46  _fix_engine and feature_build still publish on distinct auto-branch prefixes._

### `tests/test_pr_review_score` -- `tests/test_pr_review_score.py`

_LOC~170 · funcs 2 · classes 3 · methods 4 · lambdas 0 · calls 47 · fan-in 0 · fan-out 1_

- _check(name, cond) @L61
- **class _FakeComment** @L66
- **class _FakePR** @L73
- main() @L81

### `tests/test_pr_summary_batch_routing` -- `tests/test_pr_summary_batch_routing.py`

_LOC~295 · funcs 9 · classes 9 · methods 13 · lambdas 11 · calls 101 · fan-in 0 · fan-out 0_

- _load_llm_client_ns(enqueue_fn, batch_enabled=True) @L31
- _make_reqs(batch_ok=True) @L88
- _check(label, cond) @L96
- main() @L101

### `tests/test_scan_cycle_singleflight` -- `tests/test_scan_cycle_singleflight.py`

_LOC~121 · funcs 5 · classes 0 · methods 0 · lambdas 2 · calls 64 · fan-in 0 · fan-out 0_

- _function(filename, name, namespace) @L20  _Execute the actual function without importing application startup code._
- scans(monkeypatch) @L31  _Keep the real cycle body while replacing external phases and services._
- test_second_cycle_does_not_duplicate_active_scan_or_publish_idle(scans, manual) @L66  _A second trigger coalesces without changing the active cycle's status or timest…_
- test_scan_failure_releases_guard_and_later_cycle_runs(scans) @L111  _Failure before scanning starts must not permanently suppress later cycles._

### `claude_cli_native_tools` -- `claude_cli_native_tools.py`

_LOC~175 · funcs 3 · classes 0 · methods 0 · lambdas 0 · calls 10 · fan-in 3 · fan-out 0_

- search_agent_json(search_model=None) @L74  _The --agents definition for the cheap-model search subagent: the_
- build_command(claude_bin, model=None, repo_checkout_path=None, json_schema=None, enable_native_tools=False, search_model=None, profile='readonly', extra_add_dirs=None) @L95  _Pure command-list builder for the `claude` CLI invocation — no_
- extract_text(data, json_schema=None) @L160  _From a parsed claude_cli JSON response ``data``, return the text the_

### `fix_failures` -- `fix_failures.py`

_LOC~94 · funcs 3 · classes 0 · methods 0 · lambdas 0 · calls 6 · fan-in 6 · fan-out 0_

- is_contended_failure(message) @L45  _True when `message` reports that another task already holds the fix lock._
- is_no_model_failure(message) @L69  _True when `message` reports that no model in the pool could run the fix._
- is_barren_failure(message) @L80  _True when `message` reports a model reply with nothing evaluable in it._

### `fix_update_guard` -- `fix_update_guard.py`

_LOC~57 · funcs 4 · classes 0 · methods 0 · lambdas 0 · calls 9 · fan-in 6 · fan-out 0_

- track(function) @L12  _Count running fix owners, including nested work, until their cleanup finishes._
- begin_update(force=False) @L39  _Reserve admissions atomically; an override may interrupt existing owners._
- finish_update(outcome) @L49  _Release on a safe checkout, or retain the barrier through recovery/restart._

### `local_repo_agent` -- `local_repo_agent.py`

_LOC~185 · funcs 1 · classes 2 · methods 5 · lambdas 0 · calls 75 · fan-in 8 · fan-out 1_

- **class LocalAgentResponseError** @L8 `(ValueError)`
    _A completed local inference returned unusable protocol output, not a capacity f…_
- **class PoolToolAdapter** @L26
    _Translate bounded JSON tool requests; execution stays in the existing host._
- run_pool_repo_agent(complete, messages, checkout_path, *, max_iterations=8, max_result_chars=12000, logger=None, profile='readonly', checkpoint=None, resume_state=None) @L159  _Use existing guarded host tools, with durable build turns when requested._

### `scripts/lm_replay` -- `scripts/lm_replay.py`

_LOC~76 · funcs 4 · classes 0 · methods 0 · lambdas 0 · calls 46 · fan-in 0 · fan-out 0_

- ask(args, case) @L21  _POST one case to the hub lever and return the reply dict._
- verdict_of(text) @L35  _Pull the reviewer verdict out of a reply, or None._
- main() @L41  _Replay every case and print per-case results and an agreement summary._

### `tests/test_active_tasks_live_summary` -- `tests/test_active_tasks_live_summary.py`

_LOC~111 · funcs 3 · classes 1 · methods 1 · lambdas 2 · calls 40 · fan-in 0 · fan-out 0_

- _load_ns() @L24
- _check(label, cond) @L48
- main() @L53

### `tests/test_already_resolved` -- `tests/test_already_resolved.py`

_LOC~117 · funcs 3 · classes 0 · methods 0 · lambdas 0 · calls 73 · fan-in 0 · fan-out 0_

- _load() @L26
- _check(label, cond) @L43
- main() @L48

### `tests/test_analyze_logs_requirements` -- `tests/test_analyze_logs_requirements.py`

_LOC~191 · funcs 8 · classes 2 · methods 1 · lambdas 7 · calls 66 · fan-in 0 · fan-out 1_

- _load_analyze_logs_ns(call_llm_stub) @L28
- _check(label, cond) @L50
- main() @L55

### `tests/test_automerge_settings_controls` -- `tests/test_automerge_settings_controls.py`

_LOC~153 · funcs 3 · classes 0 · methods 0 · lambdas 0 · calls 59 · fan-in 0 · fan-out 0_

- _save(ns, pairs, base_config=None) @L38
- main() @L44
- test_automerge_settings_controls() @L142  _pytest entry point._

### `tests/test_build_clone_branch` -- `tests/test_build_clone_branch.py`

_LOC~42 · funcs 3 · classes 0 · methods 0 · lambdas 0 · calls 27 · fan-in 0 · fan-out 0_

- _clone_calls(filename, function) @L15
- test_fix_and_feature_builds_clone_the_integration_branch() @L23
- test_fix_clone_sets_a_commit_identity_for_the_rebase() @L34  _`pull --rebase` failed "unable to auto-detect email address" (ab#556)._

### `tests/test_check_test_regressions` -- `tests/test_check_test_regressions.py`

_LOC~135 · funcs 2 · classes 3 · methods 1 · lambdas 0 · calls 67 · fan-in 0 · fan-out 1_

- _check(label, condition) @L19
- **class _FakeConfig** @L37 `(dict)`
- main() @L42

### `tests/test_check_tooltips` -- `tests/test_check_tooltips.py`

_LOC~125 · funcs 2 · classes 1 · methods 1 · lambdas 0 · calls 44 · fan-in 0 · fan-out 1_

- _check(label, cond) @L15
- **class _FakeFile** @L20
- main() @L26

### `tests/test_check_unattended_mutation` -- `tests/test_check_unattended_mutation.py`

_LOC~101 · funcs 2 · classes 1 · methods 1 · lambdas 0 · calls 27 · fan-in 0 · fan-out 1_

- **class _F** @L18
- _check(label, condition) @L24
- main() @L53

### `tests/test_coordinator_router` -- `tests/test_coordinator_router.py`

_LOC~317 · funcs 5 · classes 4 · methods 23 · lambdas 0 · calls 171 · fan-in 0 · fan-out 0_

- _load_router() @L17  _Load setup/coordinator_env/router.py dynamically for isolated testing._
- _probe(models=None, online=None, offline=None) @L26  _Build a synthetic probe_ollama_hosts() result dict for unit tests._
- **class TestCoordinatorRouter** @L38 `(unittest.TestCase)`
    _Verify multi-host Ollama discovery, state visibility, cost ranking, and thinkin…_

### `tests/test_feature_allowlist` -- `tests/test_feature_allowlist.py`

_LOC~104 · funcs 3 · classes 0 · methods 0 · lambdas 0 · calls 69 · fan-in 0 · fan-out 1_

- _check(label, cond) @L17
- _f(path, status='modified', patch='', additions=0, deletions=0) @L22
- main() @L27

### `tests/test_fix_engine_retry_triggers` -- `tests/test_fix_engine_retry_triggers.py`

_LOC~143 · funcs 3 · classes 0 · methods 0 · lambdas 0 · calls 50 · fan-in 0 · fan-out 1_

- _load_ns() @L39
- _check(label, cond) @L57
- main() @L62

### `tests/test_llm_client_build_profile_threading` -- `tests/test_llm_client_build_profile_threading.py`

_LOC~111 · funcs 9 · classes 0 · methods 0 · lambdas 1 · calls 23 · fan-in 0 · fan-out 0_

- _load_ns() @L24
- _check(label, cond) @L75
- main() @L80

### `tests/test_llm_client_call_llm_wrapper` -- `tests/test_llm_client_call_llm_wrapper.py`

_LOC~85 · funcs 4 · classes 0 · methods 0 · lambdas 2 · calls 29 · fan-in 0 · fan-out 0_

- _load_call_llm(delegate, load_config=lambda : {}) @L16
- _check(label, cond) @L33
- main() @L38

### `tests/test_llm_client_entry_health` -- `tests/test_llm_client_entry_health.py`

_LOC~159 · funcs 3 · classes 0 · methods 0 · lambdas 0 · calls 70 · fan-in 0 · fan-out 0_

- _load_ns() @L25
- _check(label, cond) @L50
- main() @L55

### `tests/test_llm_migrate` -- `tests/test_llm_migrate.py`

_LOC~84 · funcs 3 · classes 0 · methods 0 · lambdas 0 · calls 34 · fan-in 0 · fan-out 1_

- _check(label, cond) @L14
- _base_config() @L19
- main() @L36

### `tests/test_lm_pr_summary` -- `tests/test_lm_pr_summary.py`

_LOC~68 · funcs 3 · classes 0 · methods 0 · lambdas 2 · calls 43 · fan-in 0 · fan-out 0_

- test_save_settings_keeps_selected_monitored_repositories() @L14  _Save active selections using monitored spelling, ignoring other repos._
- test_settings_picker_retains_opt_in_with_different_repo_case() @L26  _An existing opt-in must appear checked so saving Settings preserves it._
- test_repository_opt_in_does_not_fall_through(monkeypatch, opt_in, reply, expected) @L44  _A selected repo delegates placement; a failed request cannot use AB fallback._

### `tests/test_log_scan_requirements` -- `tests/test_log_scan_requirements.py`

_LOC~116 · funcs 4 · classes 1 · methods 1 · lambdas 7 · calls 37 · fan-in 0 · fan-out 0_

- _load_ns(call_llm_stub) @L24
- _check(label, cond) @L52
- main() @L57

### `tests/test_log_scan_webui_report_truncation` -- `tests/test_log_scan_webui_report_truncation.py`

_LOC~125 · funcs 3 · classes 0 · methods 0 · lambdas 0 · calls 52 · fan-in 0 · fan-out 0_

- _extract_exprs() @L31  _Pulls the _msg fallback assignment (the body's Error-line source) and_
- _check(label, cond) @L54
- main() @L59

### `tests/test_malformed_request_body` -- `tests/test_malformed_request_body.py`

_LOC~135 · funcs 4 · classes 0 · methods 0 · lambdas 0 · calls 88 · fan-in 0 · fan-out 0_

- _load() @L28
- _src_of(name, kind=ast.AsyncFunctionDef) @L45
- main() @L52

### `tests/test_merge_refusal` -- `tests/test_merge_refusal.py`

_LOC~142 · funcs 3 · classes 1 · methods 1 · lambdas 0 · calls 84 · fan-in 0 · fan-out 0_

- **class GithubException** @L36 `(Exception)`
- _load_refusal() @L43
- main() @L53

### `tests/test_openrouter_free_router` -- `tests/test_openrouter_free_router.py`

_LOC~124 · funcs 3 · classes 3 · methods 5 · lambdas 4 · calls 35 · fan-in 0 · fan-out 0_

- _load_fetch_models() @L21
- _check(label, cond) @L80
- main() @L85

### `tests/test_pr_panel_hold_api` -- `tests/test_pr_panel_hold_api.py`

_LOC~90 · funcs 5 · classes 0 · methods 0 · lambdas 3 · calls 35 · fan-in 0 · fan-out 7_

- held_panels(monkeypatch, tmp_path) @L20  _Create two unknown requests behind the authenticated acknowledgement API._
- test_panel_api_requires_confirmation_exact_marker_and_stopped_status(held_panels) @L54  _Acknowledgement never cancels work or discards the other panel's identity._
- test_panel_api_owner_write_failure_keeps_hold_until_explicit_retry(held_panels) @L79  _A crash between receipt removal and owner save cannot silently clear a hold._

### `tests/test_prior_failure_context` -- `tests/test_prior_failure_context.py`

_LOC~125 · funcs 3 · classes 0 · methods 0 · lambdas 0 · calls 61 · fan-in 0 · fan-out 0_

- _load() @L23
- _check(label, cond) @L40
- main() @L45

### `tests/test_process_issue_error_logging` -- `tests/test_process_issue_error_logging.py`

_LOC~85 · funcs 3 · classes 0 · methods 0 · lambdas 0 · calls 27 · fan-in 0 · fan-out 0_

- _check(label, cond) @L31
- _format_like_the_fix(e, repo_name, issue_num) @L36  _Mirrors fix_engine.py's process_single_issue except-block exactly._
- main() @L46

### `tests/test_provider_auth_classification` -- `tests/test_provider_auth_classification.py`

_LOC~178 · funcs 4 · classes 0 · methods 0 · lambdas 0 · calls 109 · fan-in 0 · fan-out 0_

- _load_auth() @L39
- _claude_block() @L55  _The live auth-detection source from _call_claude_cli-style handling._
- main() @L65

### `tests/test_qa_service_verify_empty_results` -- `tests/test_qa_service_verify_empty_results.py`

_LOC~148 · funcs 4 · classes 3 · methods 8 · lambdas 0 · calls 45 · fan-in 0 · fan-out 0_

- _load_ns() @L30
- _check(label, cond) @L91
- main() @L96

### `tests/test_queue_for_retry_stale` -- `tests/test_queue_for_retry_stale.py`

_LOC~108 · funcs 3 · classes 0 · methods 0 · lambdas 0 · calls 29 · fan-in 0 · fan-out 1_

- test_local_capacity_wait_retries_without_spending_review_retry_budget() @L24
- _check(label, condition) @L33
- main() @L39

### `tests/test_reopen_deleted_issue` -- `tests/test_reopen_deleted_issue.py`

_LOC~132 · funcs 3 · classes 1 · methods 1 · lambdas 0 · calls 85 · fan-in 0 · fan-out 0_

- _load() @L33
- **class _Exc** @L43 `(Exception)`
- main() @L50

### `tests/test_reviewer_json_repair` -- `tests/test_reviewer_json_repair.py`

_LOC~141 · funcs 3 · classes 0 · methods 0 · lambdas 0 · calls 67 · fan-in 0 · fan-out 0_

- _load() @L24
- _check(label, cond) @L41
- main() @L46

### `tests/test_self_undefined_names` -- `tests/test_self_undefined_names.py`

_LOC~59 · funcs 3 · classes 0 · methods 0 · lambdas 1 · calls 24 · fan-in 0 · fan-out 1_

- _own_modules() @L33
- test_ruff_is_actually_available() @L41  _Guard the guard: _run_ruff swallows a missing binary, so without this_
- test_no_undefined_names_in_own_source(path) @L52

### `tests/test_slow_request_log` -- `tests/test_slow_request_log.py`

_LOC~41 · funcs 4 · classes 0 · methods 0 · lambdas 1 · calls 21 · fan-in 0 · fan-out 0_

- _load_log_requests(logger) @L12
- _call(log_requests, delay) @L23
- test_slow_request_is_logged_with_route(caplog) @L33

### `check_unattended_mutation` -- `check_unattended_mutation.py`

_LOC~109 · funcs 2 · classes 0 · methods 0 · lambdas 0 · calls 19 · fan-in 2 · fan-out 0_

- _added_lines(patch) @L51  _Yield the text of every added ("+") line in a unified diff patch, without the "…_
- check_unattended_mutation(files) @L66  _files: PyGithub File objects from pr.get_files() (same list pr_review.py_

### `codebase_audit/dispatcher` -- `codebase_audit/dispatcher.py`

_LOC~126 · funcs 0 · classes 2 · methods 6 · lambdas 1 · calls 33 · fan-in 0 · fan-out 0_

- **class ClusterNode** @L18
    _Represents a single Ollama server node._
- **class MultiNodeDispatcher** @L43
    _Manages a pool of Ollama nodes, distributing inference tasks across them._

### `codebase_audit/engine` -- `codebase_audit/engine.py`

_LOC~159 · funcs 2 · classes 0 · methods 0 · lambdas 0 · calls 85 · fan-in 0 · fan-out 1_

- parse_json_response(raw_resp: str) -> Dict[str, Any] @L42
- audit_repository(repo_path: str, panels: Optional[List[str]]=None, nodes: Optional[List[str]]=None, model: str=DEFAULT_MODEL, db_path: str=DEFAULT_DB_PATH, reports_dir: str=DEFAULT_REPORTS_DIR) -> Dict[str, Any] @L60  _Runs a distributed multi-panel audit on a repository._

### `fix_progress` -- `fix_progress.py`

_LOC~163 · funcs 1 · classes 1 · methods 10 · lambdas 0 · calls 67 · fan-in 8 · fan-out 0_

- is_free_provider(provider, model=None, cost_tier=None) @L19  _True for zero-cost providers: OpenRouter :free, LM workers, local Ollama/LM Stu…_
- **class FixProgress** @L34
    _Track reached gates and shrinking test failures without retaining source or pro…_

### `tests/test_az_console` -- `tests/test_az_console.py`

_LOC~95 · funcs 2 · classes 0 · methods 0 · lambdas 0 · calls 79 · fan-in 0 · fan-out 1_

- _check(label, cond) @L18
- main() @L23

### `tests/test_batch_gemini_key` -- `tests/test_batch_gemini_key.py`

_LOC~37 · funcs 2 · classes 1 · methods 2 · lambdas 0 · calls 9 · fan-in 0 · fan-out 1_

- **class _Resp** @L9
    _Minimal stand-in for a requests.Response._
- test_gemini_submit_and_poll_send_key_in_header(monkeypatch) @L20  _Submit and poll put the key in x-goog-api-key, never the URL._

### `tests/test_claude_cli_build_profile` -- `tests/test_claude_cli_build_profile.py`

_LOC~136 · funcs 2 · classes 0 · methods 0 · lambdas 0 · calls 55 · fan-in 0 · fan-out 1_

- _check(label, condition) @L22
- main() @L28

### `tests/test_claude_cli_native_tools` -- `tests/test_claude_cli_native_tools.py`

_LOC~128 · funcs 2 · classes 0 · methods 0 · lambdas 0 · calls 62 · fan-in 0 · fan-out 1_

- _check(label, condition) @L16
- main() @L22

### `tests/test_feature_boundary` -- `tests/test_feature_boundary.py`

_LOC~135 · funcs 2 · classes 0 · methods 0 · lambdas 0 · calls 57 · fan-in 0 · fan-out 1_

- _check(label, condition) @L15
- main() @L21

### `tests/test_key_refresh_ordering` -- `tests/test_key_refresh_ordering.py`

_LOC~102 · funcs 2 · classes 0 · methods 0 · lambdas 0 · calls 12 · fan-in 0 · fan-out 0_

- _run_ui(scenario) @L13  _Run the actual settings handler against a small deterministic DOM._
- test_reversed_response_order_does_not_stale_the_key_list() @L95  _An older key-list response arriving after a newer one must not repaint stale st…_

### `tests/test_llm_perf_store` -- `tests/test_llm_perf_store.py`

_LOC~172 · funcs 2 · classes 0 · methods 0 · lambdas 0 · calls 92 · fan-in 0 · fan-out 1_

- _check(label, cond) @L15
- main() @L24

### `tests/test_local_repo_agent_crlf` -- `tests/test_local_repo_agent_crlf.py`

_LOC~30 · funcs 2 · classes 0 · methods 0 · lambdas 1 · calls 14 · fan-in 0 · fan-out 1_

- _call(name, arguments) @L7  _Make a local protocol tool request._
- test_crlf_multiline_edit_replays_end_to_end(tmp_path) @L12  _A multiline LF anchor edits a CRLF file and replays through parse_and_apply._

### `tests/test_log_analysis_json_extract` -- `tests/test_log_analysis_json_extract.py`

_LOC~129 · funcs 3 · classes 0 · methods 0 · lambdas 0 · calls 70 · fan-in 0 · fan-out 0_

- _load() @L27  _Extract the two helpers without importing log_scan (it pulls in requests,_
- main() @L42

### `tests/test_log_level_gating` -- `tests/test_log_level_gating.py`

_LOC~151 · funcs 3 · classes 1 · methods 1 · lambdas 2 · calls 61 · fan-in 0 · fan-out 0_

- _load() @L39
- main() @L62

### `tests/test_model_registry` -- `tests/test_model_registry.py`

_LOC~853 · funcs 4 · classes 0 · methods 0 · lambdas 5 · calls 480 · fan-in 0 · fan-out 2_

- _check(label, cond) @L15
- main() @L20

### `tests/test_verify_spoke_core_ignore` -- `tests/test_verify_spoke_core_ignore.py`

_LOC~26 · funcs 2 · classes 0 · methods 0 · lambdas 0 · calls 19 · fan-in 0 · fan-out 0_

- _load() @L9
- test_ignores_provisioned_lm_for_default_pytest() @L18

### `twin_sync` -- `twin_sync.py`

_LOC~132 · funcs 2 · classes 0 · methods 0 · lambdas 0 · calls 20 · fan-in 2 · fan-out 0_

- detect_twin_drift(repo_name: str, files: List[Any]) -> List[Dict[str, str]] @L12  _Check if a file in agent/src/ was changed without src/ (or vice versa),_
- mirror_twin_content(source_path: str, target_path: str, source_content: str) -> Dict[str, str] @L123  _Generate matching file update payload for the twin file._

### `.test_agentic_repo_tools/roundtrip/app` -- `.test_agentic_repo_tools/roundtrip/app.py`

_LOC~2 · funcs 1 · classes 0 · methods 0 · lambdas 0 · calls 0 · fan-in 0 · fan-out 0_

- target() @L1

### `codebase_audit/panels/security` -- `codebase_audit/panels/security.py`

_LOC~67 · funcs 1 · classes 0 · methods 0 · lambdas 0 · calls 0 · fan-in 0 · fan-out 0_

- build_user_prompt(slice_obj) -> str @L60

### `codebase_audit/panels/security_av2` -- `codebase_audit/panels/security_av2.py`

_LOC~61 · funcs 1 · classes 0 · methods 0 · lambdas 0 · calls 0 · fan-in 0 · fan-out 0_

- build_user_prompt(slice_obj) -> str @L54

### `codebase_audit/panels/skeptical` -- `codebase_audit/panels/skeptical.py`

_LOC~38 · funcs 1 · classes 0 · methods 0 · lambdas 0 · calls 0 · fan-in 0 · fan-out 0_

- build_user_prompt(slice_obj) -> str @L31

### `codebase_audit/panels/state_logic` -- `codebase_audit/panels/state_logic.py`

_LOC~40 · funcs 1 · classes 0 · methods 0 · lambdas 0 · calls 0 · fan-in 0 · fan-out 0_

- build_user_prompt(slice_obj) -> str @L33

### `codebase_audit/scenarios` -- `codebase_audit/scenarios.py`

_LOC~202 · funcs 0 · classes 1 · methods 0 · lambdas 0 · calls 16 · fan-in 0 · fan-out 0_

- **class AttackScenario** @L12

### `contract_guard` -- `contract_guard.py`

_LOC~103 · funcs 1 · classes 0 · methods 0 · lambdas 0 · calls 34 · fan-in 2 · fan-out 0_

- audit_wire_contract(files: List[Any]) -> List[Dict[str, Any]] @L20  _Audit changes to wire contracts, message constants, and payload dictionary sche…_

### `feature_checkpoint` -- `feature_checkpoint.py`

_LOC~77 · funcs 1 · classes 1 · methods 5 · lambdas 0 · calls 38 · fan-in 2 · fan-out 1_

- **class FeatureCheckpoint** @L9
    _Keep local edits, bounded agent history and guard position across capacity wait…_

### `perf_auditor` -- `perf_auditor.py`

_LOC~122 · funcs 1 · classes 0 · methods 0 · lambdas 0 · calls 32 · fan-in 2 · fan-out 0_

- audit_performance_hotpaths(files: List[Any]) -> List[Dict[str, Any]] @L15  _Audit files for performance hotpaths, blocking event loop calls, and loop ineff…_

### `pr_concierge` -- `pr_concierge.py`

_LOC~178 · funcs 1 · classes 0 · methods 0 · lambdas 0 · calls 3 · fan-in 2 · fan-out 0_

- generate_user_guidance(repo_name: str, pr_number: int, violation: Optional[str]=None, review_report: Optional[str]=None, attempts: int=0, max_attempts: int=3, changed_files: Optional[List[str]]=None) -> str @L12  _Generate developer-friendly markdown explaining guardrails, architectural conte…_

### `pr_review_retry` -- `pr_review_retry.py`

_LOC~62 · funcs 1 · classes 0 · methods 0 · lambdas 0 · calls 9 · fan-in 4 · fan-out 0_

- is_queued_for_retry_stale(prior_review, head_sha) @L22  _True when the LAST recorded review for this PR, at the SAME head_sha,_

### `probe_signatures` -- `probe_signatures.py`

_LOC~63 · funcs 1 · classes 0 · methods 0 · lambdas 0 · calls 4 · fan-in 2 · fan-out 0_

- looks_like_probe(path: str) -> bool @L46  _True when ``path`` matches a known external-scanner signature that none_

### `submission_store` -- `submission_store.py`

_LOC~510 · funcs 0 · classes 1 · methods 35 · lambdas 0 · calls 360 · fan-in 6 · fan-out 0_

- **class SubmissionStore** @L25
    _Atomically persist credentials and unexecuted patches in private files._

### `tests/test_login_redirect_boundary` -- `tests/test_login_redirect_boundary.py`

_LOC~57 · funcs 2 · classes 0 · methods 0 · lambdas 4 · calls 19 · fan-in 0 · fan-out 0_

- test_login_redirect_stays_local(monkeypatch, method, destination, expected) @L23  _Reject browser-normalized external URLs without breaking local navigation._

### `tests/test_parse_feedback_isolation` -- `tests/test_parse_feedback_isolation.py`

_LOC~50 · funcs 3 · classes 0 · methods 0 · lambdas 0 · calls 22 · fan-in 0 · fan-out 0_

- test_overlapping_callers_keep_independent_parser_feedback(tmp_path, first_empty) @L12  _Interleave a barren reply and rejected edit before the first caller reads feedb…_

### `tests/test_templates_no_hot_reload` -- `tests/test_templates_no_hot_reload.py`

_LOC~19 · funcs 1 · classes 0 · methods 0 · lambdas 0 · calls 5 · fan-in 0 · fan-out 1_

- test_old_process_keeps_its_loaded_template_after_disk_update() @L10

### `tests/test_view_contexts` -- `tests/test_view_contexts.py`

_LOC~13 · funcs 1 · classes 0 · methods 0 · lambdas 0 · calls 7 · fan-in 0 · fan-out 0_

- test_every_view_context_passes_state() @L5

### `.github/scripts/bump_version` -- `.github/scripts/bump_version.py`

_LOC~40 · funcs 0 · classes 0 · methods 0 · lambdas 0 · calls 28 · fan-in 0 · fan-out 0_


### `.test_agentic_repo_tools/enabled/x` -- `.test_agentic_repo_tools/enabled/x.py`

_LOC~1 · funcs 0 · classes 0 · methods 0 · lambdas 0 · calls 0 · fan-in 0 · fan-out 0_


### `codebase_audit` -- `codebase_audit/__init__.py`

_LOC~8 · funcs 0 · classes 0 · methods 0 · lambdas 0 · calls 0 · fan-in 3 · fan-out 0_


### `codebase_audit/boundary_tests` -- `codebase_audit/boundary_tests/__init__.py`

_LOC~1 · funcs 0 · classes 0 · methods 0 · lambdas 0 · calls 0 · fan-in 0 · fan-out 0_


### `codebase_audit/config` -- `codebase_audit/config.py`

_LOC~47 · funcs 0 · classes 0 · methods 0 · lambdas 0 · calls 23 · fan-in 0 · fan-out 0_


### `codebase_audit/panels` -- `codebase_audit/panels/__init__.py`

_LOC~5 · funcs 0 · classes 0 · methods 0 · lambdas 0 · calls 0 · fan-in 0 · fan-out 1_


### `orkers` -- `orkers.py`

_LOC~0 · funcs 0 · classes 0 · methods 0 · lambdas 0 · calls 0 · fan-in 0 · fan-out 0_


### `tests/conftest` -- `tests/conftest.py`

_LOC~8 · funcs 0 · classes 0 · methods 0 · lambdas 0 · calls 0 · fan-in 0 · fan-out 0_


---
_End of map. 378 modules, 7553 definitions, 50452 call sites._
