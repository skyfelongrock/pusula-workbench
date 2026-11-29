# Research to iOS Project Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans. Implement only your owned files; root integrates and publishes.

**Goal:** Complete the research-to-new-iOS-project handoff, including generated CLAUDE.md and enforceable rule checks.

**Architecture:** A source-bound product planner feeds a deterministic native Xcode generator. A canonical Pusula.json drives instructions, spec and verifier configuration. Existing durable tasks and development acceptance remain authoritative.

**Tech Stack:** Python 3.11+ standard library, SQLite, Git, official Claude CLI, SwiftUI/XCTest templates.

**Spec:** docs/superpowers/specs/2026-11-30-app-bootstrap-design.md

## Global Constraints

- No runtime dependencies, no automatic Actions run or re-enable, no credential/data publication.
- At most 3 attempts per model task; valid negative critique remains final evidence.
- Real research is US iPhone; synthetic fixtures require explicit acknowledgement.
- No Swift/Xcode execution claim from Linux structural checks.
- Mandatory rules cannot be removed; protected acceptance inputs cannot be edited by the worker.
- All generated paths are fixed template paths; never overwrite unrelated destination contents.

## Review Focus

- Current accepted task is not necessarily a positive critique: Task 2 rejects negative/partial research.
- Old report or expired source cannot authorize a fresh app: Task 2 revalidates receipt and source dependencies.
- A changed CLAUDE.md or target/test settings must invalidate acceptance: Tasks 1, 3, 4 exercise drift.
- Interrupted export or repeated command must preserve user changes: Task 4 tests both cases.
- Version upgrade and incomplete simulator setup cannot look like successful build: Tasks 2 and 4 cover compatibility/configuration_required.

### Task 1: Canonical app contract and projections

**Owned files:** pusula/app_contract.py, tests/test_app_contract.py.

**Interfaces:**
- validate_app_config(config, *, require_destinations=False) -> list[str]. Exact schema in design.
- PRODUCT_PLAN_SCHEMA; validate_product_plan(plan, task_id=None, evidence_ids=None) -> list[str].
- unit_test_ids(plan) -> list[str]; LAYOUT_TEST_IDS tuple with the two design IDs.
- make_contract(bundle) -> dict. bundle has id, app_config, plan, review, source. source has id, binding, synthetic. Store the original accepted plan plus origin plan/research/opportunity IDs and source receipt hashes.
- validate_contract(contract, *, require_destinations=False) -> list[str]. Rules are a closed mandatory catalogue with fixed IDs/checks.
- render_claude(contract) -> str; spec_from_contract(contract) -> dict; verification_from_contract(contract) -> dict (empty destinations permitted in the projection but never registration).
- contract_files(contract) -> dict[str,str] for Pusula.json, CLAUDE.md, spec.json, verification.json.
- check_contract_files(project, *, require_destinations=False) -> list[str]. Recompute projections; contain paths and reject symlinks; does not execute tests or inspect PBX.

- [x] Write RED tests for malformed/empty/trivial plans, unmapped requirements, illegal app config, unknown/missing rules and edited instructions.
- [x] Implement bounded validators and deterministic projections. verification has project=<Name>.xcodeproj, scheme=<Name>, test_plan=Acceptance, expected_test_ids=unit+layout IDs, protected_paths=[Tests,UITests,Acceptance.xctestplan,CLAUDE.md,Pusula.json,spec.json,verification.json], timeout_seconds=300.
- [x] Verify tests exercise accepted/blocked consumer behavior; report scoped results. Root commits after integration.

### Task 2: Source-bound product planning

**Owned files:** pusula/product.py, tests/test_product.py.

**Consumes:** Task 1 app/plan validators; existing pipeline helpers via lazy imports to avoid cycles. Root owns policy.py and pipeline routers.

**Interfaces:**
- list_opportunities(store, research_workflow_id, *, allow_synthetic=False) -> list[dict]. Source bundle fields: id, binding, opportunity, dataset (selected batch), analysis_summary, limitations, review, synthetic. binding includes research_workflow_id,dataset_hash,batch_index,opportunity_index,opportunity_hash, analysis and review receipts (task_id,input_hash,policy_hash,output_hash,gates_hash).
- load_opportunity(store, research_workflow_id, opportunity_id, *, allow_synthetic=False, for_ai=False) -> dict.
- run_app_plan(store, research_workflow_id, opportunity_id, app_config, *, engine='claude', options=None, allow_synthetic=False, pause_after_plan=False, fresh=False, runtime=None, existing_workflow=None) -> result with status,workflow_id,plan_id,tasks. Status planned only for a supported current product critique, blocked for valid negative critique.
- load_app_plan(store, plan_id, *, for_ai=False) -> bundle {id,app_config,plan,review,source}.
- resume_app_plan(store, workflow) -> result; owning_app_plan(store, task) -> workflow ID after validation; app_plan_task_current(store, task) -> bool.

