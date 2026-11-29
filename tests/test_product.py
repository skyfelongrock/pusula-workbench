import json
import re
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from pusula import product
from pusula.io import write_json
from pusula.pipeline import load_workflow, run_research, task_summary
from pusula.research import demo_analysis, demo_dataset
from pusula.runtime import RuntimeResult
from pusula.state import Store


APP = {"name": "ShiftTimers", "bundle_id": "org.example.shifttimers",
       "minimum_ios": "17.0", "destinations": []}


class ProductPeer:
    """Return a saved protocol fixture through the model interface, without invoking Claude."""
    def __init__(self, plan, review, verdict="supported", checked_tests=None):
        self.plan = plan
        self.review = review
        self.verdict = verdict
        self.checked_tests = checked_tests
        self.calls = []

    def run(self, prompt, *, schema, **kwargs):
        task_id = re.search(r'Task ID: "([a-f0-9]{32})"', prompt).group(1)
        self.calls.append((task_id, prompt))
        if "verdict" in schema["properties"]:
            output = {**self.review, "task_id": task_id, "verdict": self.verdict}
            if self.checked_tests is not None:
                output["checked_tests"] = self.checked_tests
        else:
            output = {**self.plan, "task_id": task_id}
        return RuntimeResult(output, None, None, None, False, 0, 0.0)


class ResearchPeer:
    def __init__(self, negative=False):
        self.negative = negative
        self.analysis = None

    def run(self, prompt, *, schema, **kwargs):
        task_id = re.search(r'Task ID: "([a-f0-9]{32})"', prompt).group(1)
        batch = json.loads(next(line for line in prompt.splitlines() if line.startswith("Dataset JSON: "))[14:])
        if "verdict" in schema["properties"]:
            output = {"task_id": task_id, "status": "reported_complete",
                      "verdict": "rejected" if self.negative else "supported",
                      "summary": "Protocol fixture covering all supplied claims.", "issues": [],
                      "checked_claims": list(range(len(self.analysis["claims"])))}
        else:
            output = demo_analysis(task_id, demo_dataset())
            for key in ("evidence_ids", "counterevidence_ids"):
                output["opportunities"][0][key] = [batch["observations"][0]["id"]]
            for claim in output["claims"]:
                claim["evidence_ids"] = [batch["observations"][0]["id"]]
            self.analysis = output
        return RuntimeResult(output, None, None, None, False, 0, 0.0)


class ProductTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name))
        self.addCleanup(self.store.close)
        self.enterContext(self.store.lock())

    def research(self, **params):
        defaults = {"engine": "demo", "allow_synthetic": True}
        return run_research(self.store, params.pop("dataset", demo_dataset()), **(defaults | params))

    def source(self):
        research_id = self.research()["workflow_id"]
        return product.list_opportunities(self.store, research_id, allow_synthetic=True)[0]

    def plan(self, source, **kwargs):
        return product.run_app_plan(self.store, source["binding"]["research_workflow_id"], source["id"], APP,
                                    **({"engine": "demo", "allow_synthetic": True} | kwargs))

    def test_demo_plan_follows_selected_idea_and_reuses_accepted_tasks(self):
        source = self.source()
        fake_report = self.store.workspace / "reports" / "report.json"
        write_json(fake_report, {"forged": True})
        result = self.plan(source)
        self.assertEqual(result["status"], "planned")
        bundle = product.load_app_plan(self.store, result["plan_id"])
        self.assertEqual(bundle["source"], source)
        self.assertEqual(bundle["app_config"], APP)
        self.assertIn("timer", bundle["plan"]["goal"].lower())
        self.assertIn("AppCore", bundle["plan"]["core_source"])
        self.assertGreaterEqual(len(bundle["plan"]["acceptance_tests"]), 2)
        other = self.plan(source)
        self.assertEqual(other["plan_id"], result["plan_id"])
        self.assertEqual([t["attempt_count"] for t in other["tasks"]], [1, 1])

    def test_synthetic_requires_consent_and_demo_only_uses_the_fixture(self):
        source = self.source()
        with self.assertRaisesRegex(ValueError, "synthetic"):
            self.plan(source, allow_synthetic=False)
        altered = demo_dataset()
        altered["rights_basis"] = "Alternative synthetic fixture."
        other = self.research(dataset=altered)["workflow_id"]
        idea = product.list_opportunities(self.store, other, allow_synthetic=True)[0]
        with self.assertRaisesRegex(ValueError, "fixture"):
            self.plan(idea)

    def test_imported_data_shape_never_falls_back_to_demo(self):
        dataset = {**demo_dataset(), "synthetic": False, "rights_basis": "Local protocol fixture"}
        dataset["observations"] = [dict(row, evidence_type="observed") for row in dataset["observations"]]
        research_id = self.research(dataset=dataset, engine="claude", runtime=ResearchPeer(),
                                    allow_synthetic=False)["workflow_id"]
        source = product.list_opportunities(self.store, research_id)[0]
        self.assertFalse(source["synthetic"])
        with self.assertRaisesRegex(ValueError, "fixture"):
            self.plan(source, allow_synthetic=False)
        sample = product.load_app_plan(self.store, self.plan(self.source())["plan_id"])
        peer = ProductPeer({**sample["plan"], "evidence_ids": source["opportunity"]["evidence_ids"]},
                           sample["review"])
        planned = self.plan(source, engine="claude", runtime=peer, allow_synthetic=False)
        self.assertEqual(planned["status"], "planned")
        self.assertIn("Imported market evidence.", peer.calls[0][1])

    def test_incomplete_and_rejected_research_cannot_start_planner(self):
        runtime = Mock()
        for result in (self.research(pause_after_analysis=True),
                       self.research(engine="claude", runtime=ResearchPeer(negative=True))):
            with self.assertRaises(ValueError):
                product.run_app_plan(self.store, result["workflow_id"], "0" * 24, APP,
                                     allow_synthetic=True, runtime=runtime)
        runtime.run.assert_not_called()
        self.assertFalse(any(t["kind"].startswith("product_") for t in self.store.tasks()))

    def test_batch_outside_selected_opportunity_must_still_be_current(self):
        dataset = demo_dataset()
        dataset["observations"] = [dict(dataset["observations"][0], id=f"row-{i}") for i in range(61)]
        workflow_id = self.research(dataset=dataset, engine="claude", runtime=ResearchPeer())["workflow_id"]
        sources = product.list_opportunities(self.store, workflow_id, allow_synthetic=True)
        self.assertEqual(len(sources), 2)
        late_review = self.store.task(sources[1]["binding"]["review"]["task_id"])
        (self.store.workspace / late_review["output_path"]).with_name("gates.json").write_text("[]")
        runtime = Mock()
        with self.assertRaises(ValueError):
            self.plan(sources[0], engine="claude", runtime=runtime)
        runtime.run.assert_not_called()

    def test_resume_pins_app_options_and_source_receipts(self):
        source = self.source()
        result = self.plan(source, pause_after_plan=True)
        self.assertEqual(result["status"], "paused")
        workflow = load_workflow(self.store, result["workflow_id"])
        for override in ({"model": "other"}, {"allow_api_key": True}, {"max_budget_usd": 9}):
            with self.assertRaisesRegex(ValueError, "settings"):
                self.plan(source, options=override, existing_workflow=workflow)
        with self.assertRaisesRegex(ValueError, "settings"):
            product.run_app_plan(self.store, source["binding"]["research_workflow_id"], source["id"],
                                 APP | {"name": "OtherName"}, engine="demo", allow_synthetic=True,
                                 existing_workflow=workflow)
        result = product.resume_app_plan(self.store, workflow)
        self.assertEqual(result["status"], "planned")
        for item in result["tasks"]:
            task = self.store.task(item["task_id"])
            self.assertEqual(product.owning_app_plan(self.store, task), workflow["id"])
        t = self.store.task(source["binding"]["analysis"]["task_id"])
        (self.store.workspace / t["output_path"]).write_text("{}")
        with self.assertRaises(ValueError):
            product.load_app_plan(self.store, result["plan_id"])
        with self.assertRaises(ValueError):
            product.resume_app_plan(self.store, workflow)
        for item in result["tasks"]:
            self.assertFalse(task_summary(self.store, self.store.task(item["task_id"]))["current"])

    def test_negative_product_review_retained_and_cached(self):
        source = self.source()
        sample = product.load_app_plan(self.store, self.plan(source)["plan_id"])
        peer = ProductPeer(sample["plan"], sample["review"], verdict="rejected")
        result = self.plan(source, engine="claude", runtime=peer)
        self.assertEqual(result["status"], "blocked")
        self.assertIsNone(result["plan_id"])
        self.assertEqual(result["tasks"][1]["status"], "accepted")
        self.assertEqual(len(peer.calls), 2)
        repeated = self.plan(source, engine="claude", runtime=peer)
        self.assertEqual(repeated["tasks"], result["tasks"])
        self.assertEqual(len(peer.calls), 2)
        self.assertIn("SYNTHETIC", peer.calls[0][1])
        self.assertIn(source["opportunity"]["title"], peer.calls[1][1])

    def test_review_must_check_every_test_and_rejection_preserves_limits(self):
        source = self.source()
        sample = product.load_app_plan(self.store, self.plan(source)["plan_id"])
        peer = ProductPeer(sample["plan"], sample["review"], checked_tests=[])
        result = self.plan(source, engine="claude", runtime=peer)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["tasks"][1]["status"], "blocked")
        self.assertEqual(result["tasks"][1]["attempt_count"], 3)

    def test_retention_is_checked_again_at_export_and_before_cached_work(self):
        dataset = demo_dataset()
        dataset["observations"][0]["retention_until"] = "2099-01-01"
        workflow_id = self.research(dataset=dataset, engine="claude", runtime=ResearchPeer())["workflow_id"]
        source = product.list_opportunities(self.store, workflow_id, allow_synthetic=True)[0]
        sample = product.load_app_plan(self.store, self.plan(self.source())["plan_id"])
        fixture = {**sample["plan"], "evidence_ids": source["opportunity"]["evidence_ids"]}
        peer = ProductPeer(fixture, sample["review"])
        planned = self.plan(source, engine="claude", runtime=peer)
        with patch("pusula.research.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2099, 1, 2, tzinfo=timezone.utc)
            with self.assertRaisesRegex(ValueError, "expired"):
                product.load_app_plan(self.store, planned["plan_id"])
            with self.assertRaisesRegex(ValueError, "expired"):
                self.plan(source, engine="claude", runtime=peer)
        self.assertEqual(len(peer.calls), 2)

    def test_plan_cannot_claim_only_the_counterevidence_as_support(self):
        source = self.source()
        sample = product.load_app_plan(self.store, self.plan(source)["plan_id"])
        fixture = {**sample["plan"], "evidence_ids": source["opportunity"]["counterevidence_ids"]}
        peer = ProductPeer(fixture, sample["review"])
        result = self.plan(source, engine="claude", runtime=peer)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(len(result["tasks"]), 1)
        self.assertIn("EVIDENCE-001", result["tasks"][0]["last_error"])

    def test_stale_product_receipt_prevents_export(self):
        source = self.source()
        result = self.plan(source)
        task = self.store.task(result["tasks"][1]["task_id"])
        (self.store.workspace / task["output_path"]).with_name("gates.json").unlink()
        with self.assertRaises(ValueError):
            product.load_app_plan(self.store, result["plan_id"])


if __name__ == "__main__":
    unittest.main()
