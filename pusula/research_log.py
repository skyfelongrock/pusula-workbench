"""Build an exportable diagnostic log from durable research records."""

import platform
from collections import Counter, defaultdict

from . import __version__
from .app_bootstrap import latest_research_id
from .io import read_json, utc_now, within
from .pipeline import load_workflow, task_summary


_ERROR_CODES = frozenset({
    "api_key_opt_in", "authentication", "claude_error", "configuration", "context_limit", "executable",
    "interrupted", "output_limit", "permission_denied", "process_cleanup", "process", "protocol", "quota",
    "refusal", "timeout", "OSError", "ValueError", "RuntimeError",
})


def _local_metadata(directory, filename, default):
    try:
        return read_json(within(directory, directory / filename), max_bytes=256_000)
    except (OSError, ValueError):
        return default


def _attempt_entry(store, task, attempt, include_notes):
    entry = {key: attempt[key] for key in ("number", "status", "started_at", "finished_at")}
    entry["writer_uncertain"] = bool(attempt["writer_uncertain"])
    try:
        directory = within(store.workspace, store.workspace / attempt["log_dir"])
    except (OSError, ValueError):
        return {**entry, "error_code": "attempt_path_invalid"}
    for filename, fields in (("context.json", ("prompt_bytes", "prompt_limit_bytes")),
                             ("runtime.json", ("exit_code",))):
        record = _local_metadata(directory, filename, {})
        if isinstance(record, dict):
            entry.update({key: record[key] for key in fields if type(record.get(key)) is int})
    gates = _local_metadata(directory, "gates.json", [])
    failed = sorted({rule for rule in task["policy"]["required_rules"] if isinstance(gates, list) and
                     any(isinstance(gate, dict) and gate.get("rule_id") == rule and gate.get("passed") is False
                         for gate in gates)})
    if failed:
        entry["failed_rules"] = failed
    if detail := attempt["error"]:
        prefix = detail.partition(":")[0]
        if attempt["status"] == "interrupted" or detail.startswith("Interrupted by user"):
            entry["error_code"] = "interrupted"
        else:
            entry["error_code"] = prefix if prefix in _ERROR_CODES else "validation" if failed else "attempt_error"
        if include_notes:
            entry["error_note"] = detail[:800]
    return entry


def _task_entry(store, task, batch, include_notes, *, source_current=True):
    current = task_summary(store, task)
    status = current["status"] if source_current else "stale"
    entry = {"stage": task["kind"], "batch_number": batch, "status": status, "task_id": task["id"],
             "attempts": [_attempt_entry(store, task, attempt, include_notes) for attempt in store.attempts(task["id"])]}
    if status != "accepted":
        return entry
    output = store.output(task["id"])
    if task["kind"] == "analysis":
        entry.update(decision=output["decision"], claims=len(output["claims"]), opportunities=len(output["opportunities"]),
                     limitations=len(output["limitations"]),
                     counterevidence_references=sum(len(idea["counterevidence_ids"]) for idea in output["opportunities"]))
        if include_notes:
            entry["notes"] = {"limitations": [value[:600] for value in output["limitations"][:8]],
                              **{field: [value[:600] for idea in output["opportunities"] for value in idea[field]][:8]
                                 for field in ("uncertainties", "next_validation")}}
    else:
        entry.update(verdict=output["verdict"], issue_counts=dict(Counter(issue["severity"] for issue in output["issues"])))
        if include_notes:
            entry["notes"] = [{"severity": issue["severity"], "description": issue["description"][:600]}
                              for issue in output["issues"][:8]]
    return entry


def research_log(store, workflow_id=None, *, include_notes=False):
    """Use allowlisted fields so the normal export never copies untrusted text."""
    log = {"schema_version": 1, "pusula_version": __version__, "platform": platform.system(),
           "python_version": platform.python_version(), "exported_at": utc_now(), "includes_notes": include_notes}
    latest = store.latest_research_preflight() if workflow_id is None else None
    if latest and latest["event"] == "research_preflight_failed":
        preflight = {"stage": "preflight", "status": "failed", "at": latest["at"],
                     "error_code": latest["data"]["error_code"]}
        if include_notes:
            preflight["error_note"] = latest["data"]["detail"][:800]
        return {**log, "workflow_id": None, "result": "blocked", "steps": [preflight]}

    workflow_id = workflow_id or (latest["data"]["workflow_id"] if latest else latest_research_id(store))
    workflow = load_workflow(store, workflow_id)
    if workflow["kind"] != "research":
        raise ValueError("Paylaşım günlüğü için bir araştırma akışı kimliği verin.")
    batches = defaultdict(list)
    for task in store.tasks(workflow_id):
        if task["kind"] in {"analysis", "review"}:
            batches[task["input"]["batch_index"] + 1, task["kind"]].append(task)

    first = batches.get((1, "analysis"), [])
    first_id = workflow.get("task_id") or (first[0]["id"] if first else None)
    events = store.events(first_id) if first_id else []
    preflight = next((event for event in reversed(events) if event["event"] == "research_preflight_checked"), None)
    plan = preflight["data"]["plan"] if preflight else None
    steps = [{"stage": "preflight", "status": "passed", "at": preflight["at"]} if preflight
             else {"stage": "preflight", "status": "unrecorded"}]
    if plan:
        log.update(coverage=plan["coverage"], batch_plan=plan["batches"], batch_bytes=plan["batch_bytes"])
    planned = len(plan["batches"]) if plan else max((number for number, _ in batches), default=1)
    for batch in range(1, planned + 1):
        analysis = batches[batch, "analysis"]
        for stage in ("analysis", "review"):
            tasks = batches[batch, stage]
            if not tasks:
                steps.append({"stage": stage, "batch_number": batch, "status": "pending"})
                continue
            task = tasks[-1]
            source_current = stage == "analysis" or (
                analysis and analysis[-1]["artifact_valid"] and
                task["input"]["analysis_output_hash"] == analysis[-1]["output_hash"]
            )
            entry = _task_entry(store, task, batch, include_notes, source_current=source_current)
            if len(tasks) > 1:
                entry["previous_tasks"] = [_task_entry(store, old, batch, include_notes, source_current=False)
                                           for old in tasks[:-1]]
            steps.append(entry)

    terminal = next((event for event in reversed(events) if event["seq"] > (preflight["seq"] if preflight else 0)
                     and event["event"] in {"research_reported", "research_report_failed", "research_paused"}), None)
    report = {"stage": "report", "status": "pending"}
    result = "incomplete"
    if terminal:
        if terminal["event"] == "research_reported":
            report.update(status="written", at=terminal["at"])
            result = terminal["data"]["status"]
        elif terminal["event"] == "research_report_failed":
            report.update(status="failed", at=terminal["at"], error_code=terminal["data"]["error_code"])
            if include_notes:
                report["error_note"] = terminal["data"]["detail"][:800]
            result = "blocked"
        else:
            result = "paused"
    if any(step["status"] in {"blocked", "stale"} for step in steps):
        result = "blocked"
    return {**log, "workflow_id": workflow_id, "mode": workflow["engine"], "result": result,
            "steps": [*steps, report]}
