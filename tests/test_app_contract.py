from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pusula import app_contract
from pusula.io import digest
from pusula.verify import validate_config


def plan_fixture():
    return {
        "task_id": "1" * 32,
        "status": "reported_complete",
        "title": "Shift Timers",
        "goal": "Calculate the time remaining in a saved shift.",
        "target_user": "Workers whose schedules change during the week.",
        "rationale": "The selected opportunity calls for reusable shift durations.",
        "evidence_ids": ["row-1"],
        "requirements": [
            {"id": "SHIFT-1", "description": "Remaining minutes stop at zero.",
             "test_names": ["testOverrunClampsToZero"]},
        ],
        "core_source": """import Foundation

enum AppCore {
    static func remaining(total: Int, elapsed: Int) -> Int {
        max(0, total - elapsed)
    }
}
""",
        "acceptance_tests": [
            {"name": "testOverrunClampsToZero", "body": "XCTAssertEqual(AppCore.remaining(total: 45, elapsed: 50), 0)"},
        ],
        "constraints": ["Keep duration calculation local to the device."],
        "manual_checks": ["Confirm the wording with shift workers."],
    }


def config_fixture(destinations=None):
    return {
        "name": "ShiftTimers",
        "bundle_id": "org.example.shift-timers",
        "minimum_ios": "17.0",
        "destinations": [] if destinations is None else destinations,
    }


MATRIX = [
    "platform=iOS Simulator,name=iPhone SE (3rd generation),OS=17.4",
    "platform=iOS Simulator,name=iPhone 16 Pro,OS=18.0",
]


def bundle_fixture(destinations=None):
    plan = plan_fixture()
    receipt = {"input_hash": "a" * 64, "policy_hash": "b" * 64,
               "output_hash": "c" * 64, "gates_hash": "d" * 64}
    binding = {
        "research_workflow_id": "e" * 24,
        "dataset_hash": "f" * 64,
        "batch_index": 0,
        "opportunity_index": 1,
        "opportunity_hash": "0" * 64,
        "coverage_hash": "9" * 64,
        "analysis": {**receipt, "task_id": "2" * 32},
        "review": {**receipt, "task_id": "3" * 32},
    }
    return {
        "id": "4" * 24, "app_config": config_fixture(destinations), "plan": plan,
        "review": {
            "task_id": "5" * 32, "status": "reported_complete", "verdict": "supported",
            "summary": "The test exercises the overrun case using the exposed function.",
            "checked_requirements": ["SHIFT-1"], "checked_tests": ["testOverrunClampsToZero"], "issues": [],
        },
        "source": {"id": digest(binding)[:24], "binding": binding, "synthetic": True},
    }


class AppConfigTests(unittest.TestCase):
    def test_empty_matrix_is_valid_for_scaffold_and_invalid_for_registration(self):
        self.assertEqual(app_contract.validate_app_config(config_fixture()), [])
        self.assertTrue(app_contract.validate_app_config(config_fixture(), require_destinations=True))
        self.assertEqual(app_contract.validate_app_config(config_fixture(MATRIX), require_destinations=True), [])

    def test_accepts_non_ascii_dns_label_encoding(self):
        config = {**config_fixture(), "bundle_id": "org.xn--example.shift-timers"}
        self.assertEqual(app_contract.validate_app_config(config), [])

    def test_rejects_illegal_config_fields_and_values(self):
        for changes in (
            {"name": "A"}, {"name": "_Shift"}, {"name": "1App"}, {"name": "X" * 41},
            {"name": "Élan"}, {"bundle_id": "dev.example.*"}, {"bundle_id": "example"},
            {"bundle_id": "dev..example"}, {"bundle_id": "dev.example/app"}, {"minimum_ios": "16.9"},
            {"minimum_ios": "17"}, {"minimum_ios": "17.0.0"}, {"minimum_ios": 17.0},
            {"another_key": "value"},
        ):
            with self.subTest(changes=changes):
                self.assertTrue(app_contract.validate_app_config({**config_fixture(), **changes}))

    def test_matrix_requires_distinct_explicit_phones_and_numeric_versions(self):
        for second in (
            "platform=iOS Simulator,name=iPhone SE (3rd generation),OS=18.0",
            "platform=iOS Simulator,name=iPhone 16 Pro,OS=17.4",
            "platform=iOS Simulator,name=iPhone 16 Pro,OS=17.4.0",
            "platform=iOS Simulator,name=iPhone 16 Pro,OS=16.0",
            "platform=iOS Simulator,name=iPhone 16 Pro,OS=latest",
            "platform=iOS Simulator,name=iPad Pro,OS=18.0",
            "platform=iOS Simulator,id=12345678,OS=18.0",
            "platform=iOS,name=iPhone 16 Pro,OS=18.0",
            "platform=iOS Simulator,name=iPhone 16 Pro,OS=18.0,id=unexpected",
        ):
            with self.subTest(second=second):
                self.assertTrue(app_contract.validate_app_config(config_fixture([MATRIX[0], second])))


