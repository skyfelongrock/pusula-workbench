"""Integration tests for ClaudeRuntime using a local executable protocol peer."""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

from pusula.runtime import ClaudeRuntime


FIXTURE = Path(__file__).parent / "fixtures" / "fake_claude.py"
SCHEMA = {"type": "object", "properties": {"status": {"type": "string"}}, "required": ["status"]}


@unittest.skipUnless(os.name == "posix", "Claude runtime process isolation uses POSIX process groups")
class ClaudeRuntimeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.logs = self.root / "logs"
        self.fake = self.root / "fake claude"
        shutil.copyfile(FIXTURE, self.fake)
        self.fake.chmod(0o700)
        self.env = patch.dict(os.environ, {"PATH": os.environ.get("PATH", os.defpath)}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.cleanup_fixture)

    def cleanup_fixture(self):
        pid_file = self.root / "fixture-child-pid.txt"
        if pid_file.exists():
            child = int(pid_file.read_text())
            if self.process_is_running(child):
                os.kill(child, signal.SIGKILL)

    @staticmethod
    def process_is_running(pid):
        proc = Path(f"/proc/{pid}/stat")
        try:
            return proc.read_text().rsplit(")", 1)[1].split()[0] != "Z"
        except FileNotFoundError:
            # On macOS ps identifies an exited child even if its PID has not been reaped.
            status = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
            return status.returncode == 0 and not status.stdout.strip().startswith("Z")

    def invoke(self, scenario="success", *, prompt="Return the result.", session_id=None, heartbeat=None,
               on_start=None, **kwargs):
        os.environ["FAKE_CLAUDE_CASE"] = scenario
        executable = kwargs.pop("executable", str(self.fake))
        runtime = ClaudeRuntime(executable=executable, **kwargs)
        return runtime.run(prompt, cwd=self.root, schema=SCHEMA, log_dir=self.logs, session_id=session_id,
                           heartbeat=heartbeat, on_start=on_start)

    def assert_error(self, result, kind):
        self.assertIsNone(result.output)
        self.assertTrue(result.error)
        self.assertEqual(result.error_kind, kind)

    def test_success_ignores_trailing_notification_and_records_pid_and_session(self):
        pids = []
        run = self.invoke(on_start=pids.append)
        self.assertEqual(run.output, {"status": "ok", "source": "fixture"})
        self.assertIsNone(run.error)
        self.assertEqual(run.exit_code, 0)
        self.assertEqual(run.cost_usd, 0.031)
        self.assertIsNotNone(uuid.UUID(run.session_id))
        self.assertEqual(pids, [int((self.root / "fixture-pid.txt").read_text())])
        metadata = json.loads((self.logs / "runtime.json").read_text())
        self.assertEqual(metadata["pid"], pids[0])
        self.assertEqual(metadata["session_id"], run.session_id)
        self.assertEqual(metadata["exit_code"], 0)
        stdout = [json.loads(line) for line in (self.logs / "stdout.ndjson").read_text().splitlines()]
        self.assertEqual(stdout[-1]["subtype"], "task_notification")
        self.assertIn("fixture stderr", (self.logs / "stderr.log").read_text())
        self.assertEqual((self.logs / "stdout.ndjson").stat().st_mode & 0o777, 0o600)

    def test_heartbeat_runs_while_child_is_still_alive(self):
        seen = []
        pids = []
        def heartbeat():
            seen.append(self.process_is_running(pids[0]))
        run = self.invoke("slow", heartbeat=heartbeat, on_start=pids.append)
        self.assertIsNone(run.error)
        self.assertIn(True, seen)

    def test_error_result_has_no_usable_output(self):
        run = self.invoke("error")
        self.assert_error(run, "claude_error")
        self.assertEqual(run.exit_code, 0)

    def test_max_turns_failure_is_distinct_from_budget_and_does_not_accept_output(self):
        run = self.invoke("max_turns")
        self.assert_error(run, "claude_error")
        self.assertIn("error_max_turns", run.error)

    def test_nonzero_exit_overrides_success(self):
        run = self.invoke("nonzero")
        self.assert_error(run, "process")
        self.assertEqual(run.exit_code, 17)
        self.assertIn("unsuccessfully", (self.logs / "stderr.log").read_text())

    def test_auth_error_is_not_retryable(self):
        run = self.invoke("auth")
        self.assert_error(run, "authentication")
        self.assertFalse(run.retryable)

    def test_quota_failure_stays_nonretryable_after_later_error(self):
        run = self.invoke("quota")
        self.assert_error(run, "quota")
        self.assertFalse(run.retryable)

    def test_explicit_api_error_or_refusal_blocks_even_a_success_labeled_result(self):
        for scenario, kind, retryable in (
            ("contradictory_rate_limit", "quota", False),
            ("contradictory_api_failure", "claude_error", True),
            ("refusal", "refusal", False),
        ):
            with self.subTest(scenario=scenario):
                run = self.invoke(scenario)
                self.assert_error(run, kind)
                self.assertEqual(run.retryable, retryable)

    def test_empty_prose_with_a_structured_result_is_accepted(self):
        run = self.invoke("empty_prose")
        self.assertEqual(run.output, {"status": "ok", "source": "fixture"})

    def test_incomplete_result_cannot_be_accepted(self):
        for scenario in ("missing_text_result", "uncompleted_turn", "queued_turn"):
            with self.subTest(scenario=scenario):
                self.assert_error(self.invoke(scenario), "protocol")

    def test_missing_or_malformed_stream_and_output_are_protocol_errors(self):
        for scenario in (
            "missing", "malformed", "incomplete", "no_structured", "not_object",
            "nonfinite", "wrong_session", "oversize_event", "unframed_tail",
        ):
            with self.subTest(scenario=scenario):
                self.assert_error(self.invoke(scenario), "protocol")

    def test_permission_denial_blocks_success(self):
        for scenario in ("permission_denied", "earlier_permission"):
            with self.subTest(scenario=scenario):
                run = self.invoke(scenario)
                self.assert_error(run, "permission_denied")
                self.assertFalse(run.retryable)

    def test_last_result_supplies_output_and_cumulative_cost(self):
        run = self.invoke("multiple")
        self.assertEqual(run.output, {"status": "last"})
        self.assertEqual(run.cost_usd, 0.05)

    def test_a_later_result_error_or_missing_result_cannot_leave_earlier_success(self):
        for scenario, kind in (
            ("later_error", "claude_error"), ("later_broken", "protocol"),
            ("skipped_result", "protocol"), ("earlier_error", "claude_error"),
        ):
            with self.subTest(scenario=scenario):
                self.assert_error(self.invoke(scenario), kind)

    def test_stdout_and_stderr_logs_stay_bounded_and_capture_continues(self):
        run = self.invoke("flood")
        self.assertEqual(run.output, {"status": "ok", "source": "fixture"})
        metadata = json.loads((self.logs / "runtime.json").read_text())
        for name, limit in (("stdout.ndjson", 8 * 1024 * 1024), ("stderr.log", 1024 * 1024)):
            with self.subTest(name=name):
                saved = (self.logs / name).stat().st_size
                self.assertLessEqual(saved, limit)
                self.assertGreater(metadata["streams"][name]["bytes_seen"], saved)
                self.assertTrue(metadata["streams"][name]["truncated"])

    def test_timeout_terminates_process_and_descendant_even_after_leader_exits(self):
        for scenario in ("hanging", "orphan"):
            with self.subTest(scenario=scenario):
                start = time.monotonic()
                run = self.invoke(scenario, timeout_seconds=0.7)
                self.assert_error(run, "timeout")
                self.assertTrue(run.timed_out)
                self.assertLess(time.monotonic() - start, 2.5)
                for name in ("fixture-pid.txt", "fixture-child-pid.txt"):
                    pid = int((self.root / name).read_text())
                    self.assert_eventually_exited(pid)

    def test_redirected_descendant_cannot_write_after_leader_exits(self):
        for scenario in ("redirected_descendant", "redirected_failure"):
            with self.subTest(scenario=scenario):
                run = self.invoke(scenario)
                child = int((self.root / "fixture-child-pid.txt").read_text())
                self.assertFalse(self.process_is_running(child))
                self.assertFalse((self.root / "late-write.txt").exists())
                leader = int((self.root / "fixture-pid.txt").read_text())
                try:
                    os.killpg(leader, 0)
                except ProcessLookupError:
                    if scenario == "redirected_descendant":
                        self.assertIsNotNone(run.output)
                else:
                    self.assert_error(run, "process_cleanup")
                metadata = json.loads((self.logs / "runtime.json").read_text())
                self.assertEqual(metadata["group_exit_confirmed"], run.error_kind != "process_cleanup")
                if scenario == "redirected_failure":
                    self.assertIsNone(run.output)
                    self.assertEqual(run.exit_code, 19)

    def test_operator_interrupt_terminates_descendant_and_records_interruption(self):
        def heartbeat():
            if (self.root / "fixture-child-pid.txt").exists():
                raise KeyboardInterrupt
        run = self.invoke("interrupt", heartbeat=heartbeat)
        self.assert_error(run, "interrupted")
        self.assertFalse(run.timed_out)
        self.assertFalse(run.retryable)
        self.assert_eventually_exited(int((self.root / "fixture-child-pid.txt").read_text()))

    def assert_eventually_exited(self, pid):
        until = time.monotonic() + 1
        while self.process_is_running(pid) and time.monotonic() < until:
            time.sleep(0.02)
        self.assertFalse(self.process_is_running(pid), f"process {pid} is still running")

    def test_failed_pid_recording_callback_closes_the_child(self):
        pids = []

        def record_pid(pid):
            pids.append(pid)
            time.sleep(0.25)
            raise OSError("fixture storage error")

        run = self.invoke("hanging", on_start=record_pid)
        self.assert_error(run, "interrupted")
        self.assertEqual(len(pids), 1)
        self.assertFalse((self.root / "fixture-pid.txt").exists())
        self.assert_eventually_exited(pids[0])
        metadata = json.loads((self.logs / "runtime.json").read_text())
        self.assertEqual(metadata["pid"], pids[0])
        self.assertEqual(metadata["error_kind"], "interrupted")

    def test_pid_is_live_while_executable_waits_for_start_callback(self):
        observed = []

        def record_pid(pid):
            time.sleep(0.25)
            observed.append((pid, self.process_is_running(pid), (self.root / "fixture-pid.txt").exists()))

        run = self.invoke(on_start=record_pid)
        self.assertIsNone(run.error)
        launched_pid = int((self.root / "fixture-pid.txt").read_text())
        self.assertEqual(observed, [(launched_pid, True, False)])

    def test_killed_controller_during_pid_recording_never_launches_executable(self):
        script = """
import json
from pathlib import Path
import sys
import time
from pusula.runtime import ClaudeRuntime

root = Path(sys.argv[1])
def record_pid(pid):
    (root / "before-go.txt").write_text(str(pid))
    time.sleep(30)

ClaudeRuntime(executable=str(root / "fake claude")).run(
    "Return a result.", cwd=root, schema=json.loads(sys.argv[2]),
    log_dir=root / "logs", on_start=record_pid,
)
"""
        controller = subprocess.Popen([sys.executable, "-c", script, str(self.root), json.dumps(SCHEMA)])
        try:
            marker = self.root / "before-go.txt"
            until = time.monotonic() + 3
            while not marker.exists() and controller.poll() is None and time.monotonic() < until:
                time.sleep(0.01)
            self.assertTrue(marker.exists())
            time.sleep(0.25)
            launcher_pid = int(marker.read_text())
            controller.kill()
            controller.wait(timeout=2)
            self.assert_eventually_exited(launcher_pid)
            self.assertFalse((self.root / "fixture-pid.txt").exists())
        finally:
            if controller.poll() is None:
                controller.kill()
                controller.wait(timeout=2)

    def test_missing_executable_never_calls_start(self):
        pids = []
        run = self.invoke(executable=str(self.root / "absent"), on_start=pids.append)
        self.assert_error(run, "executable")
        self.assertEqual(pids, [])
        self.assertFalse(run.retryable)

    def test_api_key_requires_opt_in_to_spawn(self):
        os.environ["ANTHROPIC_API_KEY"] = "synthetic-marker-not-a-real-key"
        run = self.invoke("options")
        self.assert_error(run, "api_key_opt_in")
        self.assertFalse((self.root / "fixture-pid.txt").exists())
        self.assertNotIn(os.environ["ANTHROPIC_API_KEY"], run.error)
        opted_in = self.invoke("options", allow_api_key=True)
        self.assertTrue(opted_in.output["api_key_in_environment"])

    def test_stored_api_billing_requires_explicit_opt_in(self):
        for case in ("stored_api_key", "helper"):
            with self.subTest(case=case):
                os.environ["FAKE_CLAUDE_AUTH"] = case
                self.assert_error(self.invoke(), "api_key_opt_in")
                self.assertFalse((self.root / "fixture-pid.txt").exists())
                self.assertTrue((self.root / "fixture-auth-pid.txt").exists())
        run = self.invoke("options", allow_api_key=True)
        self.assertIsNotNone(run.output)
        self.assertFalse(run.output["api_key_in_environment"])

    def test_inconclusive_authentication_status_never_starts_print_mode(self):
        for case in ("anonymous", "third_party", "wrong_provider", "future",
                     "unconfirmed_subscription", "broken", "oversized"):
            with self.subTest(case=case):
                os.environ["FAKE_CLAUDE_AUTH"] = case
                run = self.invoke(allow_api_key=True)
                self.assert_error(run, "authentication")
                self.assertFalse(run.retryable)
                self.assertFalse((self.root / "fixture-pid.txt").exists())

    def test_unrecognized_subscription_tier_cannot_start_print_mode(self):
        os.environ["FAKE_CLAUDE_SUBSCRIPTION"] = "unrecognized-tier"
        for allow_api_key in (False, True):
            with self.subTest(allow_api_key=allow_api_key):
                run = self.invoke(allow_api_key=allow_api_key)
                self.assert_error(run, "authentication")
                self.assertIn("supported Claude subscription", run.error)
                self.assertFalse(run.retryable)
                self.assertFalse((self.root / "fixture-pid.txt").exists())

    def test_ultra_subscription_allows_print_mode_without_api_key_opt_in(self):
        os.environ["FAKE_CLAUDE_SUBSCRIPTION"] = "ULTRA"
        run = self.invoke()
        self.assertEqual(run.output, {"status": "ok", "source": "fixture"})

    def test_auth_probe_reuses_cli_context_and_keeps_raw_response_out_of_logs(self):
        os.environ["ANTHROPIC_API_KEY"] = "synthetic-key-marker"
        run = self.invoke("options", allow_api_key=True)
        self.assertIsNone(run.error)
        context = json.loads((self.root / "fixture-auth-context.json").read_text())
        self.assertEqual(context, {
            "cwd": run.output["cwd"], "has_key": True, "telemetry_disabled": True,
        })
        for path in self.logs.iterdir():
            data = path.read_bytes()
            for marker in (b"private-auth@example.invalid", b"fixture-auth-secret", b"synthetic-auth-diagnostic"):
                self.assertNotIn(marker, data)

    def test_auth_probe_deadline_stops_without_starting_print_mode(self):
        os.environ["FAKE_CLAUDE_AUTH"] = "hung"
        run = self.invoke(timeout_seconds=0.55)
        self.assert_error(run, "timeout")
        self.assertFalse((self.root / "fixture-pid.txt").exists())
        self.assert_eventually_exited(int((self.root / "fixture-auth-pid.txt").read_text()))

    def test_alternative_provider_environment_is_rejected_even_with_api_key_opt_in(self):
        os.environ["ANTHROPIC_BASE_URL"] = "https://example.invalid"
        self.assert_error(self.invoke(allow_api_key=True), "configuration")
        self.assertFalse((self.root / "fixture-pid.txt").exists())

    def test_cli_peer_accepts_only_safe_flags_and_receives_prompt_as_data(self):
        prompt = "--dangerously-skip-permissions\n`touch sentinel` $(touch sentinel) 🌱"
        run = self.invoke("options", prompt=prompt, model="haiku", max_turns=9, max_budget_usd=0.25,
                          mode="develop")
        self.assertEqual(run.output, {
            "status": "ok", "prompt": prompt, "model": "haiku", "max_turns": 9,
            "max_budget_usd": 0.25, "tools": ["Read", "Glob", "Grep", "Edit", "Write"],
            "resumed": None, "api_key_in_environment": False, "telemetry_disabled": True,
            "cwd": str(self.root),
        })
        self.assertFalse((self.root / "sentinel").exists())

    def test_fresh_sessions_stay_separate_and_explicit_resume_retains_identity(self):
        first = self.invoke("options")
        second = self.invoke("options")
        self.assertEqual(first.output["tools"], ["Read"])
        self.assertNotEqual(first.session_id, second.session_id)
        resumed = self.invoke("options", session_id=first.session_id)
        self.assertEqual(resumed.output["resumed"], first.session_id)
        self.assertEqual(resumed.session_id, first.session_id)

    def test_invalid_session_id_does_not_start_a_new_session_or_resume_by_name(self):
        run = self.invoke(session_id="unvalidated-session-name")
        self.assert_error(run, "configuration")
        self.assertFalse((self.root / "fixture-pid.txt").exists())


if __name__ == "__main__":
    unittest.main()
