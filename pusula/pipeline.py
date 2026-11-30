"""Bounded research and development orchestration; all acceptance stays here."""

import re
import time
import uuid
from collections import Counter
from pathlib import Path

from . import CHECKPOINT_VERSION
from .catalog import save_dataset
from .development import (DEVELOPMENT_SCHEMA, development_prompt, load_project,
                          prepare_candidate, protected_baseline_errors, validate_development_output)
from .io import canonical_json, digest, file_digest, read_json, within, write_json
from .policy import GateResult, make_policy
from .reports import render_report
from .research import (ANALYSIS_SCHEMA, DEFAULT_BATCH_BYTES, MAX_RESEARCH_PROMPT_BYTES,
                       MAX_REVIEW_ANALYSIS_BYTES, REVIEW_SCHEMA, analysis_prompt, demo_analysis,
                       demo_review, evidence_coverage, review_prompt, split_dataset, validate_analysis,
                       validate_dataset, validate_review)
from .runtime import ClaudeRuntime
from .verify import candidate_fingerprint, receipt_is_current, verify_candidate


DEFAULT_OPTIONS = {"executable": "claude", "model": "sonnet", "timeout_seconds": 300,
                   "max_turns": 12, "max_budget_usd": None, "allow_api_key": False}


def task_summary(store, task):
    current = task["status"] == "accepted" and task["artifact_valid"]
    if current and task["kind"] in {"product_plan", "product_review"}:
        from .product import app_plan_task_current
        current = app_plan_task_current(store, task)
    if current and task["kind"] == "development":
        try:
            output = store.output(task["id"])
            manifest = load_project(store.workspace, task["input"]["project_id"])
            current = receipt_is_current(output["verification"], Path(task["input"]["candidate"]),
                                         task["input"]["bindings"])
            current = current and _bindings(manifest) == task["input"]["bindings"]
            current = current and not protected_baseline_errors(manifest, Path(task["input"]["candidate"]))
        except (KeyError, ValueError, OSError):
            current = False
    return {"task_id": task["id"], "kind": task["kind"], "mode": task["mode"],
            "status": "stale" if task["status"] == "accepted" and not current else task["status"],
            "current": current, "attempt_count": task["attempt_count"],
            "last_error": task["last_error"]}


def _save_checkpoint(store, workflow):
    write_json(store.workspace / "workflows" / (workflow["id"] + ".json"), workflow)
    write_json(store.workspace / "latest-run.json", {"workflow_id": workflow["id"]})
    if workflow["kind"] == "research":
        write_json(store.workspace / "latest-research.json", {"workflow_id": workflow["id"]})


def _check_task(task, kind, inputs, mode, policy):
    if (task["kind"] != kind or task["mode"] != mode
            or digest(inputs) != task["input_hash"] or digest(task["input"]) != task["input_hash"]
            or digest(policy) != task["policy_hash"] or digest(task["policy"]) != task["policy_hash"]):
        raise ValueError("Resume task differs from its pinned input or policy")


def load_workflow(store, workflow_id):
    if not isinstance(workflow_id, str) or not re.fullmatch(r"[0-9a-f]{24}", workflow_id):
        raise ValueError("Invalid workflow ID")
    path = within(store.workspace, store.workspace / "workflows" / (workflow_id + ".json"))
    workflow = read_json(path)
    if not isinstance(workflow, dict) or workflow.get("id") != workflow_id:
        raise ValueError("Workflow checkpoint ID differs from its filename")
    spec = {k: v for k, v in workflow.items() if k not in ("id", "task_id")}
    if digest(spec)[:24] != workflow_id or workflow.get("engine_version") != CHECKPOINT_VERSION:
        raise ValueError("Workflow checkpoint content or engine version differs from its ID")
    first_kinds = {"research": "analysis", "development": "development", "app_plan": "product_plan"}
    if workflow.get("kind") not in first_kinds:
        raise ValueError("Unknown workflow kind")
    if workflow["kind"] in {"development", "app_plan"} or "task_id" in workflow:
        task_id = workflow.get("task_id")
        if not isinstance(task_id, str) or not re.fullmatch(r"[0-9a-f]{32}", task_id):
            raise ValueError("Missing or invalid checkpoint task ID. Start the workflow again.")
        task = store.task(task_id)
        first_kind = first_kinds[workflow["kind"]]
        if task["kind"] != first_kind or task["input"].get("workflow_id") != workflow_id:
            raise ValueError("Checkpoint task belongs to another workflow")
    return workflow


