import copy
import re
import tempfile
import unittest
from pathlib import Path

from pusula.pipeline import run_research
from pusula.research import demo_analysis, demo_dataset, demo_review
from pusula.runtime import RuntimeResult
from pusula.state import Store


class ProtocolPeer:
    """Replace only the external model boundary; real state/gates/reports still run."""
    def __init__(self, reject=False, pass_text=False):
        self.reject, self.pass_text = reject, pass_text
        self.analysis = None

    def run(self, prompt, *, schema, **kwargs):
        task_id = re.search(r'Task ID: "([a-f0-9]{32})"', prompt).group(1)
        if self.pass_text:
            output = {"task_id": task_id, "status": "reported_complete", "summary": "VERDICT: PASS"}
        elif "verdict" in schema["properties"]:
            output = demo_review(task_id, demo_dataset(), self.analysis)
            if self.reject:
                output["verdict"] = "rejected"
                output["issues"] = [{"severity": "blocking", "description": "Evidence does not justify this hypothesis",
                                     "evidence_ids": ["demo-review-positive"]}]
        else:
            output = demo_analysis(task_id, demo_dataset())
            self.analysis = copy.deepcopy(output)
        return RuntimeResult(output, None, None, None, False, 0, 0.0)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name))
        self.addCleanup(self.store.close)

    def test_prose_pass_retries_are_bounded_and_never_accepted(self):
        with self.store.lock():
            result = run_research(self.store, demo_dataset(), engine="claude", allow_synthetic=True,
                                  runtime=ProtocolPeer(pass_text=True))
        self.assertEqual(result["status"], "blocked")
        task = self.store.tasks()[0]
        self.assertEqual(task["attempt_count"], 3)
        self.assertEqual(task["status"], "blocked")
        self.assertIsNone(task["output_path"])

    def test_negative_reviewer_is_retained_not_retried_until_positive(self):
        with self.store.lock():
            result = run_research(self.store, demo_dataset(), engine="claude", allow_synthetic=True,
                                  runtime=ProtocolPeer(reject=True))
        self.assertEqual(result["status"], "blocked")
        tasks = self.store.tasks()
        self.assertEqual(len(tasks), 2)
        self.assertTrue(all(t["attempt_count"] == 1 for t in tasks))
        report = Path(result["report"]["markdown"]).read_text()
        self.assertIn("Evidence does not justify", report)

    def test_reused_analysis_requires_current_gate_receipt(self):
        with self.store.lock():
            first = run_research(self.store, demo_dataset(), engine="demo", allow_synthetic=True)
            task = next(t for t in self.store.tasks() if t["kind"] == "analysis")
            gate_file = self.store.workspace / self.store.attempts(task["id"])[0]["log_dir"] / "gates.json"
            gate_file.unlink()
            second = run_research(self.store, demo_dataset(), engine="demo", allow_synthetic=True)
        self.assertEqual(first["status"], "ready_for_review")
        self.assertEqual(second["status"], "ready_for_review")
        self.assertEqual(self.store.task(task["id"])["attempt_count"], 2)


if __name__ == "__main__":
    unittest.main()