- [x] RED tests for negative/stale/incomplete research before calls, changed settings on resume, rejection retention, cached planning reuse, and synthetic consent.
- [x] Implement app_plan checkpoint and product_plan/product_review tasks using _run_task. Policies: product_plan=(OUTPUT-001,EVIDENCE-001,PLAN-001), product_review=(OUTPUT-001,REVIEW-001).
- [x] Review requires exact checked requirement IDs/test names, verdict supported, no blocking issue; completed negative review blocks creation without retry.
- [x] Demo only accepts the explicit synthetic fixture and generates substantive AppCore timer-presets source and useful behavioral tests. No real-data demo fallback.
- [x] Revalidate sources at first use/resume/reuse/export, and report test evidence. Do not edit shared pipeline/policy files.

### Task 3: Native Xcode project renderer and structural checker

**Owned files:** pusula/ios_project.py, tests/test_ios_project.py.

**Interfaces:** render_ios_files(app_config, plan) -> dict[str,str]; validate_ios_files(project, app_config, plan) -> list[str]. Consume unit_test_ids and LAYOUT_TEST_IDS once Task 1 exists; literal IDs in design are authoritative.

- [x] RED graph/cross-link tests catch missing app/test/UI target membership, wrong deployment/platform, missing test-plan target or skipped tests, unsafe string/path inputs.
- [x] Generate deterministic legacy PBX objectVersion56 graph, shared scheme, Acceptance.xctestplan, Sources/<Name>App.swift, ContentView.swift, AppCore.swift, Tests/ProductAcceptanceTests.swift, UITests/LayoutTests.swift. No shell phases or package dependencies.
- [x] PBX is parseable OpenStep; validate graph and mandatory settings while permitting legitimate added source files. Unit target hosted by app, UI target TEST_TARGET_NAME app; scheme and test-plan IDs match.
- [x] App displays product title and goal as an initial SwiftUI view. Stable accessibility element pusula.main-content. UI tests check visibility/frame at normal and accessibility Dynamic Type sizes; launcher environment PUSULA_ACCESSIBILITY_TEST=1 can set the latter in the template. Do not assert this proves all visual quality.
- [x] Validate generated formats locally and report that Xcode was not executed.

### Task 4: CLI, durable export, registration and acceptance integration

**Owned by root:** pusula/app_bootstrap.py, cli.py, pipeline.py, development.py, policy.py, __init__.py, pyproject.toml, tests/test_app_bootstrap.py, tests/test_app_integration.py, docs and examples.

- [x] Preserve v0.1 checkpoint identity with CHECKPOINT_VERSION, bump displayed/package version to0.2.0. Extend app_plan first-task mapping/resume/retry/status; maintain latest-research pointer only for actual research workflows.
- [x] Add ideas, plan-app, create-app, configure-app, check-app, demo-app commands. App name/bundle ID explicit for real planning; minimum_ios default17.0; destinations optional until configure. CLI returns actionable paths/next commands and never labels structural checks as passed Xcode tests.
- [x] Export accepted plans to a new output via staging and clean Git baseline. Refuse unrelated/existing edits, reuse exact exported baseline idempotently. Persist creation receipts; recover if registration follows an already installed unchanged export.
- [x] configure-app validates clean generated project, changes only generated contract projections for explicit destinations, commits a new baseline and registers; no simulated installed devices.
- [x] Register generated contracts only with a valid matrix. Pin contract and projections/test plan/tests, inject canonical instructions into the worker prompt, check contract+native structure before test execution/after tests/on receipt reuse. Legacy projects still work.
- [x] Test actual CLI full synthetic path, registration with explicit matrix, tampering/build gate blocking, version compatibility, directory reuse and independent project outputs.
- [x] Update Turkish README/FRIEND-TEST/APP-WORKFLOW/VERIFICATION and example commands. Run full suite, legacy demo, new demo, installed package smoke and scoped independent review.
- [ ] Publish reviewed tracked changes to master with a lease; verify sole Actions workflow still disabled and no new run.

## Execution notes

The user already authorized the described missing feature set and publication; no additional design approval is required. using-git-worktrees provides a separate feature checkout. Tasks 1–3 may run concurrently with disjoint owned files; root owns all shared integration edits. This explicit ownership satisfies the session's parallel delegation requirement while avoiding conflicting mutations. Agent reports and review evidence live under ignored .superpowers/v02. No implementation agent spawns other agents.