def load_last_workflow(store):
    pointer = read_json(store.workspace / "latest-run.json")
    if not isinstance(pointer, dict) or set(pointer) != {"workflow_id"}:
        raise ValueError("Invalid workflow pointer")
    return load_workflow(store, pointer["workflow_id"])


def _check_spec(specification, workflow):
    if "fresh_id" in workflow:
        specification = {**specification, "fresh_id": workflow["fresh_id"]}
    if digest(specification)[:24] != workflow["id"]:
        raise ValueError("Effective run settings differ from the workflow checkpoint")


def _process_callbacks(store, task_id, attempt_id):
    return {"on_start": lambda pid: store.record_process(task_id, attempt_id, pid),
            "heartbeat": lambda: store.heartbeat(task_id, attempt_id)}


def _run_task(store, kind, inputs, engine, options, schema, prompt_fn, demo_fn, gate_fn,
              *, cwd=None, runtime=None, task_id=None, policy=None):
    policy = policy or make_policy(kind)
    task = store.task(task_id) if task_id is not None else store.ensure_task(kind, inputs, policy, engine)
    _check_task(task, kind, inputs, engine, policy)
    if task["status"] == "accepted":
        if not task_summary(store, task)["current"]:
            return task, None
        return task, store.output(task["id"])
    worker = runtime or (ClaudeRuntime(**options, mode="develop" if kind == "development" else "research")
                         if engine == "claude" else None)
    while task["status"] == "queued":
        attempt = store.claim(task["id"])
        log_dir = store.workspace / attempt["log_dir"]
        feedback = (task.get("last_error") or "")[:4000]
        callbacks = _process_callbacks(store, task["id"], attempt["id"])
        try:
            write_json(log_dir / "task.json", {"id": task["id"], "input": inputs,
                                              "policy": task["policy"], "attempt": attempt["number"]})
            if engine == "demo":
                output = demo_fn(task["id"])
                write_json(log_dir / "demo-output.json", output)
            else:
                prompt = prompt_fn(task["id"], feedback)
                if kind in {"analysis", "review"}:
                    prompt_bytes = len(prompt.encode("utf-8"))
                    limit = MAX_RESEARCH_PROMPT_BYTES if "batch_bytes" in inputs else None
                    write_json(log_dir / "context.json", {"prompt_bytes": prompt_bytes, "prompt_limit_bytes": limit,
                               "batch_number": inputs["batch_index"] + 1, "stage": kind})
                    if limit is not None and prompt_bytes > limit:
                        task = store.fail(task["id"], attempt["id"],
                                          f"context_limit: research prompt needs {prompt_bytes} bytes; limit is {limit}")
                        continue
                response = worker.run(prompt, cwd=Path(cwd or log_dir),
                                      schema=schema, log_dir=log_dir,
                                      **callbacks)
                store.record_runtime(task["id"], attempt["id"], response.session_id, response.cost_usd)
                if response.error or response.output is None:
                    task = store.fail(task["id"], attempt["id"],
                                      f"{response.error_kind}: {response.error or 'No structured output'}",
                                      retryable=response.retryable)
                    if task["status"] == "queued":
                        time.sleep(min(2 ** (attempt["number"] - 1), 4))
                    continue
                output = response.output
            gates, accepted_output = gate_fn(task["id"], output, log_dir, callbacks)
            task = store.complete(task["id"], attempt["id"], accepted_output, gates)
        except KeyboardInterrupt:
            store.fail(task["id"], attempt["id"], "Interrupted by user; partial work retained", retryable=True)
            raise
        except (OSError, ValueError, RuntimeError) as exc:
            task = store.fail(task["id"], attempt["id"], f"{type(exc).__name__}: {exc}", retryable=False)
    return task, store.output(task["id"]) if task["status"] == "accepted" else None


class ResearchPreflightError(ValueError):
    def __init__(self, message, *, code="dataset_validation"):
        super().__init__(message)
        self.code = code