class ProductPlanTests(unittest.TestCase):
    def test_accepts_a_bounded_evidence_backed_behavior_test(self):
        plan = plan_fixture()
        self.assertEqual(app_contract.validate_product_plan(plan, "1" * 32, {"row-1", "row-2"}), [])
        self.assertEqual(app_contract.unit_test_ids(plan), ["ProductAcceptanceTests/testOverrunClampsToZero()"])

    def test_rejects_empty_malformed_blocked_or_oversize_plans(self):
        for changes in (
            {"status": "blocked"}, {"title": "  "}, {"foo": "bar"}, {"evidence_ids": []},
            {"evidence_ids": ["row-1", "row-1"]}, {"evidence_ids": [{}]},
            {"requirements": []}, {"acceptance_tests": []},
            {"constraints": ["x" * 60000]}, {"core_source": "x" * 20001},
            {"core_source": "// import Foundation\n// enum AppCore {}"},
            {"core_source": 'import Foundation\nlet text = "enum AppCore {}"'},
        ):
            with self.subTest(key=next(iter(changes))):
                self.assertTrue(app_contract.validate_product_plan({**plan_fixture(), **changes}))
        self.assertTrue(app_contract.validate_product_plan(None))
        self.assertTrue(app_contract.validate_product_plan(plan_fixture(), "different", {"row-1"}))
        self.assertTrue(app_contract.validate_product_plan(plan_fixture(), evidence_ids={"unrelated"}))

    def test_rejects_unknown_duplicate_or_unmapped_tests(self):
        for names in ([], ["testUndeclared"], ["testOverrunClampsToZero"] * 2):
            plan = plan_fixture()
            plan["requirements"][0]["test_names"] = names
            with self.subTest(names=names):
                self.assertTrue(app_contract.validate_product_plan(plan))

        for name in ("notXCTest", "test🚀", "testOverrunClampsToZero", "testUnmapped"):
            plan = plan_fixture()
            plan["acceptance_tests"].append({**plan["acceptance_tests"][0], "name": name})
            with self.subTest(name=name):
                self.assertTrue(app_contract.validate_product_plan(plan))

    def test_rejects_trivial_or_disabled_test_bodies(self):
        for body in (
            "", " " * 3001, "// XCTAssertEqual(AppCore.remaining(total: 45, elapsed: 50), 0)",
            'let text = "XCTAssertEqual(AppCore.remaining(total: 45, elapsed: 50), 0)"',
            "XCTAssert(true)", "XCTAssertFalse(false)", "XCTAssertEqual(42, 42)",
            'XCTFail("placeholder")', "XCTAssertEqual(1, 2)",
            'throw XCTSkip("later")\nXCTAssertEqual(AppCore.remaining(total: 45, elapsed: 50), 0)',
            'XCTExpectFailure("later")\nXCTAssertEqual(AppCore.remaining(total: 45, elapsed: 50), 0)',
            'XCTAssertTrue(AppCore.satisfies(requirementID: "SHIFT-1"))',
            "}\nfunc anotherTest() {\nXCTAssertEqual(AppCore.remaining(total: 45, elapsed: 50), 0)",
        ):
            plan = plan_fixture()
            plan["acceptance_tests"][0]["body"] = body
            with self.subTest(body=body[:100]):
                self.assertTrue(app_contract.validate_product_plan(plan))

    def test_rejects_a_direct_failure_following_a_behavior_assertion(self):
        plan = plan_fixture()
        plan["acceptance_tests"][0]["body"] += '; XCTFail("Always fails")'
        self.assertTrue(app_contract.validate_product_plan(plan))

    def test_rejects_await_in_a_synchronous_acceptance_test(self):
        plan = plan_fixture()
        plan["acceptance_tests"][0]["body"] = """
let remaining = await AppCore.remaining(total: 45, elapsed: 50)
XCTAssertEqual(remaining, 0)
"""
        self.assertTrue(app_contract.validate_product_plan(plan))

    def test_accepts_comments_literals_and_conditional_failure_in_a_behavior_test(self):
        plan = plan_fixture()
        plan["acceptance_tests"][0]["body"] = """/* XCTSkip("later") /* await nested } */ */
let elapsed = Int("50")
guard let elapsed else {
    XCTFail("Elapsed must be an integer")
    return
}
XCTAssertEqual(AppCore.remaining(total: 45, elapsed: elapsed), 0, "Overrun } after await")
"""
        self.assertEqual(app_contract.validate_product_plan(plan), [])


