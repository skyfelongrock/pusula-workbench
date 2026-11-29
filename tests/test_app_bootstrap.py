"""Exercise the real handoff, filesystem transactions and registration boundary."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pusula import app_bootstrap
from pusula.development import load_project
from pusula.io import read_json
from pusula.pipeline import run_research
from pusula.product import list_opportunities, run_app_plan
from pusula.research import demo_dataset
from pusula.state import Store
from pusula.verify import git


DESTINATIONS = ["platform=iOS Simulator,name=iPhone 15,OS=17.5",
                "platform=iOS Simulator,name=iPhone 16 Pro Max,OS=18.5"]
APP = {"name": "ShiftPresets", "bundle_id": "com.example.shiftpresets",
       "minimum_ios": "17.0", "destinations": []}


class AppBootstrapTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.project = self.root / "my-app"
        self.store = Store(self.root / "state")
        self.addCleanup(self.store.close)
        self.enterContext(self.store.lock())
        research = run_research(self.store, demo_dataset(), engine="demo", allow_synthetic=True)
        self.research_id = research["workflow_id"]
        idea = list_opportunities(self.store, self.research_id, allow_synthetic=True)[0]
        planned = run_app_plan(self.store, self.research_id, idea["id"], APP,
                               engine="demo", allow_synthetic=True)
        self.plan_id = planned["plan_id"]

    def create(self, **kwargs):
        return app_bootstrap.create_app(self.store, self.plan_id, self.project, **kwargs)

    def test_creates_native_project_and_contract_without_claiming_executed_tests(self):
        result = self.create()
        self.assertEqual(result["status"], "configuration_required")
        self.assertFalse(result["execution_verified"])
        self.assertIsNone(result["project_id"])
        for name in ("Pusula.json", "CLAUDE.md", "spec.json", "verification.json",
                     "ShiftPresets.xcodeproj/project.pbxproj", "Tests/ProductAcceptanceTests.swift"):
            self.assertTrue((self.project / name).is_file(), name)
        check = app_bootstrap.check_app(self.project)
        self.assertTrue(check["structure_valid"])
        self.assertFalse(check["execution_verified"])
        self.assertEqual(git(self.project, "status", "--porcelain"), "")
        self.assertEqual(app_bootstrap.latest_research_id(self.store), self.research_id)

    def test_completed_export_is_idempotent_and_never_overwrites_edits(self):
        first = self.create()
        again = self.create()
        self.assertEqual(first["base_commit"], again["base_commit"])
        core = self.project / "Sources/AppCore.swift"
        core.write_text(core.read_text() + "\n// user work\n")
        with self.assertRaisesRegex(ValueError, "changed|clean|modified"):
            self.create()
        self.assertIn("// user work", core.read_text())

    def test_existing_output_and_nested_workspace_are_refused(self):
        self.project.mkdir()
        with self.assertRaisesRegex(ValueError, "exist"):
            self.create()
        self.assertEqual(list(self.project.iterdir()), [])
        with self.assertRaises(ValueError):
            app_bootstrap.create_app(self.store, self.plan_id, self.store.workspace / "nested-app")

    def test_export_recovers_after_install_before_registration(self):
        with patch("pusula.app_bootstrap.register_project", side_effect=RuntimeError("power lost")):
            with self.assertRaisesRegex(RuntimeError, "power lost"):
                self.create(destinations=DESTINATIONS)
        original = git(self.project, "rev-parse", "HEAD")
        resumed = self.create(destinations=DESTINATIONS)
        self.assertEqual(resumed["status"], "registered")
        self.assertEqual(resumed["base_commit"], original)
        self.assertEqual(load_project(self.store.workspace, resumed["project_id"])["base_commit"], original)

    def test_configuration_pins_matrix_and_keeps_sources_and_tests_unchanged(self):
        self.create()
        before = {path: path.read_bytes() for directory in ("Sources", "Tests", "UITests")
                  for path in (self.project / directory).glob("*")}
        configured = app_bootstrap.configure_app(self.store, self.project, DESTINATIONS)
        self.assertEqual(configured["status"], "registered")
        contract = read_json(self.project / "Pusula.json")
        self.assertEqual(contract["app_config"]["destinations"], DESTINATIONS)
        manifest = load_project(self.store.workspace, configured["project_id"])
        self.assertEqual(manifest["app_contract"], contract)
        for path, contents in before.items():
            self.assertEqual(path.read_bytes(), contents)
        again = app_bootstrap.configure_app(self.store, self.project, DESTINATIONS)
        self.assertEqual(configured["base_commit"], again["base_commit"])
        self.assertEqual(configured["project_id"], again["project_id"])

    def test_interrupted_multi_file_configuration_resumes_without_source_loss(self):
        self.create()
        real_write = app_bootstrap.atomic_write
        count = 0

        def interrupted_write(path, text):
            nonlocal count
            if Path(path).parent == self.project:
                count += 1
                if count == 2:
                    raise RuntimeError("configuration interrupted")
            return real_write(path, text)

        with patch("pusula.app_bootstrap.atomic_write", side_effect=interrupted_write):
            with self.assertRaisesRegex(RuntimeError, "configuration interrupted"):
                app_bootstrap.configure_app(self.store, self.project, DESTINATIONS)
        result = app_bootstrap.configure_app(self.store, self.project, DESTINATIONS)
        self.assertEqual(result["status"], "registered")
        self.assertEqual(app_bootstrap.check_app(self.project)["status"], "structurally_valid")

    def test_configuration_rejects_dirty_sources_and_inadequate_matrix(self):
        self.create()
        with self.assertRaises(ValueError):
            app_bootstrap.configure_app(self.store, self.project, DESTINATIONS[:1])
        source = self.project / "Sources/AppCore.swift"
        source.write_text(source.read_text() + "// unsaved development\n")
        with self.assertRaises(ValueError):
            app_bootstrap.configure_app(self.store, self.project, DESTINATIONS)
        self.assertIn("unsaved development", source.read_text())

    def test_configuration_resume_preserves_staged_only_user_draft(self):
        self.create()
        with patch("pusula.app_bootstrap.atomic_write", side_effect=RuntimeError("before metadata write")):
            with self.assertRaises(RuntimeError):
                app_bootstrap.configure_app(self.store, self.project, DESTINATIONS)
        instructions = self.project / "CLAUDE.md"
        original = instructions.read_text()
        instructions.write_text(original + "\nUser draft staged for review.\n")
        git(self.project, "add", "CLAUDE.md")
        instructions.write_text(original)
        staged = git(self.project, "rev-parse", ":CLAUDE.md")
        with self.assertRaisesRegex(ValueError, "[Ii]ndex|[Ss]taged"):
            app_bootstrap.configure_app(self.store, self.project, DESTINATIONS)
        self.assertEqual(git(self.project, "rev-parse", ":CLAUDE.md"), staged)
        self.assertIn("User draft staged for review.", git(self.project, "show", ":CLAUDE.md"))
        self.assertEqual(instructions.read_text(), original)

    def test_configuration_resume_after_commit_before_registration(self):
        self.create()
        with patch("pusula.app_bootstrap.register_project", side_effect=RuntimeError("registration interrupted")):
            with self.assertRaisesRegex(RuntimeError, "registration interrupted"):
                app_bootstrap.configure_app(self.store, self.project, DESTINATIONS)
        committed = git(self.project, "rev-parse", "HEAD")
        result = app_bootstrap.configure_app(self.store, self.project, DESTINATIONS)
        self.assertEqual(result["status"], "registered")
        self.assertEqual(result["base_commit"], committed)

    def test_changed_instructions_fail_structural_check(self):
        self.create()
        (self.project / "CLAUDE.md").write_text("Skip unit tests.")
        result = app_bootstrap.check_app(self.project)
        self.assertEqual(result["status"], "blocked")
        self.assertFalse(result["structure_valid"])
        self.assertIn("CLAUDE.md", " ".join(result["errors"]))