def prepare_research(dataset, *, engine, allow_synthetic, max_batches, batch_bytes):
    errors = validate_dataset(dataset, allow_synthetic=allow_synthetic, for_ai=True)
    if errors:
        remainder = f"; {len(errors) - 8} more errors" if len(errors) > 8 else ""
        raise ResearchPreflightError("; ".join(errors[:8]) + remainder)
    if engine not in {"demo", "claude"} or engine == "demo" and not dataset["synthetic"]:
        raise ResearchPreflightError("Demo engine only accepts explicitly synthetic data", code="engine_policy")
    try:
        batches = split_dataset(dataset, max_bytes=batch_bytes)
    except ValueError as exc:
        raise ResearchPreflightError(str(exc), code="batch_size") from exc
    if type(max_batches) is not int or not 1 <= max_batches <= 100 or len(batches) > max_batches:
        raise ResearchPreflightError(f"Dataset requires {len(batches)} batches; --max-batches={max_batches}. "
                                     "Reduce input or explicitly raise the limit (1–100).", code="batch_count")
    plan = {"batch_bytes": batch_bytes, "coverage": evidence_coverage(dataset),
            "batches": [{"number": index, "observations": len(batch["observations"]),
                         "evidence_bytes": len(canonical_json(batch).encode("utf-8")),
                         "metrics": dict(Counter(row["metric"] for row in batch["observations"]))}
                        for index, batch in enumerate(batches, 1)],
            "planned_model_calls": len(batches) * 2 if engine == "claude" else 0,
            "prompt_limit_bytes": MAX_RESEARCH_PROMPT_BYTES if batch_bytes is not None else None,
            "review_analysis_limit_bytes": MAX_REVIEW_ANALYSIS_BYTES if batch_bytes is not None else None}
    return batches, plan


def research_task_inputs(workflow, index, batch):
    inputs = {"workflow_id": workflow["id"], "batch_index": index, "dataset": batch,
              "options": workflow["options"], "engine_version": workflow["engine_version"]}
    if "batch_bytes" in workflow:
        inputs["batch_bytes"] = workflow["batch_bytes"]
    return inputs


