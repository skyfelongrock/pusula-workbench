"""Run the official Claude Code CLI and interpret its local stream-json output."""
from __future__ import annotations

from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import select
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from typing import BinaryIO
from uuid import UUID, uuid4


_TOOL_SETS = {"research": "Read", "develop": "Read,Glob,Grep,Edit,Write"}
_HEARTBEAT_SECONDS = 0.25
_TERMINATION_GRACE_SECONDS = 0.35
_GROUP_EXIT_GRACE_SECONDS = 0.25
_AUTH_MAX_BYTES = 64 * 1024
_AUTH_TIMEOUT_SECONDS = 8
_MAX_EVENT_BYTES = 2 * 1024 * 1024
_STDOUT_LOG_BYTES = 8 * 1024 * 1024
_STDERR_LOG_BYTES = 1024 * 1024
# Exec retains the PID and process start identity recorded by the controller.
_LAUNCHER = """
import os
import sys

gate = int(sys.argv[1])
try:
    go = os.read(gate, 1)
finally:
    os.close(gate)
if go != b"G":
    sys.exit(125)
try:
    os.execv(sys.argv[2], sys.argv[2:])
except OSError:
    print("Claude launcher could not execute the configured binary.", file=sys.stderr)
    sys.exit(127)
"""
_ALTERNATE_AUTH_ENV = (
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_AWS_API_KEY",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_CUSTOM_HEADERS",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_REFRESH_TOKEN",
)
_PROVIDER_ENV = (
    "CLAUDE_CODE_PROVIDER_MANAGED_BY_HOST",
    "CLAUDE_CODE_USE_ANTHROPIC_AWS",
    "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_FOUNDRY",
    "CLAUDE_CODE_USE_MANTLE",
    "CLAUDE_CODE_USE_VERTEX",
)


@dataclass(frozen=True)
class RuntimeResult:
    output: dict | None
    session_id: str | None
    error: str | None
    error_kind: str | None
    retryable: bool
    exit_code: int
    cost_usd: float | None
    timed_out: bool = False


@dataclass(frozen=True)
class _Failure:
    kind: str
    message: str
    retryable: bool = False

    def result(self, exit_code: int, session_id=None, cost_usd=None) -> RuntimeResult:
        return RuntimeResult(
            None, session_id, self.message, self.kind, self.retryable, exit_code,
            cost_usd, self.kind == "timeout",
        )


