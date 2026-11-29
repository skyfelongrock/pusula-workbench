#!/usr/bin/env python3
"""Local executable protocol fixture. No network or model account is used."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

RESEARCH_TOOLS = "Read"
DEVELOP_TOOLS = "Read,Glob,Grep,Edit,Write"


def emit(obj):
    print(json.dumps(obj), flush=True)


def result(session_id, **overrides):
    envelope = {
        "type": "result",
        "subtype": "success",
        "uuid": "8942f174-4c05-494d-9879-01983759bff4",
        "session_id": session_id,
        "duration_ms": 16,
        "duration_api_ms": 2,
        "is_error": False,
        "num_turns": 1,
        "result": "Synthetic protocol result",
        "stop_reason": "end_turn",
        "total_cost_usd": 0.031,
        "usage": {"input_tokens": 50, "output_tokens": 10},
        "modelUsage": {},
        "permission_denials": [],
        "structured_output": {"status": "ok", "source": "fixture"},
    }
    return dict(envelope, **overrides)


def auth_status():
    case = os.environ.get("FAKE_CLAUDE_AUTH", "subscription")
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY"))
    Path("fixture-auth-pid.txt").write_text(str(os.getpid()), encoding="utf-8")
    Path("fixture-auth-context.json").write_text(json.dumps({
        "cwd": os.getcwd(), "has_key": has_key,
        "telemetry_disabled": os.environ.get("DISABLE_TELEMETRY") == "1",
    }), encoding="utf-8")
    if case == "hung":
        time.sleep(30)
    if case == "broken":
        print('{"loggedIn": ', flush=True)
        return
    if case == "oversized":
        print("x" * (128 * 1024), flush=True)
        return
    method = {
        "stored_api_key": "api_key",
        "helper": "api_key_helper",
        "anonymous": "none",
        "third_party": "third_party",
        "future": "future_method",
    }.get(case, "api_key" if has_key else "claude.ai")
    subscription = None
    if method == "claude.ai" and case != "unconfirmed_subscription":
        subscription = os.environ.get("FAKE_CLAUDE_SUBSCRIPTION", "max")
    print("synthetic-auth-diagnostic", file=sys.stderr, flush=True)
    emit({
        "loggedIn": case != "anonymous",
        "authMethod": method,
        "apiProvider": "bedrock" if case in {"third_party", "wrong_provider"} else "firstParty",
        "subscriptionType": subscription,
        "email": "private-auth@example.invalid",
        "fixtureSensitiveField": "fixture-auth-secret",
    })
    if case == "anonymous":
        raise SystemExit(1)


def main():
    if sys.argv[1:] == ["auth", "status"]:
        if any(os.environ.get(flag) != "1" for flag in ("CLAUDE_CODE_RESTRICTED", "CLAUDE_CODE_SAFE_MODE")):
            raise SystemExit(2)
        auth_status()
        return
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("-p", required=True, action="store_true")
    parser.add_argument("--verbose", required=True, action="store_true")
    parser.add_argument("--input-format", required=True, choices=["text"])
    parser.add_argument("--output-format", required=True, choices=["stream-json"])
    parser.add_argument("--json-schema", required=True, type=json.loads)
    parser.add_argument("--model", required=True)
    parser.add_argument("--max-turns", required=True, type=int)
    parser.add_argument("--max-budget-usd", type=float)
    parser.add_argument("--permission-mode", required=True, choices=["default"])
    parser.add_argument("--permission-prompts", required=True, choices=["none"])
    parser.add_argument("--tools", required=True, choices=[RESEARCH_TOOLS, DEVELOP_TOOLS])
    parser.add_argument("--allowedTools", required=True, choices=[RESEARCH_TOOLS, DEVELOP_TOOLS])
    parser.add_argument("--disallowedTools", required=True, choices=["mcp__*"])
    parser.add_argument("--safe-mode", required=True, action="store_true")
    parser.add_argument("--restricted", required=True, action="store_true")
    parser.add_argument("--disable-slash-commands", required=True, action="store_true")
    parser.add_argument("--strict-mcp-config", required=True, action="store_true")
    parser.add_argument("--mcp-config", required=True, type=json.loads, choices=[{"mcpServers": {}}])
    parser.add_argument("--no-chrome", required=True, action="store_true")
    session = parser.add_mutually_exclusive_group(required=True)
    session.add_argument("--session-id")
    session.add_argument("--resume")
    options = parser.parse_args()
    if options.tools != options.allowedTools:
        parser.error("tool restrictions and approval scope differ")
    if options.json_schema.get("required") != ["status"]:
        parser.error("missing task schema")

    prompt = sys.stdin.read()
    mode = os.environ.get("FAKE_CLAUDE_CASE", "success")
    session_id = options.session_id or options.resume
    Path("fixture-pid.txt").write_text(str(os.getpid()), encoding="utf-8")
    emit({"type": "system", "subtype": "init", "session_id": session_id, "tools": options.tools.split(",")})
    if mode == "slow":
        time.sleep(0.6)
    if mode in {"hanging", "interrupt", "orphan"}:
        child = subprocess.Popen(
            [sys.executable, "-c",
             "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN);"
             "print('grandchild ready', flush=True); time.sleep(30)"],
            stdout=sys.stderr,
        )
        Path("fixture-child-pid.txt").write_text(str(child.pid), encoding="utf-8")
        if mode == "orphan":
            emit(result(session_id))
            return
        time.sleep(30)
    if mode in {"redirected_descendant", "redirected_failure"}:
        child = subprocess.Popen(
            [sys.executable, "-c",
             "from pathlib import Path; import time; time.sleep(0.4); Path('late-write.txt').write_text('bad')"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        Path("fixture-child-pid.txt").write_text(str(child.pid), encoding="utf-8")
        emit(result(session_id))
        raise SystemExit(19 if mode == "redirected_failure" else 0)
    if mode == "missing":
        return
    if mode == "nonzero":
        emit(result(session_id))
        print("fake runtime exited unsuccessfully", file=sys.stderr, flush=True)
        raise SystemExit(17)
    if mode == "auth":
        emit(result(session_id, is_error=True, result="Not logged in · Please run /login"))
        raise SystemExit(1)
    if mode == "error":
        emit(result(session_id, is_error=True))
        return
    if mode == "max_turns":
        emit(result(session_id, subtype="error_max_turns", is_error=True, errors=["too many turns"]))
        return
    if mode == "quota":
        emit(result(session_id, is_error=True, api_error_status=429))
        emit(result(session_id, is_error=True))
        raise SystemExit(1)
    if mode == "contradictory_rate_limit":
        emit(result(session_id, api_error_status=429))
        return
    if mode == "contradictory_api_failure":
        emit(result(session_id, api_error_status=503))
        return
    if mode == "refusal":
        emit(result(session_id, stop_reason="refusal"))
        return
    if mode == "empty_prose":
        emit(result(session_id, result=""))
        return
    if mode == "missing_text_result":
        envelope = result(session_id)
        del envelope["result"]
        emit(envelope)
        return
    if mode == "uncompleted_turn":
        emit(result(session_id, terminal_reason="aborted_tools"))
        return
    if mode == "queued_turn":
        emit(result(session_id, queued_turn_count=1))
        return
    if mode == "malformed":
        print('{"type":"result",', flush=True)
        return
    if mode == "incomplete":
        emit({"type": "result", "structured_output": {"status": "ok"}})
        return
    if mode == "no_structured":
        envelope = result(session_id)
        del envelope["structured_output"]
        emit(envelope)
        return
    if mode == "not_object":
        emit(result(session_id, structured_output=["ok"]))
        return
    if mode == "nonfinite":
        emit(result(session_id, structured_output={"score": float("nan")}))
        return
    if mode == "permission_denied":
        emit(result(session_id, permission_denials=[{"tool_name": "Bash", "tool_use_id": "toolu_1", "tool_input": {}}]))
        return
    if mode == "earlier_permission":
        emit({"type": "system", "subtype": "permission_denied", "session_id": session_id, "tool_name": "Bash"})
    if mode in {"later_error", "later_broken", "multiple", "skipped_result", "earlier_error"}:
        emit(result(session_id, result_index=0, is_error=mode == "earlier_error"))
        if mode == "later_error":
            emit(result(session_id, result_index=1, is_error=True))
            return
        if mode == "later_broken":
            print('{"type":"result",', flush=True)
            return
        if mode in {"multiple", "skipped_result", "earlier_error"}:
            emit(result(session_id, result_index=2 if mode == "skipped_result" else 1, total_cost_usd=0.05,
                        structured_output={"status": "last"}))
            return
    if mode == "wrong_session":
        emit(result("7e6cf6eb-5f2f-4018-be85-51beecc572f2"))
        return
    if mode == "oversize_event":
        emit({"type": "system", "subtype": "notification", "payload": "x" * (3 * 1024 * 1024)})
    if mode == "flood":
        for _ in range(145):
            emit({"type": "system", "subtype": "notification", "payload": "x" * 65536})
        sys.stderr.write("x" * (2 * 1024 * 1024))
        sys.stderr.flush()
    if mode == "options":
        emit(result(session_id, structured_output={
            "status": "ok",
            "prompt": prompt,
            "model": options.model,
            "max_turns": options.max_turns,
            "max_budget_usd": options.max_budget_usd,
            "tools": options.tools.split(","),
            "resumed": options.resume,
            "api_key_in_environment": bool(os.environ.get("ANTHROPIC_API_KEY")),
            "telemetry_disabled": os.environ.get("DISABLE_TELEMETRY") == "1",
            "cwd": os.getcwd(),
        }))
        return
    if mode == "unframed_tail":
        print(json.dumps(result(session_id)), end="", flush=True)
        return
    emit(result(session_id))
    emit({"type": "system", "subtype": "task_notification", "session_id": session_id, "status": "completed"})
    print("fixture stderr", file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