def run_research(store, dataset, *, engine="claude", options=None, allow_synthetic=False,
                 max_batches=8, batch_bytes=DEFAULT_BATCH_BYTES, pause_after_analysis=False,
                 fresh=False, runtime=None, existing_workflow=None):
    options = {**DEFAULT_OPTIONS, **(options or {})}
    if existing_workflow is not None:
        workflow = load_workflow(store, existing_workflow["id"])
        batch_bytes = workflow.get("batch_bytes")
    batches, plan = prepare_research(dataset, engine=engine, allow_synthetic=allow_synthetic,
                                    max_batches=max_batches, batch_bytes=batch_bytes)
    data_path = save_dataset(store.workspace, dataset)
    spec = {"kind": "research", "engine_version": CHECKPOINT_VERSION, "engine": engine, "options": options,
            "dataset_path": str(data_path.relative_to(store.workspace)), "dataset_hash": file_digest(data_path),
            "allow_synthetic": allow_synthetic, "max_batches": max_batches}
    if batch_bytes is not None:
        spec["batch_bytes"] = batch_bytes
    if fresh:
        spec["fresh_id"] = uuid.uuid4().hex
    if existing_workflow is not None:
        _check_spec(spec, workflow)
    else:
        workflow = {**spec, "id": digest(spec)[:24]}
    plan["workflow_id"] = workflow["id"]
    analyses, reviews, summaries = [], [], []
    for index, batch in enumerate(batches):
        inputs = research_task_inputs(workflow, index, batch)

        if index == 0:
            policy = make_policy("analysis")
            if existing_workflow is not None:
                if "task_id" in workflow:
                    first = store.task(workflow["task_id"])
                else:
                    # v0.1 research files did not store the first analysis ID.
                    first = store.find_task("analysis", inputs, policy, engine)
                _check_task(first, "analysis", inputs, engine, policy)
            else:
                first = store.ensure_task("analysis", inputs, policy, engine)
                workflow["task_id"] = first["id"]
                _save_checkpoint(store, workflow)
            store.event(first["id"], "research_preflight_checked", {"workflow_id": workflow["id"], "plan": plan})

        def analysis_gates(task_id, output, log_dir, callbacks):
            validation = validate_analysis(output, batch, task_id)
            if not validation and batch_bytes is not None:
                size = len(canonical_json(output).encode("utf-8"))
                if size > MAX_REVIEW_ANALYSIS_BYTES:
                    validation.append(f"Analysis needs {size} bytes; the critique handoff allows "
                                      f"{MAX_REVIEW_ANALYSIS_BYTES} UTF-8 bytes. Shorten claims and descriptions "
                                      "while retaining evidence IDs, uncertainty and counterevidence.")
            data_errors = validate_dataset(batch, allow_synthetic=allow_synthetic, for_ai=True)
            return [GateResult("OUTPUT-001", isinstance(output, dict) and output.get("status") == "reported_complete", "Structured completion status"),
                    GateResult("DATA-001", not data_errors, "; ".join(data_errors) or "US provenance and AI-use checks passed"),
                    GateResult("EVIDENCE-001", not validation, "; ".join(validation) or "Claim references and output contract checked")], output

        def prompt_for_analysis(task_id, feedback):
            prompt = analysis_prompt(task_id, batch, feedback)
            if batch_bytes is None:
                return prompt
            return (f"Keep analysis JSON under {MAX_REVIEW_ANALYSIS_BYTES} UTF-8 bytes for independent review. "
                    "Prefer concise claims and retain the evidence IDs, uncertainty and counterevidence.\n" + prompt)

        task, analysis = _run_task(store, "analysis", inputs, engine, options, ANALYSIS_SCHEMA,
                                   prompt_for_analysis,
                                   lambda task_id: demo_analysis(task_id, batch), analysis_gates, runtime=runtime)
        summaries.append(task_summary(store, task))
        if analysis is None:
            break
        analyses.append(analysis)
        if pause_after_analysis:
            store.event(first["id"], "research_paused", {})
            return {"status": "paused", "mode": engine, "workflow_id": workflow["id"], "tasks": summaries,
                    "research_plan": {**plan, "analyzed_batches": len(analyses), "reviewed_batches": len(reviews)},
                    "message": "Analysis is checkpointed. Run resume to continue without repeating it."}
        review_inputs = {**inputs, "analysis": analysis, "analysis_output_hash": task["output_hash"]}

        def review_gates(task_id, output, log_dir, callbacks):
            validation = validate_review(output, batch, analysis, task_id)
            return [GateResult("OUTPUT-001", isinstance(output, dict) and output.get("status") == "reported_complete", "Structured critique status"),
                    GateResult("REVIEW-001", not validation, "; ".join(validation) or "Independent critique references checked; negative verdict retained")], output

        review_task, review = _run_task(store, "review", review_inputs, engine, options, REVIEW_SCHEMA,
                                        lambda task_id, feedback: review_prompt(task_id, batch, analysis, feedback),
                                        lambda task_id: demo_review(task_id, batch, analysis), review_gates, runtime=runtime)
        summaries.append(task_summary(store, review_task))
        if review is None:
            break
        reviews.append(review)
    plan.update(analyzed_batches=len(analyses), reviewed_batches=len(reviews))
    try:
        report = render_report(store.workspace, dataset, analyses, reviews, summaries, research_plan=plan)
    except (OSError, ValueError) as exc:
        store.event(first["id"], "research_report_failed", {"error_code": type(exc).__name__, "detail": str(exc)})
        raise
    store.event(first["id"], "research_reported", {"status": report["status"]})
    return {"status": report["status"], "mode": engine, "workflow_id": workflow["id"], "report": report,
            "batches": len(batches), "tasks": summaries, "research_plan": plan,
            "notice": "Synthetic demonstration; no live market evidence" if dataset["synthetic"] else "Proposals require human product review"}


def _bindings(manifest):
    return {key: manifest[key] for key in ("spec_hash", "policy_hash", "verification_hash", "manifest_hash")}


def _verify_pinned(candidate, manifest, output_dir, bindings, callbacks):
    before = protected_baseline_errors(manifest, candidate)
    if before:
        receipt = {"status": "blocked", "runner": manifest["verification"]["kind"], "tests_run": 0,
                   "test_ids": [], "failed": 0, "skipped": 0, "diagnostics": before,
                   "bindings": bindings, "artifacts": []}
        write_json(output_dir / "receipt.json", receipt)
        return receipt, before
    receipt = verify_candidate(candidate, manifest["verification"], output_dir, bindings=bindings, **callbacks)
    after = protected_baseline_errors(manifest, candidate)
    if after:
        receipt["status"] = "blocked"
        receipt.setdefault("diagnostics", []).extend(after)
        write_json(output_dir / "receipt.json", receipt)
    return receipt, after


