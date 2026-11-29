# Pusula Workbench v0.1 specification

## Goal and authority

Implement the user's approved local Python + SQLite + official Claude Code architecture as a portable, testable first release. The friend can operate it from a terminal or Claude Code. Publication of this newly created project to a public GitHub repository is explicitly authorized. No credentials, conversation transcripts, real private project code, or paid data enter the repository.

## Required working behavior

1. Python 3.11+ and standard library only at runtime; `python3 -m pusula` works from a checkout without installation. macOS is the target for Claude + Xcode. Demo and core tests also run on Linux; Windows support is best effort and no POSIX-only success claim may hide unsupported behavior.
2. A synthetic demo requires no Claude account, API key, network, Xcode, or payment. It exercises the same persistent state machine and acceptance validators. Every synthetic artifact/report is visibly labeled; it cannot silently become live market evidence.
3. SQLite tasks/attempts/events; run-level OS file lock; no concurrent controller writers for a workspace. Interrupted running attempts become interrupted on the next invocation after exclusive lock acquisition; accepted tasks can be reused only for the same input/policy/spec and still-valid artifact hashes. No blind reset or cleaning of a user's repository.
4. Official unmodified `claude -p` launched as argv with shell=False. Research is read-only; development can Read/Glob/Grep/Edit/Write in a dedicated candidate checkout, no Bash/Agent/MCP. Explicit IDs, JSON Schema, live NDJSON logs, stdout/stderr, PID record, timeout, graceful interruption and process group termination on POSIX. No token extraction, custom login, bypass-permissions, silent API-key charging, or model-provider fallback.
5. The external supervisor owns acceptance. Parse real result envelopes and required fields, reject is_error, missing/malformed output, nonzero exit, permission denials, model status blocked, stale snapshots, nonexistent evidence IDs, missing tests, skipped required tests, unknown validators. A prose PASS cannot accept a task. Semantic truth and app-market success are not guaranteed by structural checks; final product approval is explicit human review.
6. Research: US/iPhone English scope; Apple catalog collector (catalog search order is NEVER organic rank), explicit JSON data import with provenance and AI-use consent fields, synthetic sample, structured Claude analysis, claim/evidence validation, separate independent critique task, Markdown + JSON + HTML report, rolling 7/30 day history that refuses incomplete periods. Paid ASO providers are extension points, not fabricated integrations.
7. Development: project registration with a pinned policy + task specification, dedicated Git candidate checkout, a bounded Claude repair loop, fresh real unit/Xcode verification, exact test IDs and required destination checks, receipts bound to commit/content/spec/policy hashes, outcome ready_for_review rather than auto-publish. The user opts into a project and test configuration locally. Includes a small stdlib demo project for exercising real tests; no claim of an actual iOS app built in Linux.
8. New projects inherit mandatory unit-test/evidence rules. Unknown/missing mandatory gates block. Policy/spec changes are explicit re-registration with a new run; workers cannot weaken the pinned gate by editing a candidate file. Host is trusted single-user; same-account filesystem access is NOT an OS security boundary. Production sandbox/account separation is documented as further hardening.
9. Logs, receipts and data persist locally. Data imports reject unsafe paths/URLs and malformed/nonfinite values. HTML reports escape untrusted strings. No automatic GitHub Actions, publication, telemetry, or paid calls.
10. Friendly Turkish README and a copy/paste friend test guide, source links and limitations, doctor command, example configs, reproducible unittest suite, actual verification report. No API/Claude/Xcode live test is claimed unless executed.

## Initial budgets

At most 3 attempts per task (initial + 2 repairs), default wall timeout 300 seconds for Claude (configurable), one writer/controller per workspace, at most 1 Claude task at a time in v0.1. Budget flags are estimates, not billing guarantees. Interrupted work consumes an attempt; a capped task becomes blocked and retains all evidence.

## Interface contracts

Runtime module is independent of Store. `RuntimeResult` carries `output: dict | None`, `session_id: str | None`, `error: str | None`, `error_kind: str | None`, `retryable: bool`, `exit_code: int`, `cost_usd: float | None`, `timed_out: bool = False`. `ClaudeRuntime(executable='claude', model='sonnet', timeout_seconds=300, max_turns=12, max_budget_usd=None, mode='research', allow_api_key=False)` exposes `run(prompt, *, cwd: Path, schema: dict, log_dir: Path, session_id=None, heartbeat=None, on_start=None) -> RuntimeResult`. on_start(pid) is called once after spawn; heartbeat() periodically. Schema validation beyond Claude's output shape is performed by task-specific validators in the supervisor. Result errors never raise SystemExit.

State DB records task kind, spec/input/policy hashes, mode, attempts and output hashes; IDs are generated internally. One task can be retried without accepting/re-running predecessors whose artifacts remain valid. A failed independent research review produces a review-needed report and never a validated opportunity recommendation.

Research schemas and verifier contracts will be frozen in their owning implementation task and shared before consumers are written. Fixtures are explicitly synthetic or protocol fixtures; no fabricated live measurements.