class CanonicalContractTests(unittest.TestCase):
    def test_preserves_plan_and_source_binding(self):
        bundle = bundle_fixture()
        contract = app_contract.make_contract(bundle)
        self.assertEqual(app_contract.validate_contract(contract), [])
        self.assertEqual(contract["plan"], bundle["plan"])
        self.assertEqual(contract["origin"]["plan_id"], bundle["id"])
        self.assertEqual(contract["origin"]["opportunity_id"], bundle["source"]["id"])
        self.assertEqual(contract["origin"]["review"], bundle["source"]["binding"]["review"])
        self.assertTrue(contract["origin"]["synthetic"])
        bundle["plan"]["title"] = "Changed"
        self.assertEqual(contract["plan"]["title"], "Shift Timers")

    def test_rejects_a_negative_product_review_or_inconsistent_provenance(self):
        bundle = bundle_fixture()
        bundle["review"]["verdict"] = "rejected"
        with self.assertRaises(ValueError):
            app_contract.make_contract(bundle)
        contract = app_contract.make_contract(bundle_fixture())
        contract["origin"]["analysis"]["output_hash"] = "a" * 64
        self.assertTrue(app_contract.validate_contract(contract))

    def test_mandatory_rules_cannot_be_renamed_replaced_omitted_or_duplicated(self):
        valid = app_contract.make_contract(bundle_fixture())
        for mutation in ("renamed", "wrong check", "missing", "duplicated", "unknown"):
            contract = deepcopy(valid)
            if mutation == "renamed":
                contract["rules"][0]["id"] = "OTHER-001"
            elif mutation == "wrong check":
                contract["rules"][0]["check"] = "spec_sync"
            elif mutation == "missing":
                contract["rules"].pop()
            elif mutation == "duplicated":
                contract["rules"].append(contract["rules"][0])
            else:
                contract["rules"].append({"id": "ANY-001", "check": "shell_command"})
            with self.subTest(mutation=mutation):
                self.assertTrue(app_contract.validate_contract(contract))

    def test_projection_is_consumable_by_registered_verifier(self):
        contract = app_contract.make_contract(bundle_fixture(MATRIX))
        verification = app_contract.verification_from_contract(contract)
        self.assertEqual(validate_config(verification), [])
        self.assertEqual(verification, {
            "kind": "xcode", "project": "ShiftTimers.xcodeproj", "scheme": "ShiftTimers",
            "test_plan": "Acceptance", "destinations": MATRIX, "timeout_seconds": 300,
            "expected_test_ids": [
                "ProductAcceptanceTests/testOverrunClampsToZero()",
                "LayoutTests/testMainContentFitsDefaultSize()",
                "LayoutTests/testMainContentFitsAccessibilitySize()",
            ],
            "protected_paths": ["Tests", "UITests", "Acceptance.xctestplan", "CLAUDE.md",
                                "Pusula.json", "spec.json", "verification.json", "Sources/ShiftTimersApp.swift"],
        })
        self.assertIn("Sources/ShiftTimersApp.swift", app_contract.render_claude(contract))
        self.assertEqual(app_contract.spec_from_contract(contract)["requirements"], [
            {"id": "SHIFT-1", "description": "Remaining minutes stop at zero.",
             "test_ids": ["ProductAcceptanceTests/testOverrunClampsToZero()"]},
        ])

    def test_checks_generated_projections_and_rejects_edited_or_linked_instructions(self):
        contract = app_contract.make_contract(bundle_fixture())
        self.assertEqual(app_contract.verification_from_contract(contract)["destinations"], [])
        with TemporaryDirectory() as directory:
            project = Path(directory)
            files = app_contract.contract_files(contract)
            self.assertEqual(set(files), {"Pusula.json", "CLAUDE.md", "spec.json", "verification.json"})
            for name, contents in files.items():
                (project / name).write_text(contents, encoding="utf-8")
            self.assertEqual(app_contract.check_contract_files(project), [])
            self.assertTrue(app_contract.check_contract_files(project, require_destinations=True))

            instructions = project / "CLAUDE.md"
            self.assertIn("Confirm the wording with shift workers.", files["CLAUDE.md"])
            instructions.write_text("Changed instructions\n", encoding="utf-8")
            self.assertTrue(any("CLAUDE.md" in error for error in app_contract.check_contract_files(project)))

            copy = project / "contents.md"
            copy.write_text(files["CLAUDE.md"], encoding="utf-8")
            instructions.unlink()
            instructions.symlink_to(copy)
            self.assertTrue(any("CLAUDE.md" in error for error in app_contract.check_contract_files(project)))