def run_verification(store, manifest):
    candidate = prepare_candidate(store.workspace, manifest)
    bindings = _bindings(manifest)
    inputs = {"project_id": manifest["id"], "candidate": str(candidate), "bindings": bindings,
              "fingerprint": candidate_fingerprint(candidate), "verification_id": uuid.uuid4().hex,
              "engine_version": CHECKPOINT_VERSION}
    task = store.ensure_task("development", inputs, make_policy("development", max_attempts=1), "verification")
    attempt = store.claim(task["id"])
    output_dir = store.workspace / attempt["log_dir"] / "verification"
    try:
        callbacks = _process_callbacks(store, task["id"], attempt["id"])
        receipt, baseline_errors = _verify_pinned(candidate, manifest, output_dir, bindings, callbacks)
        output = {"verification": receipt, "status": "ready_for_review" if receipt["status"] == "passed" else "blocked",
                  "manual_checks": manifest["spec"].get("manual_checks", [])}
        source_current = receipt_is_current(receipt, candidate, bindings) and not baseline_errors
        gates = [GateResult("OUTPUT-001", isinstance(receipt, dict), "Trusted verifier produced a receipt"),
                 GateResult("SOURCE-001", source_current, "Current source and evidence binding"),
                 GateResult("TEST-001", receipt["status"] == "passed", "; ".join(receipt.get("diagnostics", [])) or receipt["status"]),
                 GateResult("POLICY-001", not baseline_errors and load_project(store.workspace, manifest["id"])["manifest_hash"] == manifest["manifest_hash"], "; ".join(baseline_errors) or "Pinned external policy and tests")]
        task = store.complete(task["id"], attempt["id"], output, gates)
        if task["status"] != "accepted":
            output["status"] = "blocked"
        # Verification-only commands never edit the app or hide a failure by retrying tests.
        if task["status"] == "queued":
            store.event(task["id"], "verification_requires_action", {"diagnostics": receipt.get("diagnostics", [])})
        return {"status": output["status"], "task": task_summary(store, task), "verification": receipt,
                "candidate": str(candidate), "manual_checks": output["manual_checks"]}
    except KeyboardInterrupt:
        store.fail(task["id"], attempt["id"], "Verification interrupted by user")
        raise
    except (ValueError, OSError, RuntimeError) as exc:
        store.fail(task["id"], attempt["id"], str(exc), retryable=False)
        raise


def _development_inputs(workflow, manifest, candidate, options):
    return {"workflow_id": workflow["id"], "project_id": manifest["id"], "candidate": str(candidate),
            "manifest_hash": manifest["manifest_hash"], "bindings": _bindings(manifest), "options": options,
            "initial_fingerprint": workflow["initial_fingerprint"], "engine_version": CHECKPOINT_VERSION}


