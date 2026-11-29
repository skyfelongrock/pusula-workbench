import json
import multiprocessing
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pusula.policy import GateResult, make_policy
from pusula.state import Store, WorkspaceBusy


def hold_workspace(path, ready, release):
    store = Store(Path(path))
    with store.lock():
        ready.set()
        release.wait(5)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name))
        self.addCleanup(self.store.close)
        self.policy = make_policy("analysis")

    def new(self):
        return self.store.ensure_task("analysis", {"goal": "inspect"}, self.policy, "demo")

    def good_gates(self):
        return [GateResult(r, True, "checked") for r in self.policy["required_rules"]]

    def test_acceptance_requires_all_external_gates_and_persists(self):
        with self.store.lock():
            task = self.new()
            attempt = self.store.claim(task["id"])
            updated = self.store.complete(task["id"], attempt["id"], {"summary": "evidence"}, self.good_gates())
        self.assertEqual(updated["status"], "accepted")
        reopened = Store(Path(self.tmp.name))
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.output(task["id"]), {"summary": "evidence"})
        self.assertEqual(reopened.tasks()[0]["attempt_count"], 1)

    def test_missing_gate_cannot_be_replaced_by_pass_text(self):
        with self.store.lock():
            task = self.new()
            attempt = self.store.claim(task["id"])
            result = self.store.complete(task["id"], attempt["id"], {"summary": "VERDICT: PASS"}, [])
        self.assertNotEqual(result["status"], "accepted")
        self.assertIsNone(result["output_path"])

    def test_attempt_cap_survives_reopen(self):
        with self.store.lock():
            task = self.new()
            for _ in range(3):
                attempt = self.store.claim(task["id"])
                self.store.fail(task["id"], attempt["id"], "tests failed", retryable=True)
            with self.assertRaises(ValueError):
                self.store.claim(task["id"])
        self.assertEqual(self.store.task(task["id"])["status"], "blocked")
        self.assertEqual(len(self.store.attempts(task["id"])), 3)

    def test_recovery_requeues_interrupted_attempt_without_accepting_orphan(self):
        with self.store.lock():
            task = self.new()
            attempt = self.store.claim(task["id"])
            orphan = self.store.workspace / attempt["log_dir"] / "output.json"
            orphan.parent.mkdir(parents=True, exist_ok=True)
            orphan.write_text('{"summary":"PASS"}')
        self.store.close()
        recovered = Store(Path(self.tmp.name))
        self.addCleanup(recovered.close)
        with recovered.lock():
            records = recovered.recover()
        self.assertEqual(len(records), 1)
        self.assertEqual(recovered.task(task["id"])["status"], "queued")
        self.assertEqual(recovered.attempts(task["id"])[0]["status"], "interrupted")
        self.assertIsNone(recovered.task(task["id"])["output_path"])

    def test_changed_output_is_stale_and_not_reused(self):
        with self.store.lock():
            task = self.new()
            attempt = self.store.claim(task["id"])
            accepted = self.store.complete(task["id"], attempt["id"], {"summary": "yes"}, self.good_gates())
            (self.store.workspace / accepted["output_path"]).write_text('{"summary":"tampered"}')
            refreshed = self.new()
        self.assertEqual(refreshed["status"], "queued")
        self.assertIsNone(refreshed["output_path"])
        self.assertTrue(any(e["event"] == "artifact_invalidated" for e in self.store.events(task["id"])))

    def test_generator_receipt_contains_every_evaluated_gate(self):
        with self.store.lock():
            task = self.new()
            attempt = self.store.claim(task["id"])
            accepted = self.store.complete(task["id"], attempt["id"], {}, iter(self.good_gates()))
        receipt = self.store.workspace / attempt["log_dir"] / "gates.json"
        self.assertEqual(accepted["status"], "accepted")
        self.assertEqual([g["rule_id"] for g in json.loads(receipt.read_bytes())], self.policy["required_rules"])

    def test_untrusted_gate_records_a_failed_attempt(self):
        with self.store.lock():
            task = self.new()
            attempt = self.store.claim(task["id"])
            result = self.store.complete(task["id"], attempt["id"], {}, self.good_gates() + [object()])
        self.assertEqual(result["status"], "blocked")
        self.assertIn("Untrusted gate shape", result["last_error"])
        self.assertEqual(self.store.attempts(task["id"])[0]["status"], "failed")

    def test_noniterable_gate_input_blocks(self):
        with self.store.lock():
            task = self.new()
            attempt = self.store.claim(task["id"])
            result = self.store.complete(task["id"], attempt["id"], {}, None)
        self.assertEqual(result["status"], "blocked")

    def test_missing_and_rewritten_gate_receipts_invalidate_reuse(self):
        with self.store.lock():
            for replace in (False, True):
                task = self.new()
                attempt = self.store.claim(task["id"])
                self.store.complete(task["id"], attempt["id"], {}, self.good_gates())
                receipt = self.store.workspace / attempt["log_dir"] / "gates.json"
                if replace:
                    receipt.write_text("[]")
                else:
                    receipt.unlink()
                with self.assertRaises(ValueError):
                    self.store.output(task["id"])
                self.assertEqual(self.new()["status"], "queued")

    def restore_legacy_schema(self):
        # Reproduce the v1 schema. It contains no gate proof or launch interlock marker.
        with self.store.db:
            for table, column in (("tasks", "gates_hash"), ("attempts", "writer_uncertain")):
                if column in {r["name"] for r in self.store.db.execute(f"PRAGMA table_info({table})")}:
                    self.store.db.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
            self.store.db.execute("PRAGMA user_version=1")

    def check_terminal_legacy_group(self, status):
        child = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(60)"], start_new_session=True)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        with self.store.lock():
            task = self.store.ensure_task("analysis", {}, self.policy, "claude")
            attempt = self.store.claim(task["id"])
            if status == "accepted":
                self.store.complete(task["id"], attempt["id"], {}, self.good_gates())
            else:
                self.store.fail(task["id"], attempt["id"], "model failed")
            self.restore_legacy_schema()
            # v1 retained the registered group ID even when the attempt had finished.
            with self.store.db:
                self.store.db.execute("UPDATE attempts SET pid=? WHERE id=?", (child.pid, attempt["id"]))
        reopened = Store(self.tmp.name)
        self.addCleanup(reopened.close)
        with reopened.lock():
            self.assertEqual(reopened.attempts(task["id"])[0]["status"], status)
            other = reopened.ensure_task("analysis", {"other": 1}, self.policy, "demo")
            with self.assertRaises(WorkspaceBusy):
                reopened.claim(other["id"])
            self.assertIsNone(child.poll())
            child.kill()
            child.wait()
            self.assertEqual(reopened.claim(other["id"])["number"], 1)

    @unittest.skipUnless(os.name == "posix", "requires POSIX process groups")
    def test_legacy_accepted_attempt_fences_its_registered_group(self):
        self.check_terminal_legacy_group("accepted")

    @unittest.skipUnless(os.name == "posix", "requires POSIX process groups")
    def test_legacy_failed_attempt_fences_its_registered_group(self):
        self.check_terminal_legacy_group("failed")

    def test_legacy_unregistered_live_attempt_fences_workspace_after_reopen(self):
        with self.store.lock():
            task = self.store.ensure_task("analysis", {}, self.policy, "claude")
            self.store.claim(task["id"])
        self.restore_legacy_schema()
        reopened = Store(self.tmp.name)
        with reopened.lock():
            self.assertEqual(reopened.recover()[0]["status"], "blocked")
        reopened.close()
        again = Store(self.tmp.name)
        self.addCleanup(again.close)
        with again.lock():
            other = again.ensure_task("analysis", {"other": 1}, self.policy, "demo")
            with self.assertRaises(WorkspaceBusy):
                again.claim(other["id"])
            with self.assertRaises(WorkspaceBusy):
                again.requeue(task["id"])

    @unittest.skipUnless(os.name == "posix", "requires POSIX process groups")
    def test_registered_group_confirmed_gone_is_requeued(self):
        with self.store.lock():
            task = self.new()
            attempt = self.store.claim(task["id"])
            with subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True) as child:
                self.store.record_process(task["id"], attempt["id"], child.pid)
            self.assertEqual(self.store.recover()[0]["status"], "queued")
            self.assertEqual(self.store.claim(task["id"])["number"], 2)

    def test_legacy_acceptance_requires_fresh_gate_proof(self):
        with self.store.lock():
            task = self.new()
            attempt = self.store.claim(task["id"])
            self.store.complete(task["id"], attempt["id"], {"value": "legacy"}, self.good_gates())
        self.restore_legacy_schema()
        reopened = Store(self.tmp.name)
        self.addCleanup(reopened.close)
        with reopened.lock():
            with self.assertRaises(ValueError):
                reopened.output(task["id"])
            refreshed = reopened.ensure_task("analysis", task["input"], task["policy"], task["mode"])
            self.assertEqual(refreshed["status"], "queued")
            self.assertEqual(refreshed["attempt_count"], 1)

    def test_output_parses_only_the_checked_snapshot(self):
        with self.store.lock():
            task = self.new()
            attempt = self.store.claim(task["id"])
            result = self.store.complete(task["id"], attempt["id"], {"summary": "checked"}, self.good_gates())
        output_path = self.store.workspace / result["output_path"]
        original_open = Path.open
        opens = []
        def swap_on_reopen(path, *args, **kwargs):
            if path == output_path:
                opens.append(path)
                if len(opens) == 2:
                    with original_open(path, "wb") as f:
                        f.write(b'{"summary":"swapped"}')
            return original_open(path, *args, **kwargs)
        with mock.patch.object(Path, "open", swap_on_reopen):
            self.assertEqual(self.store.output(task["id"]), {"summary": "checked"})
        self.assertEqual(len(opens), 1)

    def test_oversized_output_cannot_be_accepted(self):
        with self.store.lock():
            task = self.new()
            attempt = self.store.claim(task["id"])
            result = self.store.complete(task["id"], attempt["id"], {"a": "a" * 20_000_000}, self.good_gates())
        self.assertNotEqual(result["status"], "accepted")
        self.assertNotEqual(result["status"], "running")
        self.assertIn("exceeds", result["last_error"])

    @unittest.skipUnless(os.name == "posix", "requires POSIX process groups")
    def test_missing_leader_with_live_group_fences_the_whole_workspace(self):
        with self.store.lock():
            task = self.new()
            attempt = self.store.claim(task["id"])
            # Start two siblings in one session, assigning a new group to the first.
            leader = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(60)"], process_group=0)
            self.addCleanup(leader.wait)
            self.addCleanup(leader.kill)
            child = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(60)"], process_group=leader.pid)
            self.addCleanup(child.wait)
            self.addCleanup(child.kill)
            self.store.record_process(task["id"], attempt["id"], leader.pid)
            leader.kill()
            leader.wait()
            self.assertEqual(self.store.recover()[0]["status"], "blocked")
            self.assertIsNone(child.poll())
            other = self.store.ensure_task("analysis", {"goal": "other"}, self.policy, "demo")
            with self.assertRaises(WorkspaceBusy):
                self.store.claim(other["id"])
            with self.assertRaises(WorkspaceBusy):
                self.store.requeue(task["id"])
            child.kill()
            child.wait()
            self.assertEqual(self.store.requeue(task["id"])["status"], "queued")
            self.assertEqual(self.store.claim(task["id"])["number"], 2)

    @unittest.skipUnless(os.name == "posix", "requires POSIX process groups")
    def test_ambiguous_group_is_only_probed_and_remains_blocked(self):
        with self.store.lock():
            task = self.new()
            attempt = self.store.claim(task["id"])
            self.store.record_process(task["id"], attempt["id"], 2_000_000_000)
            with mock.patch("os.killpg", side_effect=PermissionError) as probe:
                self.assertEqual(self.store.recover()[0]["status"], "blocked")
                with self.assertRaises(WorkspaceBusy):
                    self.store.requeue(task["id"])
            self.assertTrue(probe.called)
            self.assertTrue(all(args.args == (2_000_000_000, 0) for args in probe.call_args_list))

    @unittest.skipUnless(os.name == "posix", "requires POSIX process groups")
    def test_failed_attempt_with_live_group_cannot_resume(self):
        with self.store.lock():
            task = self.new()
            attempt = self.store.claim(task["id"])
            child = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(60)"], start_new_session=True)
            self.addCleanup(child.wait)
            self.addCleanup(child.kill)
            self.store.record_process(task["id"], attempt["id"], child.pid)
            failed = self.store.fail(task["id"], attempt["id"], "schema", retryable=True)
            self.assertEqual(failed["status"], "blocked")
            with self.assertRaises(WorkspaceBusy):
                self.store.requeue(task["id"])
            child.kill()
            child.wait()
            self.assertEqual(self.store.requeue(task["id"])["status"], "queued")

    @unittest.skipUnless(os.name == "posix", "requires POSIX process groups")
    def test_complete_cannot_accept_while_writer_is_active(self):
        with self.store.lock():
            task = self.new()
            attempt = self.store.claim(task["id"])
            child = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(60)"], start_new_session=True)
            self.addCleanup(child.wait)
            self.addCleanup(child.kill)
            self.store.record_process(task["id"], attempt["id"], child.pid)
            result = self.store.complete(task["id"], attempt["id"], {}, self.good_gates())
            self.assertEqual(result["status"], "blocked")
            with self.assertRaises(WorkspaceBusy):
                self.store.requeue(task["id"])

    def test_migration_waits_for_controller_lock(self):
        with self.store.lock(), self.store.db:
            self.store.db.execute("PRAGMA user_version=1")
            self.store.db.commit()
            with self.assertRaises(WorkspaceBusy):
                Store(self.tmp.name)

    def test_explicit_requeue_preserves_remaining_budget(self):
        with self.store.lock():
            task = self.new()
            for number in (1, 2, 3):
                attempt = self.store.claim(task["id"])
                self.assertEqual(attempt["number"], number)
                self.store.fail(task["id"], attempt["id"], "authentication needed")
                self.assertEqual(self.store.recover(), [])
                if number < 3:
                    self.assertEqual(self.store.requeue(task["id"])["attempt_count"], number)
            with self.assertRaises(ValueError):
                self.store.requeue(task["id"])

    def test_claim_rejects_second_running_task(self):
        with self.store.lock():
            first = self.new()
            second = self.store.ensure_task("analysis", {"other": 1}, self.policy, "demo")
            self.store.claim(first["id"])
            with self.assertRaises(WorkspaceBusy):
                self.store.claim(second["id"])

    def test_changed_inputs_create_distinct_task(self):
        with self.store.lock():
            a = self.new()
            b = self.store.ensure_task("analysis", {"goal": "different"}, self.policy, "demo")
            c = self.new()
        self.assertNotEqual(a["id"], b["id"])
        self.assertEqual(a["id"], c["id"])

    def test_stale_attempt_cannot_finish_replacement_attempt(self):
        with self.store.lock():
            task = self.new()
            old = self.store.claim(task["id"])
            self.store.fail(task["id"], old["id"], "interrupted", retryable=True)
            current = self.store.claim(task["id"])
            with self.assertRaises(ValueError):
                self.store.complete(task["id"], old["id"], {}, self.good_gates())
        self.assertEqual(self.store.task(task["id"])["status"], "running")
        self.assertEqual(current["number"], 2)

    def test_mutation_requires_controller_lock(self):
        with self.assertRaises(RuntimeError):
            self.new()

    def test_second_controller_cannot_enter_workspace(self):
        ctx = multiprocessing.get_context("spawn")
        ready, release = ctx.Event(), ctx.Event()
        proc = ctx.Process(target=hold_workspace, args=(self.tmp.name, ready, release))
        proc.start()
        try:
            self.assertTrue(ready.wait(5))
            with self.assertRaises(WorkspaceBusy):
                with self.store.lock():
                    self.fail("second controller acquired lock")
        finally:
            release.set()
            proc.join(5)
            if proc.is_alive():
                proc.kill()
                proc.join()
        self.assertEqual(proc.exitcode, 0)


if __name__ == "__main__":
    unittest.main()
