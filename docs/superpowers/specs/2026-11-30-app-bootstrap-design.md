# Research to iOS project — v0.2

## Authorized goal

The user explicitly requested implementation of the missing link described in the preceding scope explanation: accepted research -> selected opportunity -> product plan -> native iOS project -> project-specific CLAUDE.md and executable rule checks -> existing development/verification loop. This is an implementation request, not a request for another approval round. Publish the finished change to the existing master branch. Keep the existing GitHub Actions workflow disabled; do not rerun it.

## Approach and constraints

Extend the existing Python standard-library application. Use the official Claude CLI for a bounded product-planning task and a separate critique. Generate a native legacy Xcode project deterministically; no XcodeGen dependency or guessed simulator UDIDs. Markdown instructions and verification settings derive from one Pusula.json contract. Arbitrary Markdown is not treated as executable policy. Unsupported rule kinds block validation.

Alternatives considered: generating every project file freely with an agent would make the initial test/policy boundary hard to audit; requiring XcodeGen would add an installation prerequisite. Use a fixed, validated SwiftUI project template with product-specific Foundation logic and behavioral XCTest bodies from the accepted plan. A template's existence is not a passing iOS build.

Python 3.11+, no runtime dependencies, US iPhone scope, default minimum iOS 17.0. Live model work retains the existing credentials, permissions, process ownership, attempt limits and logs. macOS/Xcode cannot be executed on this Linux host. Synthetic demos stay explicit. Live Claude or native compile success must not be claimed from protocol fixtures or structural checks.

## Data contracts

App configuration has exactly name, bundle_id, minimum_ios, destinations. Name is an ASCII Swift module identifier (2..40 letters/digits, starting with a letter). Bundle ID is a non-wildcard reverse-DNS identifier. minimum_ios is numeric major.minor >=17.0. destinations can initially be empty; a configured matrix requires at least two explicit iPhone names and two distinct numeric iOS versions at or above the floor. Each destination uses platform=iOS Simulator,name=...,OS=...; never latest or fabricated real-device claims.

Product output has exactly task_id, status, title, goal, target_user, rationale, evidence_ids, requirements, core_source, acceptance_tests, constraints, manual_checks. status is reported_complete/blocked. Requirements have id, description, test_names. Acceptance tests have name and body. Names start with test and contain ASCII identifier characters. At most 12 requirements and 12 tests, each test body <=3000 characters, core_source <=20000, serialized plan <=60000. Every requirement maps to declared tests; every test maps to a requirement. No skipped/expected-failure or unconditional-failure placeholders or generic satisfies(requirementID) completion checks. Core source defines AppCore using Foundation; test wrappers are generator-owned ProductAcceptanceTests XCTest methods. Structural checks do not prove semantic test quality; the independent critique must check that.

Product critique has task_id, status, verdict (supported/needs_more_data/rejected), summary, checked_requirements, checked_tests, issues (severity/message). Every requirement and test must be reviewed. Valid negative critiques are retained once and block creation, not retried until positive.

An opportunity is loaded from the current accepted analysis and critique tasks of a pinned research workflow, never the rendered report. Require complete batch coverage, decision=investigate, verdict=supported, no blocking critique, valid source/consent/retention and current output/gate hashes. Its ID binds the source receipts and opportunity position/content. Plan creation, reuse, resume and scaffold export revalidate these dependencies.

The package becomes 0.2.0. Separate CHECKPOINT_VERSION='0.1.0' from package version so existing compatible research workflows remain usable. New app_plan workflows use product_plan as their first task and pin effective source, app configuration, model and billing settings. Extend targeted resume/retry and status dependency checks.

## Generated application

Files: Pusula.json (canonical contract), CLAUDE.md, spec.json, verification.json, README.md, .gitignore, <Name>.xcodeproj/project.pbxproj, a shared <Name> scheme, Acceptance.xctestplan, Sources/<Name>App.swift, Sources/ContentView.swift, Sources/AppCore.swift, Tests/ProductAcceptanceTests.swift, UITests/LayoutTests.swift.

The project includes app, unit-test and UI-test targets. Fixed layout tests are LayoutTests/testMainContentFitsDefaultSize() and LayoutTests/testMainContentFitsAccessibilitySize(). They check the named main content on each configured simulator and a large Dynamic Type configuration. They are smoke checks, not a proof of every screen's design quality. Product tests assert actual domain behavior. The starter view is developed further by the existing build command.

Mandatory contract rule checks: claude_sync, spec_sync, required_tests, ios_matrix, layout_tests, xcode_structure. Each has a fixed mandatory ID. Unknown, duplicated or missing mandatory rules fail. The canonical contract, projected spec/config/instructions, acceptance test sources and test plan are protected at registration. The PBX graph can evolve, but required targets, sources, deployment settings and test-plan connections must still validate before acceptance. Existing project registration without a Pusula contract remains supported.

Creation uses a fresh staging directory and a clean local Git baseline. Never overwrite an existing unrelated output or user modifications. Identical completed creation can resume idempotently, including after a stop before registration. Store export results outside the new source project. Empty simulator configuration returns configuration_required with real generated files; it cannot register/build or report an iOS test pass. configure-app writes only generated configuration/instruction files in a clean, valid generated project, commits the explicit new baseline and registers it. Reconfiguration creates a new registration. check-app distinguishes structural contract validity from unexecuted Xcode tests.

## User flow

ideas lists eligible source-bound opportunities. plan-app selects one and runs planning/critique; --pause-after-plan supports a checkpoint demo. create-app exports the accepted plan, optionally with explicit simulator destinations. configure-app binds/rebinds the Mac's destinations and registers. check-app reports contract and structure violations. Existing build/verify then operate on the registered app with contract checks integrated into acceptance.

demo-app runs the full synthetic research -> planning -> review -> native project -> contract-check path without Claude or Xcode. It creates an irregular-shift timer-presets example matching the current research demo, not a fabricated market conclusion. The generated app includes actual Swift source/test files; the demo reports their execution as unverified.

## Acceptance

Tests must catch rejected/stale research before model invocation; changed plan settings on resume; synthetic mixing; malformed/trivial/mis-mapped test contracts; unknown/missing rules; instruction drift; native project graph/test-plan drift; existing-output protection; interruption/idempotent export; missing simulator matrix; contract tampering during existing development; and compatibility with v0.1 research. Run the full suite and old demo, plus the new demo and installed-package smoke. Independently review the integration. Publish only tracked source/docs/tests, and verify Actions remains disabled with no new runs.