def _finite_number(value) -> bool:
    if type(value) not in (float, int):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _strict_float(value: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError("Non-finite JSON number")
    return parsed


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    obj: dict = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Duplicate JSON key")
        obj[key] = value
    return obj


def _load_json(raw: bytes | bytearray):
    return json.loads(
        raw.decode("utf-8"), object_pairs_hook=_unique_object,
        parse_float=_strict_float, parse_constant=_strict_float,
    )


def _process_diagnostic(status, message: str) -> _Failure | None:
    """Classify known startup and API errors without returning raw log text."""
    label = message.casefold()
    if status in (401, 403) or any(marker in label for marker in (
        "not logged in", "please run /login", "invalid api key", "authentication failed",
        "invalid authentication", "authentication_error",
    )):
        return _Failure("authentication", "Claude authentication failed. Check your official Claude Code login.")
    if status in (402, 429) or any(marker in label for marker in (
        "credit balance", "rate limit", "usage limit", "out of extra usage",
        "hit your limit", "usage quota", "quota exceeded",
    )):
        return _Failure("quota", "Claude reported a usage, rate, or billing limit. See the attempt logs.")
    if any(marker in label for marker in ("prompt is too long", "prompt too long", "context length exceeded",
                                          "context_length_exceeded", "context window exceeded", "input is too long")):
        return _Failure("context_limit", "Claude reported that the context is too large. Reduce the input before rerunning.")
    if any(marker in label for marker in ("unknown option", "unknown flag", "cannot be used with", "nested session")):
        return _Failure("configuration", "Claude rejected the runtime configuration. See the attempt logs.")
    return None


def _result_failure(event: dict) -> _Failure | None:
    subtype = event["subtype"]
    errors = event.get("errors")
    diagnostic = " ".join(text[:4096] for text in errors[:5] if isinstance(text, str)) if isinstance(errors, list) else ""
    message = event.get("result")
    if isinstance(message, str):
        diagnostic = f"{message[:4096]} {diagnostic}"
    status = event.get("api_error_status")
    if status is not None:
        if type(status) is not int or not 400 <= status < 600:
            return _Failure("protocol", "Claude returned an invalid API error status.", retryable=True)
        return _process_diagnostic(status, diagnostic) or _Failure(
            "claude_error", f"Claude reported API error {status}. See the attempt logs.", retryable=status >= 500,
        )
    if event.get("stop_reason") == "refusal":
        return _Failure("refusal", "Claude reported a model refusal. See the attempt logs.")
    if event.get("stop_reason") == "model_context_window_exceeded":
        return _Failure("context_limit", "Claude reached the model context window. Reduce the input before rerunning.")
    if event.get("stop_reason") == "max_tokens":
        return _Failure("output_limit", "Claude reached the output token limit. See the attempt logs.", retryable=True)
    if not event["is_error"] and subtype == "success":
        return None
    if subtype == "error_max_budget_usd":
        return _Failure("quota", "Claude stopped at its estimated API budget.")
    failure = _process_diagnostic(None, diagnostic)
    if failure:
        return failure
    if isinstance(event.get("startup_failure_reason"), str):
        return _Failure("configuration", "Claude could not start the session. See the attempt logs.")
    if subtype in {"error_max_turns", "error_during_execution", "error_max_structured_output_retries"}:
        return _Failure("claude_error", f"Claude reported {subtype}. See the attempt logs.", retryable=True)
    return _Failure("claude_error", "Claude returned an error result. See the attempt logs.", retryable=True)


class _ResultStream:
    def __init__(self, requested_session_id: str):
        self.requested_session_id = requested_session_id
        self.session_id: str | None = None
        self.pending = bytearray()
        self.result_count = 0
        self.last_result: dict | None = None
        self.result_failure: _Failure | None = None
        self.protocol_error: str | None = None
        self.permission_denied = False

    def feed(self, chunk: bytes) -> None:
        if self.protocol_error:
            return
        self.pending.extend(chunk)
        start = 0
        while (end := self.pending.find(b"\n", start)) != -1:
            if end - start > _MAX_EVENT_BYTES:
                self.protocol_error = "Claude emitted an event exceeding the size limit."
                break
            line = self.pending[start:end]
            start = end + 1
            if line.strip():
                self._event(line)
                if self.protocol_error:
                    break
        del self.pending[:start]
        if len(self.pending) > _MAX_EVENT_BYTES:
            self.protocol_error = "Claude emitted an event exceeding the size limit."
        if self.protocol_error:
            self.pending.clear()

    def _event(self, line: bytearray) -> None:
        try:
            event = _load_json(line)
        except (ValueError, RecursionError):
            self.protocol_error = "Claude emitted malformed NDJSON."
            return
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            self.protocol_error = "Claude emitted a stream event without a type."
            return
        if event["type"] == "system":
            if event.get("subtype") == "permission_denied":
                self.permission_denied = True
            if event.get("subtype") == "init":
                self._observe_session(event)
        if event["type"] == "result":
            self._observe_result(event)

    def _observe_session(self, event: dict) -> None:
        if event.get("session_id") != self.requested_session_id:
            self.protocol_error = "Claude returned a session ID different from the requested session."
            return
        self.session_id = self.requested_session_id

    def _observe_result(self, event: dict) -> None:
        self._observe_session(event)
        if self.protocol_error:
            return
        if (not isinstance(event.get("subtype"), str) or not event["subtype"]
                or type(event.get("is_error")) is not bool
                or not isinstance(event.get("permission_denials"), list)
                or (event["subtype"] == "success" and not isinstance(event.get("result"), str))):
            self.protocol_error = "Claude returned an incomplete result envelope."
            return
        index = event.get("result_index", self.result_count)
        if type(index) is not int or index != self.result_count:
            self.protocol_error = "Claude returned an out-of-sequence result."
            return
        cost = event.get("total_cost_usd")
        if cost is not None and (not _finite_number(cost) or cost < 0):
            self.protocol_error = "Claude returned an invalid cost estimate."
            return
        self.result_count += 1
        self.last_result = event
        self.permission_denied |= bool(event["permission_denials"])
        failure = _result_failure(event)
        if failure and (self.result_failure is None or self.result_failure.retryable):
            self.result_failure = failure

    def outcome(self, exit_code: int, stderr: str, interrupted: _Failure | None) -> RuntimeResult:
        event = self.last_result or {}
        cost = event.get("total_cost_usd")
        cost_usd = float(cost) if cost is not None else None
        failure = interrupted
        if failure is None and self.permission_denied:
            failure = _Failure("permission_denied", "Claude reported a denied tool call. See the attempt logs.")
        if failure is None and self.result_failure and not self.result_failure.retryable:
            failure = self.result_failure
        if failure is None and exit_code != 0:
            failure = _process_diagnostic(None, stderr)
        if failure is None and (self.protocol_error or self.pending.strip()):
            failure = _Failure("protocol", self.protocol_error or "Claude emitted an incomplete NDJSON line.",
                               retryable=True)
        if failure is None:
            failure = self.result_failure
        if failure is None and exit_code != 0:
            if exit_code == 127 and "Claude launcher could not execute" in stderr:
                failure = _Failure("executable", "Could not execute the configured Claude Code binary.")
            else:
                failure = _process_diagnostic(None, stderr) or _Failure(
                    "process", f"Claude exited with status {exit_code}. See stderr.log.", retryable=True,
                )
        if failure is None and (
            event.get("terminal_reason", "completed") != "completed"
            or type(event.get("queued_turn_count", 0)) is not int
            or event.get("queued_turn_count", 0) != 0
        ):
            failure = _Failure("protocol", "Claude did not finish the final turn.", retryable=True)
        if failure is None and not isinstance(event.get("structured_output"), dict):
            message = ("Claude returned no structured output object." if self.last_result
                       else "Claude returned no result envelope.")
            failure = _Failure("protocol", message, retryable=True)
        if failure:
            return failure.result(exit_code, self.session_id, cost_usd)
        return RuntimeResult(event["structured_output"], self.session_id, None, None, False, exit_code, cost_usd)


def _private_log(path: Path) -> BinaryIO:
    def opener(file_path, flags):
        return os.open(file_path, flags | os.O_NOFOLLOW, 0o600)
    return open(path, "w+b", buffering=0, opener=opener)


class _BoundedLog:
    def __init__(self, file: BinaryIO, cap: int):
        self.file = file
        self.cap = cap
        self.bytes_seen = 0
        self.bytes_saved = 0

    def write(self, chunk: bytes) -> None:
        self.bytes_seen += len(chunk)
        if self.bytes_saved < self.cap:
            saved = self.file.write(chunk[:self.cap - self.bytes_saved])
            if saved is not None:
                self.bytes_saved += saved

    def summary(self) -> dict:
        return {
            "bytes_seen": self.bytes_seen,
            "bytes_saved": self.bytes_saved,
            "truncated": self.bytes_seen > self.bytes_saved,
        }


def _write_metadata(file: BinaryIO, metadata: dict) -> None:
    file.seek(0)
    file.write((json.dumps(metadata, sort_keys=True, indent=2) + "\n").encode("utf-8"))
    file.truncate()


class _Interrupted(Exception):
    pass


def _call_callback(callback, *args) -> None:
    if callback is not None:
        try:
            callback(*args)
        except (Exception, SystemExit) as exc:
            raise _Interrupted from exc


def _read_streams(selector: selectors.BaseSelector, wait: float) -> None:
    for item, _ in selector.select(wait):
        chunk = os.read(item.fd, 65536)
        if not chunk:
            selector.unregister(item.fileobj)
            continue
        item.data(chunk)


def _signal_group(process: subprocess.Popen, sig: signal.Signals) -> None:
    try:
        os.killpg(process.pid, sig)
    except ProcessLookupError:
        pass


def _group_is_gone(pid: int) -> bool:
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        pass
    return False


def _terminate(process: subprocess.Popen, selector: selectors.BaseSelector) -> bool:
    # Keep the leader unreaped until the final group signal, so its group ID cannot be reused.
    try:
        _signal_group(process, signal.SIGTERM)
        until = time.monotonic() + _TERMINATION_GRACE_SECONDS
        while selector.get_map() and (remaining := until - time.monotonic()) > 0:
            _read_streams(selector, remaining)
    except OSError:
        pass
    finally:
        try:
            _signal_group(process, signal.SIGKILL)
        finally:
            try:
                process.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                pass

    # Some init processes take a moment to reap previously orphaned descendants.
    # Probing after the wait avoids mistaking the leader's zombie for a remaining writer.
    until = time.monotonic() + _GROUP_EXIT_GRACE_SECONDS
    while not _group_is_gone(process.pid):
        if time.monotonic() >= until:
            return False
        time.sleep(0.01)
    return True


@contextmanager
def _watch_exit(pid: int):
    """Observe the child exit while its unreaped PID still pins the process group."""
    if hasattr(os, "waitid"):
        def exited():
            return os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None
        yield exited
        return

    # Python 3.11 and 3.12 on macOS expose kqueue but not waitid.
    with closing(select.kqueue()) as watcher:
        watcher.control([select.kevent(pid, filter=select.KQ_FILTER_PROC, fflags=select.KQ_NOTE_EXIT)], 0, 0)

        def exited():
            return bool(watcher.control([], 1, 0))
        yield exited


def _await_exit(process, selector, deadline, start, heartbeat):
    next_heartbeat = time.monotonic()
    with _watch_exit(process.pid) as exited:
        start()
        while True:
            now = time.monotonic()
            if now >= deadline:
                return _Failure("timeout", "Claude exceeded the wall timeout.", retryable=True)
            if now >= next_heartbeat:
                _call_callback(heartbeat)
                next_heartbeat = now + _HEARTBEAT_SECONDS
                continue
            wait = min(deadline, next_heartbeat) - now
            if selector.get_map():
                _read_streams(selector, wait)
            elif exited():
                return None
            else:
                time.sleep(min(wait, 0.01))


def _monitor(process, selector, deadline, start, heartbeat, *, propagate_interrupt=False):
    owned = True
    try:
        failure = _await_exit(process, selector, deadline, start, heartbeat)
    except (_Interrupted, KeyboardInterrupt) as exc:
        if propagate_interrupt:
            if isinstance(exc, KeyboardInterrupt):
                raise
            raise ProcessCallbackError(f"Worker supervision callback failed: {exc.__cause__}") from exc
        failure = _Failure("interrupted", "Claude was interrupted.")
    except ChildProcessError:
        # Another waiter reaped the leader. Its numerical process group is no longer ours to signal.
        owned = False
        failure = _Failure("process_cleanup", "Claude process-group ownership could not be confirmed.")
    except OSError:
        failure = _Failure("process", "Claude output could not be captured. See the attempt logs.")
    finally:
        if owned:
            try:
                group_gone = _terminate(process, selector)
            except OSError:
                group_gone = False
        else:
            group_gone = False
    if failure is None and not group_gone:
        failure = _Failure("process_cleanup", "Claude's process group did not clear. See the attempt logs.")
    return failure, group_gone


def _resolve_executable(name, cwd: Path, env: dict) -> str | None:
    program = os.fspath(name)
    if os.path.dirname(program):
        return shutil.which(str(cwd.resolve() / program))
    # A candidate checkout should not be searched just because PATH contains a relative entry.
    trusted_path = os.pathsep.join(path for path in os.get_exec_path(env) if os.path.isabs(path))
    return shutil.which(program, path=trusted_path) if trusted_path else None


@contextmanager
def _gated_launch(argv, cwd: Path, env: dict, stdin, *, stdout=subprocess.PIPE, stderr=subprocess.PIPE):
    gate_reader, gate_writer = os.pipe()
    with (
        os.fdopen(gate_reader, "rb", buffering=0) as gate_in,
        os.fdopen(gate_writer, "wb", buffering=0) as gate_out,
    ):
        process = subprocess.Popen(
            [sys.executable, "-I", "-c", _LAUNCHER, str(gate_reader), *argv],
            stdin=stdin, stdout=stdout, stderr=stderr,
            cwd=cwd, env=env, shell=False, start_new_session=True, pass_fds=(gate_reader,),
        )
        gate_in.close()
        yield process, gate_out


def _release_gate(gate, deadline: float) -> None:
    with gate:
        if time.monotonic() < deadline:
            gate.write(b"G")


class ProcessCallbackError(RuntimeError):
    """Supervision failed. Stop the attempt before releasing more work."""


def supports_group_supervision():
    return (os.name == "posix" and (hasattr(os, "waitid") or hasattr(select, "kqueue"))
            and signal.getsignal(signal.SIGCHLD) != signal.SIG_IGN)


def run_local_command(argv, *, cwd, stdout, stderr, timeout, on_start=None, heartbeat=None):
    """Run a trusted verifier command under the same PID interlock as a model worker."""
    if not supports_group_supervision():
        raise RuntimeError("Verification requires ownership and observation of POSIX process groups")
    env = dict(os.environ)
    executable = _resolve_executable(argv[0], cwd, env)
    if executable is None:
        raise FileNotFoundError(f"Verification executable unavailable: {argv[0]}")
    deadline = time.monotonic() + timeout
    with (
        selectors.DefaultSelector() as selector,
        _gated_launch([executable, *argv[1:]], cwd, env, subprocess.DEVNULL,
                      stdout=stdout, stderr=stderr) as (process, gate),
    ):
        def start():
            _call_callback(on_start, process.pid)
            _call_callback(heartbeat)
            _release_gate(gate, deadline)

        failure, gone = _monitor(process, selector, deadline, start, heartbeat, propagate_interrupt=True)
        if not gone:
            raise RuntimeError("Verification process group exit could not be confirmed")
        if failure:
            if failure.kind == "timeout":
                raise subprocess.TimeoutExpired(argv, timeout)
            raise RuntimeError(f"Verification command supervision failed ({failure.kind})")
        return process.returncode


def _auth_failure(status, allow_api_key: bool) -> _Failure | None:
    inconclusive = _Failure(
        "authentication",
        "Claude auth status did not confirm a first-party subscription or an approved API-key login.",
    )
    if not isinstance(status, dict) or status.get("loggedIn") is not True or status.get("apiProvider") != "firstParty":
        return inconclusive
    method = status.get("authMethod")
    if method in ("api_key", "api_key_helper"):
        if allow_api_key:
            return None
        return _Failure("api_key_opt_in", "Claude is configured for API-key billing. Explicit opt-in is required.")
    if method == "claude.ai":
        subscription = status.get("subscriptionType")
        if isinstance(subscription, str) and subscription.strip().casefold() in {
            "pro", "max", "ultra", "team", "enterprise",
        }:
            return None
        return _Failure(
            "authentication",
            "Claude auth status did not confirm a supported Claude subscription (Pro, Max, Ultra, Team, Enterprise)."
            " Check your Claude Code login.",
        )
    return inconclusive


def _check_auth(executable: str, cwd: Path, env: dict, deadline: float, allow_api_key: bool) -> _Failure | None:
    argv = [executable, "auth", "status"]
    deadline = min(deadline, time.monotonic() + _AUTH_TIMEOUT_SECONDS)
    status = bytearray()

    def collect(chunk: bytes):
        status.extend(chunk[:_AUTH_MAX_BYTES + 1 - len(status)])

    try:
        with (
            _gated_launch(argv, cwd, env, subprocess.DEVNULL, stderr=subprocess.DEVNULL) as (process, gate),
            process.stdout,
            selectors.DefaultSelector() as selector,
        ):
            try:
                selector.register(process.stdout, selectors.EVENT_READ, collect)
            except BaseException:
                _terminate(process, selector)
                raise
            failure, _ = _monitor(process, selector, deadline, lambda: _release_gate(gate, deadline), None)
    except OSError:
        return _Failure("executable", "Could not start the Claude Code authentication status command.")
    if failure:
        return failure
    if process.returncode == 127:
        return _Failure("executable", "Could not execute the configured Claude Code binary.")
    if process.returncode != 0 or len(status) > _AUTH_MAX_BYTES:
        return _auth_failure(None, allow_api_key)
    try:
        payload = _load_json(status)
    except (ValueError, RecursionError):
        payload = None
    return _auth_failure(payload, allow_api_key)


class ClaudeRuntime:
    """Run one Claude attempt. The caller supplies a session only for the same task."""

    def __init__(self, executable="claude", model="sonnet", timeout_seconds=300, max_turns=12,
                 max_budget_usd=None, mode="research", allow_api_key=False):
        self.executable = executable
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_turns = max_turns
        self.max_budget_usd = max_budget_usd
        self.mode = mode
        self.allow_api_key = allow_api_key

    def _configuration_error(self) -> _Failure | None:
        if os.name != "posix" or not (hasattr(os, "waitid") or hasattr(select, "kqueue")):
            return _Failure("configuration", "Live Claude runtime requires POSIX process-group exit observation.")
        if signal.getsignal(signal.SIGCHLD) == signal.SIG_IGN:
            return _Failure("configuration", "Live Claude runtime requires ownership of the child exit status.")
        if self.mode not in _TOOL_SETS:
            return _Failure("configuration", "Claude mode must be research or develop.")
        if not isinstance(self.model, str) or not self.model.strip() or self.model.startswith("-"):
            return _Failure("configuration", "Configure a Claude model alias or model identifier.")
        if not _finite_number(self.timeout_seconds) or self.timeout_seconds <= 0:
            return _Failure("configuration", "Claude wall timeout must be a positive finite number.")
        if type(self.max_turns) is not int or self.max_turns < 1:
            return _Failure("configuration", "Claude max_turns must be a positive integer.")
        if self.max_budget_usd is not None and (
            not _finite_number(self.max_budget_usd) or self.max_budget_usd <= 0
        ):
            return _Failure("configuration", "Claude API budget must be a positive finite number.")
        if not self.allow_api_key and os.environ.get("ANTHROPIC_API_KEY"):
            return _Failure("api_key_opt_in", "Unset ANTHROPIC_API_KEY or explicitly opt in to API-key billing.")
        for name in _ALTERNATE_AUTH_ENV:
            if os.environ.get(name):
                return _Failure("configuration", f"Unset {name} to use official Claude Code login or ANTHROPIC_API_KEY.")
        for name in _PROVIDER_ENV:
            if os.environ.get(name, "").strip().casefold() not in {"", "0", "false", "no", "off"}:
                return _Failure("configuration", f"Unset {name} to use the default Claude provider.")
        return None

    def run(self, prompt, *, cwd: Path, schema: dict, log_dir: Path, session_id=None,
            heartbeat=None, on_start=None) -> RuntimeResult:
        failure = self._configuration_error()
        if failure:
            return failure.result(2)
        try:
            requested_session_id = str(UUID(session_id)) if session_id is not None else str(uuid4())
            schema_arg = json.dumps(schema, allow_nan=False, separators=(",", ":"))
            prompt_bytes = prompt.encode("utf-8")
        except (AttributeError, TypeError, ValueError, RecursionError):
            return _Failure("configuration", "Claude requires a valid session UUID, JSON schema, and text prompt.").result(2)
        if not isinstance(schema, dict):
            return _Failure("configuration", "Claude requires a JSON Schema object.").result(2)
        if not cwd.is_dir():
            return _Failure("configuration", "Claude's working directory does not exist.").result(2)

        tools = _TOOL_SETS[self.mode]
        argv = [
            self.executable, "-p", "--input-format", "text",
            "--output-format", "stream-json", "--verbose", "--json-schema", schema_arg,
            "--model", self.model, "--max-turns", str(self.max_turns),
            "--permission-mode", "default", "--permission-prompts", "none",
            "--tools", tools, "--allowedTools", tools, "--disallowedTools", "mcp__*",
            "--restricted", "--safe-mode", "--disable-slash-commands", "--no-chrome",
            "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
            "--resume" if session_id is not None else "--session-id", requested_session_id,
        ]
        if self.max_budget_usd is not None:
            argv.extend(["--max-budget-usd", str(self.max_budget_usd)])
        env = dict(os.environ)
        env.update(
            DISABLE_TELEMETRY="1", DISABLE_ERROR_REPORTING="1",
            CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
            CLAUDE_CODE_ENABLE_TELEMETRY="0", CLAUDE_CODE_DISABLE_FAST_MODE="1",
            ENABLE_CLAUDEAI_MCP_SERVERS="false",
            CLAUDE_CODE_RESTRICTED="1", CLAUDE_CODE_SAFE_MODE="1",
            CLAUDE_CODE_RESUME_INTERRUPTED_TURN="0", CLAUDE_CODE_STARTUP_FAILURE_RESULTS="1",
        )
        env.pop("CLAUDE_CODE_SIMPLE", None)
        env.pop("CLAUDE_CODE_SKIP_PROMPT_HISTORY", None)
        try:
            argv[0] = _resolve_executable(self.executable, cwd, env)
        except (OSError, TypeError, ValueError):
            argv[0] = None
        if argv[0] is None:
            return _Failure("executable", "Could not find the Claude Code executable. Check the path and installation.").result(127)
        deadline = time.monotonic() + self.timeout_seconds
        failure = _check_auth(argv[0], cwd, env, deadline, self.allow_api_key)
        if failure:
            return failure.result({"timeout": 124, "executable": 127}.get(failure.kind, 2))
        try:
            log_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            return self._run_process(argv, cwd, log_dir, prompt_bytes, env, requested_session_id, deadline,
                                     on_start, heartbeat)
        except (OSError, ValueError):
            return _Failure("process", "Claude attempt files could not be opened or written.").result(1)

    def _run_process(self, argv, cwd, log_dir, prompt, env, session_id, deadline, on_start, heartbeat) -> RuntimeResult:
        with (
            tempfile.TemporaryFile() as stdin,
            _private_log(log_dir / "stdout.ndjson") as stdout,
            _private_log(log_dir / "stderr.log") as stderr,
            _private_log(log_dir / "runtime.json") as metadata_file,
            selectors.DefaultSelector() as selector,
            ExitStack() as stack,
        ):
            stdin.write(prompt)
            stdin.seek(0)
            metadata = {"requested_session_id": session_id, "pid": None}
            _write_metadata(metadata_file, metadata)
            try:
                process, gate = stack.enter_context(_gated_launch(argv, cwd, env, stdin))
            except (OSError, ValueError):
                failure = _Failure("executable", "Could not start the Claude Code executable. Check the path and installation.")
                _write_metadata(metadata_file, dict(metadata, exit_code=127, error_kind=failure.kind))
                return failure.result(127)

            metadata["pid"] = process.pid
            stream = _ResultStream(session_id)
            stdout_log = _BoundedLog(stdout, _STDOUT_LOG_BYTES)
            stderr_log = _BoundedLog(stderr, _STDERR_LOG_BYTES)

            def start():
                _write_metadata(metadata_file, metadata)
                os.fsync(metadata_file.fileno())
                _call_callback(on_start, process.pid)
                _release_gate(gate, deadline)

            def capture_stdout(chunk: bytes):
                stdout_log.write(chunk)
                stream.feed(chunk)

            with process.stdout, process.stderr:
                try:
                    selector.register(process.stdout, selectors.EVENT_READ, capture_stdout)
                    selector.register(process.stderr, selectors.EVENT_READ, stderr_log.write)
                except BaseException:
                    _terminate(process, selector)
                    raise
                interrupted, group_gone = _monitor(process, selector, deadline, start, heartbeat)

            stderr.seek(0)
            stderr_text = stderr.read(8192).decode("utf-8", errors="replace")
            exit_code = process.returncode if process.returncode is not None else 124
            result = stream.outcome(exit_code, stderr_text, interrupted)
            _write_metadata(metadata_file, dict(
                metadata, session_id=result.session_id, exit_code=result.exit_code,
                error_kind=result.error_kind, timed_out=result.timed_out, group_exit_confirmed=group_gone,
                streams={"stdout.ndjson": stdout_log.summary(), "stderr.log": stderr_log.summary()},
            ))
            return result