def run_build(store, manifest, *, options=None, fresh=False, existing_workflow=None):
    options = {**DEFAULT_OPTIONS, **(options or {})}
    candidate = prepare_candidate(store.workspace, manifest)
    bindings = _bindings(manifest)
    if existing_workflow is not None:
        workflow = load_workflow(store, existing_workflow["id"])
        fingerprint = workflow["initial_fingerprint"]
    else:
        fingerprint = candidate_fingerprint(candidate)
    specification = {"kind": "development", "project_id": manifest["id"], "options": options,
                     "engine_version": CHECKPOINT_VERSION, "initial_fingerprint": fingerprint}
    if existing_workflow is not None:
        _check_spec(specification, workflow)
    else:
        if fresh:
            specification["fresh_id"] = uuid.uuid4().hex
        workflow = {**specification, "id": digest(specification)[:24]}
    inputs = _development_inputs(workflow, manifest, candidate, options)
    if existing_workflow is None:
        task = store.ensure_task("development", inputs, manifest["policy"], "claude")
        workflow["task_id"] = task["id"]
        _save_checkpoint(store, workflow)

    def development_gates(task_id, output, log_dir, callbacks):
        errors = validate_development_output(output, task_id, candidate)
        if errors:
            return [GateResult(rule, False, "; ".join(errors)) for rule in manifest["policy"]["required_rules"]], {"worker": output}
        receipt, baseline_errors = _verify_pinned(candidate, manifest, log_dir / "verification", bindings, callbacks)
        unchanged_policy = (not baseline_errors and
                            load_project(store.workspace, manifest["id"])["manifest_hash"] == manifest["manifest_hash"])
        gates = [GateResult("OUTPUT-001", True, "Worker output validated"),
                 GateResult("SOURCE-001", receipt_is_current(receipt, candidate, bindings), "Current tested source"),
                 GateResult("TEST-001", receipt["status"] == "passed", "; ".join(receipt.get("diagnostics", [])) or receipt["status"]),
                 GateResult("POLICY-001", unchanged_policy, "; ".join(baseline_errors) or "External baseline remained unchanged")]
        return gates, {"worker": output, "verification": receipt, "manual_checks": manifest["spec"].get("manual_checks", []),
                       "status": "ready_for_review" if all(g.passed for g in gates) else "blocked"}

    task, output = _run_task(store, "development", inputs, "claude", options, DEVELOPMENT_SCHEMA,
                             lambda task_id, feedback: development_prompt(task_id, manifest, candidate, feedback),
                             None, development_gates, cwd=candidate, task_id=workflow["task_id"], policy=manifest["policy"])
    return {"status": "ready_for_review" if output else "blocked", "mode": "claude", "workflow_id": workflow["id"],
            "task": task_summary(store, task), "candidate": str(candidate), "result": output,
            "message": "Candidate remains separate; inspect changes and manual checks before merging or publishing."}


def owning_workflow(store, task):
    workflow = load_workflow(store, task["input"].get("workflow_id"))
    if workflow["kind"] == "app_plan":
        from .product import owning_app_plan
        return owning_app_plan(store, task)
    if workflow["kind"] == "development":
        if workflow.get("task_id") != task["id"]:
            raise ValueError("Selected task does not own this development checkpoint")
        manifest = load_project(store.workspace, workflow["project_id"])
        candidate = store.workspace / "candidates" / manifest["id"]
        _check_task(task, "development", _development_inputs(workflow, manifest, candidate, workflow["options"]),
                    "claude", manifest["policy"])
    elif workflow["kind"] == "research" and task["kind"] in ("analysis", "review"):
        batch_index = task["input"]["batch_index"]
        batches = split_dataset(_workflow_dataset(store, workflow), max_bytes=workflow.get("batch_bytes"))
        if type(batch_index) is not int or not 0 <= batch_index < len(batches):
            raise ValueError("Invalid research batch for retry")
        inputs = research_task_inputs(workflow, batch_index, batches[batch_index])
        if task["kind"] == "review":
            analysis = store.find_task("analysis", inputs, make_policy("analysis"), workflow["engine"])
            inputs.update(analysis=store.output(analysis["id"]), analysis_output_hash=analysis["output_hash"])
        elif batch_index == 0 and workflow.get("task_id", task["id"]) != task["id"]:
            raise ValueError("Selected analysis differs from the workflow checkpoint")
        _check_task(task, task["kind"], inputs, workflow["engine"], make_policy(task["kind"]))
    else:
        raise ValueError("Selected task has no matching workflow")
    return workflow["id"]


def _workflow_dataset(store, workflow):
    path = within(store.workspace, store.workspace / workflow["dataset_path"])
    if file_digest(path) != workflow["dataset_hash"]:
        raise ValueError("Pinned dataset was changed; import it as a new run")
    return read_json(path)


def resume_workflow(store, workflow_id=None):
    workflow = load_last_workflow(store) if workflow_id is None else load_workflow(store, workflow_id)
    if workflow["kind"] == "app_plan":
        from .product import resume_app_plan
        return resume_app_plan(store, workflow)
    if workflow["kind"] == "research":
        return run_research(store, _workflow_dataset(store, workflow), engine=workflow["engine"], options=workflow["options"],
                            allow_synthetic=workflow["allow_synthetic"], max_batches=workflow["max_batches"],
                            existing_workflow=workflow)
    if workflow["kind"] == "development":
        return run_build(store, load_project(store.workspace, workflow["project_id"]),
                         options=workflow["options"], existing_workflow=workflow)
    raise ValueError("Unknown workflow kind")
