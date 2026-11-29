import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pusula.io import read_json, write_json
from pusula.research import demo_dataset
from pusula.state import Store

ROOT = Path(__file__).resolve().parents[1]


class CLITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pusula test ")
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name) / "workspace with spaces"

    def invoke(self, *arguments):
        return subprocess.run([sys.executable, "-m", "pusula", "--workspace", str(self.workspace),
                               "--json", *arguments], cwd=ROOT, capture_output=True, text=True, timeout=45)

    def test_demo_builds_report_and_executes_real_unit_tests(self):
        run = self.invoke("demo")
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        result = json.loads(run.stdout)
        self.assertEqual(result["mode"], "demo")
        self.assertEqual(result["verification"]["status"], "passed")
        self.assertGreaterEqual(result["verification"]["tests_run"], 3)
        page = Path(result["report"]["html"]).read_text()
        self.assertIn("DEMO", page.upper())
        status = self.invoke("status")
        self.assertEqual(status.returncode, 0, status.stderr)
        tasks = json.loads(status.stdout)["tasks"]
        self.assertGreaterEqual(len(tasks), 3)
        self.assertTrue(all(t["status"] == "accepted" for t in tasks))

    def test_pause_and_resume_does_not_repeat_accepted_analysis(self):
        first = self.invoke("demo", "--pause-after-analysis")
        self.assertEqual(first.returncode, 0, first.stderr + first.stdout)
        self.assertEqual(json.loads(first.stdout)["status"], "paused")
        resumed = self.invoke("resume")
        self.assertEqual(resumed.returncode, 0, resumed.stderr + resumed.stdout)
        store = Store(self.workspace)
        self.addCleanup(store.close)
        analysis = [t for t in store.tasks() if t["kind"] == "analysis"]
        self.assertEqual(len(analysis), 1)
        self.assertEqual(analysis[0]["attempt_count"], 1)

    def test_missing_claude_is_reported_blocked_without_fake_result(self):
        dataset = Path(self.temp.name) / "sample.json"
        write_json(dataset, demo_dataset())
        run = self.invoke("research", "--dataset", str(dataset), "--engine", "claude",
                          "--allow-synthetic", "--claude-bin", "/no/such/claude")
        self.assertEqual(run.returncode, 2, run.stderr + run.stdout)
        result = json.loads(run.stdout)
        self.assertEqual(result["status"], "blocked")
        store = Store(self.workspace)
        self.addCleanup(store.close)
        self.assertTrue(all(t["status"] != "accepted" for t in store.tasks()))

    def test_doctor_distinguishes_demo_ready_from_live_tools(self):
        run = self.invoke("doctor", "--claude-bin", "/no/such/claude")
        self.assertEqual(run.returncode, 0, run.stderr)
        status = json.loads(run.stdout)
        self.assertTrue(status["demo_ready"])
        self.assertFalse(status["claude"]["available"])
        self.assertFalse(status["claude"]["live_verified"])

    def test_default_live_research_rejects_unacknowledged_synthetic_data(self):
        dataset = Path(self.temp.name) / "sample.json"
        write_json(dataset, demo_dataset())
        run = self.invoke("research", "--dataset", str(dataset), "--claude-bin", "/no/such/claude")
        self.assertEqual(run.returncode, 2)
        self.assertEqual(json.loads(run.stdout)["status"], "blocked")

    def test_changed_baseline_is_blocked_before_test_code_executes(self):
        self.assertEqual(self.invoke("demo").returncode, 0)
        pointer = read_json(self.workspace / "projects" / "current.json")
        manifest = read_json(self.workspace / "projects" / (pointer["id"] + ".json"))
        candidate = self.workspace / "candidates" / manifest["id"]
        protected = next(name for name in manifest["protected_files"] if name.endswith(".py") and "test" in name)
        marker = Path(self.temp.name) / "untrusted-test-ran"
        path = candidate / protected
        path.write_text(path.read_text() + "\nfrom pathlib import Path\nPath(" + repr(str(marker)) + ").write_text('ran')\n")
        run = self.invoke("verify")
        self.assertEqual(run.returncode, 2, run.stderr + run.stdout)
        self.assertFalse(marker.exists(), "modified acceptance code must never run")
        self.assertEqual(json.loads(run.stdout)["verification"]["tests_run"], 0)

    def test_trends_selects_live_history_without_mixing_demo(self):
        self.assertEqual(self.invoke("demo").returncode, 0)
        live = demo_dataset()
        live["synthetic"] = False
        live["rights_basis"] = "User supplied public facts"
        for row in live["observations"]:
            row["evidence_type"] = "observed"
        source = Path(self.temp.name) / "live.json"
        write_json(source, live)
        self.assertEqual(self.invoke("import-data", str(source)).returncode, 0)
        run = self.invoke("trends", "--mode", "live")
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        output = json.loads(run.stdout)
        self.assertEqual(output["mode"], "live")
        self.assertEqual(output["datasets_used"], 1)
        self.assertEqual(output["datasets_ignored"], 1)


if __name__ == "__main__":
    unittest.main()
