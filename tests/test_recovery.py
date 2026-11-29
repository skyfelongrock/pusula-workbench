"""Recovery across the real CLI, gated command boundary and durable checkpoint."""
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from pusula import pipeline
from pusula.cli import _demo_project
from pusula.io import canonical_json, digest, read_json, write_json
from pusula.research import demo_dataset
from pusula.state import Store, WorkspaceBusy
from pusula.verify import verify_candidate


ROOT = Path(__file__).resolve().parents[1]


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.store = Store(self.base / "workspace with spaces")
        self.addCleanup(self.store.close)
        self.manifest = _demo_project(self.store)
        self.cli = [sys.executable, "-m", "pusula", "--workspace", str(self.store.workspace), "--json"]
        self.peer = self.base / "local-protocol-peer"
        self.calls = self.base / "model-calls"

    def invoke(self, *args):
        command = subprocess.run([*self.cli, *args], cwd=ROOT, capture_output=True, text=True, timeout=10)
        return command.returncode, json.loads(command.stdout)

    def install_peer(self):
        self.peer.write_text(f"""#!{sys.executable}
import json, sys
from pathlib import Path
if sys.argv[1:] == ["auth", "status"]:
    print(json.dumps(dict(loggedIn=True, authMethod="claude.ai", subscriptionType="max", apiProvider="firstParty")))
else:
    with Path({str(self.calls)!r}).open("a") as log:
        print(sys.argv[sys.argv.index("--model") + 1], file=log)
    task_id = json.loads(sys.stdin.read().splitlines()[-1])["task_id"]
    print(json.dumps(dict(type="result", subtype="success", is_error=False, result="fixture",
          session_id=sys.argv[sys.argv.index("--session-id") + 1], permission_denials=[],
          structured_output=dict(task_id=task_id, status="reported_complete", summary="fixture", changed_files=[]))))
""")
        self.peer.chmod(0o700)

    def blocked_build(self, *args):
        code, result = self.invoke("build", "--claude-bin", str(self.peer), *args)
        self.assertEqual(code, 2, result)
        return result, self.store.workspace / "workflows" / (result["workflow_id"] + ".json")

    def test_resume_rejects_edited_runtime_options_before_model_call(self):
        result, path = self.blocked_build()
        task_id = result["task"]["task_id"]
        with self.store.lock():
            self.store.requeue(task_id)
        self.install_peer()
        original = read_json(path)
        for key, value in (("model", "edited-model"), ("allow_api_key", True), ("executable", "/absent")):
            with self.subTest(key=key):
                write_json(path, {**original, "options": {**original["options"], key: value}})
                self.assertEqual(self.invoke("resume")[0], 2)
                self.assertFalse(self.calls.exists())
                self.assertEqual(self.store.task(task_id)["attempt_count"], 1)

    def test_resume_rejects_task_id_from_another_workflow(self):
        first, path = self.blocked_build()
        second, _ = self.blocked_build("--fresh")
        with self.store.lock():
            self.store.requeue(second["task"]["task_id"])
        self.install_peer()
        write_json(path, {**read_json(path), "task_id": second["task"]["task_id"]})
        write_json(self.store.workspace / "latest-run.json", {"workflow_id": first["workflow_id"]})
        self.assertEqual(self.invoke("resume")[0], 2)
        self.assertFalse(self.calls.exists())
        self.assertEqual(self.store.task(second["task"]["task_id"])["attempt_count"], 1)

    def test_missing_or_malformed_development_task_never_falls_back_to_new_task(self):
        result, path = self.blocked_build()
        original = read_json(path)
        with self.store.lock():
            self.store.requeue(result["task"]["task_id"])
        self.install_peer()
        for replacement in (None, "", {}, False):
            with self.subTest(task_id=replacement):
                write_json(path, {**original, "task_id": replacement})
                self.assertEqual(self.invoke("resume")[0], 2)
                self.assertFalse(self.calls.exists())

    def test_build_compares_actual_project_candidate_and_options_with_durable_contract(self):
        result, _ = self.blocked_build()
        task_id = result["task"]["task_id"]
        with self.store.lock():
            self.store.requeue(task_id)
        self.install_peer()
        original = self.store.task(task_id)["input"]
        # Model a self-consistent task written with a different effective contract.
        for delta in ({"options": {**original["options"], "allow_api_key": True}},
                      {"project_id": "different-project"}, {"candidate": str(self.base)},
                      {"bindings": {**original["bindings"], "spec_hash": "changed"}}):
            with self.subTest(fields=list(delta)):
                other = {**original, **delta}
                with self.store.db:
                    self.store.db.execute("UPDATE tasks SET input_json=?, input_hash=? WHERE id=?",
                                          (canonical_json(other), digest(other), task_id))
                self.assertEqual(self.invoke("resume")[0], 2)
                self.assertFalse(self.calls.exists())
                self.assertEqual(self.store.task(task_id)["attempt_count"], 1)

    def test_failed_checkpoint_write_preserves_last_complete_workflow(self):
        with self.store.lock():
            research = pipeline.run_research(self.store, demo_dataset(), engine="demo", allow_synthetic=True)
            write = pipeline.write_json
            def stop(path, body, *args, **kwargs):
                if path.parent.name == "workflows" and body.get("task_id"):
                    raise OSError("interrupted before checkpoint write")
                return write(path, body, *args, **kwargs)
            with patch.object(pipeline, "write_json", side_effect=stop), self.assertRaises(OSError):
                pipeline.run_build(self.store, self.manifest, options={"executable": str(self.peer)})
            self.assertEqual(pipeline.resume_workflow(self.store)["workflow_id"], research["workflow_id"])
            self.install_peer()
            result = pipeline.run_build(self.store, self.manifest, options={"executable": str(self.peer)})
        self.assertEqual(result["status"], "ready_for_review")
        self.assertEqual(result["task"]["attempt_count"], 1)
        self.assertEqual(self.calls.read_text().splitlines(), ["sonnet"])

    def test_retry_routes_older_build_and_tracks_both_model_and_test_groups(self):
        build, _ = self.blocked_build()
        task_id = build["task"]["task_id"]
        self.assertEqual(self.invoke("demo", "--pause-after-analysis")[0], 0)
        code, result = self.invoke("retry", task_id)
        self.assertEqual(code, 0, result)
        self.install_peer()
        next_args = shlex.split(result["next"])
        finished = subprocess.run(next_args, cwd=ROOT, capture_output=True, text=True, timeout=10)
        self.assertEqual(finished.returncode, 0, finished.stdout + finished.stderr)
        self.assertEqual(self.store.task(task_id)["status"], "accepted")
        self.assertEqual(self.calls.read_text().splitlines(), ["sonnet"])
        groups = [e["data"]["pid"] for e in self.store.events(task_id) if e["event"] == "process_registered"]
        self.assertEqual(len(set(groups)), 2)
        self.assertEqual(groups[-1], self.store.attempts(task_id)[-1]["pid"])

    def add_candidate_test(self, body):
        from pusula.development import prepare_candidate
        candidate = prepare_candidate(self.store.workspace, self.manifest)
        (candidate / "tests" / "test_extra.py").write_text(
            "import os, time, unittest\nfrom pathlib import Path\n"
            "class Extra(unittest.TestCase):\n    def test_extra(self):\n" +
            "".join("        " + line + "\n" for line in body.splitlines()))
        return candidate

    def test_verification_retry_names_registered_project_without_selecting_research(self):
        self.assertEqual(self.invoke("demo", "--pause-after-analysis")[0], 0)
        self.add_candidate_test("self.fail('fix required')")
        code, verification = self.invoke("verify")
        self.assertEqual(code, 2, verification)
        code, retry = self.invoke("retry", verification["task"]["task_id"])
        self.assertEqual(code, 2)
        command = shlex.split(retry["next"])
        self.assertIn("verify", command)
        self.assertEqual(command[command.index("--project-id") + 1], self.manifest["id"])
        prior = len([task for task in self.store.tasks() if task["mode"] == "verification"])
        finished = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=10)
        self.assertEqual(finished.returncode, 2, finished.stdout + finished.stderr)
        self.assertEqual(len([task for task in self.store.tasks() if task["mode"] == "verification"]), prior + 1)

    @unittest.skipUnless(os.name == "posix", "requires POSIX process groups")
    def test_controller_killed_mid_unittest_fences_second_real_cli(self):
        marker, release = self.base / "writers", self.base / "release"
        self.add_candidate_test(f"with Path({str(marker)!r}).open('a') as log:\n"
            "    print(os.getpid(), file=log)\n"
            f"while not Path({str(release)!r}).exists():\n    time.sleep(0.02)")
        first = subprocess.Popen([*self.cli, "verify"], cwd=ROOT, stdout=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 5
            while (not marker.exists() or not marker.read_text().strip()) and time.monotonic() < deadline:
                time.sleep(0.02)
            pid = int(marker.read_text().strip())
            first.kill()
            first.wait(timeout=5)
            # A second unprotected controller would enter the test and wait. Release
            # both after capturing the overlap so the regression fails without hanging.
            second = subprocess.Popen([*self.cli, "verify"], cwd=ROOT, stdout=subprocess.PIPE)
            try:
                deadline = time.monotonic() + 2
                while second.poll() is None and len(marker.read_text().splitlines()) == 1 and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(marker.read_text().splitlines(), [str(pid)])
                self.assertEqual(second.wait(timeout=2), 2)
                task = next(t for t in self.store.tasks() if t["attempt_count"])
                attempt = self.store.attempts(task["id"])[0]
                self.assertEqual((attempt["pid"], attempt["writer_uncertain"], attempt["status"]), (pid, 1, "interrupted"))
            finally:
                release.touch()
                second.communicate(timeout=5)
        finally:
            release.touch()
            if first.poll() is None:
                first.kill()
            first.wait(timeout=5)

    def test_callback_failure_blocks_before_verifier_exec(self):
        marker = self.base / "entered"
        candidate = self.add_candidate_test(f"Path({str(marker)!r}).touch()")
        def refuse(*args):
            raise RuntimeError("registration unavailable")
        for callback in ("on_start", "heartbeat"):
            with self.subTest(callback=callback):
                with self.assertRaisesRegex(RuntimeError, "registration unavailable"):
                    verify_candidate(candidate, self.manifest["verification"], self.base / callback,
                                     **{callback: refuse})
                self.assertFalse(marker.exists())

    def test_xcode_fixture_registers_each_command_before_execution(self):
        candidate = self.add_candidate_test("pass")
        (candidate / "App.xcodeproj").mkdir()
        config = {"kind": "xcode", "project": "App.xcodeproj", "scheme": "App", "test_plan": "App",
                  "protected_paths": ["AppTests", "App.xctestplan"], "expected_test_ids": ["Suite/testA()"],
                  "destinations": ["platform=iOS Simulator,id=fixture"]}
        launches = self.base / "launches"
        script = self.base / "xcodebuild"
        script.write_text(f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
with Path({str(launches)!r}).open("a") as log:
    print(os.getpid(), file=log)
if "-resultBundlePath" in sys.argv:
    bundle = Path(sys.argv[sys.argv.index("-resultBundlePath") + 1])
    bundle.mkdir()
    (bundle / "Info.plist").write_text("fixture")
if "--path" in sys.argv:
    device = dict(platform="iOS Simulator", deviceId="fixture", osVersion="17")
    if "summary" in sys.argv:
        print(json.dumps(dict(totalTestCount=1, passedTests=1, failedTests=0, skippedTests=0, expectedFailures=0,
                              result="Passed", devicesAndConfigurations=[dict(device=device)])))
    else:
        print(json.dumps(dict(devices=[device], testNodes=[dict(nodeType="Test Case", nodeIdentifier="Suite/testA()",
                                                                result="Passed")])))
""")
        script.chmod(0o700)
        (self.base / "xcrun").symlink_to(script)
        registrations, beats = [], []
        with patch.dict(os.environ, {"PATH": str(self.base) + os.pathsep + os.environ["PATH"]}):
            receipt = verify_candidate(candidate, config, self.base / "matrix", on_start=registrations.append,
                                       heartbeat=lambda: beats.append(True))
        self.assertEqual(receipt["status"], "passed", receipt)
        self.assertEqual(registrations, [int(pid) for pid in launches.read_text().splitlines()])
        self.assertEqual(len(registrations), 7)
        self.assertGreaterEqual(len(beats), 7)

    def test_registration_never_overwrites_live_or_unknown_prior_group(self):
        with self.store.lock():
            task = self.store.ensure_task("development", {}, self.manifest["policy"], "claude")
            attempt = self.store.claim(task["id"])
            self.store.record_process(task["id"], attempt["id"], 2000000000)
            with patch("pusula.state.group_is_gone", return_value=False):
                with self.assertRaises(WorkspaceBusy):
                    self.store.record_process(task["id"], attempt["id"], 2000000001)
            self.assertEqual(self.store.attempts(task["id"])[0]["pid"], 2000000000)

    def test_doctor_requires_verifier_supervision_for_demo_readiness(self):
        from pusula.cli import doctor
        with patch("pusula.runtime.signal.getsignal", return_value=signal.SIG_IGN):
            self.assertFalse(doctor("/absent")["demo_ready"])

    def test_research_checkpoint_edits_block_before_new_analysis(self):
        self.assertEqual(self.invoke("demo", "--pause-after-analysis")[0], 0)
        pointer = read_json(self.store.workspace / "latest-run.json")
        path = self.store.workspace / "workflows" / (pointer["workflow_id"] + ".json")
        body = read_json(path)
        self.install_peer()
        body.update(engine="claude", options={**body["options"], "executable": str(self.peer)})
        write_json(path, body)
        code, result = self.invoke("resume")
        self.assertEqual(code, 2, result)
        self.assertFalse(self.calls.exists())
        self.assertEqual(len(self.store.tasks()), 1)

    def test_legacy_interrupted_verification_fences_unidentified_group(self):
        with self.store.lock():
            task = self.store.ensure_task("development", {}, self.manifest["policy"], "claude")
            attempt = self.store.claim(task["id"])
            # Schema 2 recorded only Claude. Its exited PID says nothing about tests.
            with self.store.db:
                self.store.db.execute("UPDATE attempts SET pid=2000000000 WHERE id=?", (attempt["id"],))
                self.store.db.execute("PRAGMA user_version=2")
        reopened = Store(self.store.workspace)
        self.addCleanup(reopened.close)
        with reopened.lock():
            reopened.recover()
            with self.assertRaises(WorkspaceBusy):
                reopened.requeue(task["id"])
