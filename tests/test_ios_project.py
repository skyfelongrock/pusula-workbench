import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import xml.etree.ElementTree as ET

from pusula.ios_project import parse_pbx, render_ios_files, serialize_pbx, validate_ios_files


APP = {"name": "ShiftTimer", "bundle_id": "com.example.shifttimer", "minimum_ios": "17.0", "destinations": []}
PLAN = {
    "task_id": "product_plan_fixture", "status": "reported_complete",
    "title": 'Shift "Timer" \\(danger)', "goal": "Choose a duration before each shift.",
    "target_user": "Shift workers", "rationale": "Workers need repeatable durations.",
    "evidence_ids": ["ev1"], "requirements": [
        {"id": "R1", "description": "Convert a positive duration to seconds.",
         "test_names": ["testDurationInSeconds"]}],
    "core_source": "import Foundation\n\nenum AppCore {\n    static func seconds(_ minutes: Int) -> Int { minutes * 60 }\n}",
    "acceptance_tests": [{"name": "testDurationInSeconds", "body": "XCTAssertEqual(AppCore.seconds(2), 120)"}],
    "constraints": ["Works offline"], "manual_checks": ["Check the duration picker on a phone."],
}


class NativeProjectTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.files = render_ios_files(APP, PLAN)
        for name, value in self.files.items():
            path = self.root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text(value)
        self.pbx_path = self.root / "ShiftTimer.xcodeproj/project.pbxproj"
        self.scheme = next(self.root.rglob("*.xcscheme"))
        self.graph = parse_pbx(self.pbx_path.read_text())
        self.objects = self.graph["objects"]
        self.project = self.objects[self.graph["rootObject"]]
        self.targets = {self.objects[i]["name"]: self.objects[i] for i in self.project["targets"]}

    def check(self):
        return validate_ios_files(self.root, APP, PLAN)

    def save_graph(self):
        self.pbx_path.write_text(serialize_pbx(self.graph))

    def source_phase(self, target):
        return next(self.objects[i] for i in target["buildPhases"]
                    if self.objects[i]["isa"] == "PBXSourcesBuildPhase")

    def test_rendered_files_and_connected_targets(self):
        self.assertEqual(self.files, render_ios_files(APP, PLAN))
        self.assertEqual([], self.check())
        self.assertEqual("56", self.graph["objectVersion"])
        self.assertEqual(set(self.targets), {"ShiftTimer", "ShiftTimerTests", "ShiftTimerUITests"})
        for name, target in self.targets.items():
            sources = self.source_phase(target)["files"]
            self.assertEqual(len(sources), 3 if name == APP["name"] else 1)
            if name != APP["name"]:
                dependency = self.objects[target["dependencies"][0]]
                self.assertEqual(self.objects[dependency["target"]]["name"], APP["name"])
        self.assertIn(r'Shift \"Timer\" \\(danger)', self.files["Sources/ContentView.swift"])
        self.assertIn("XCTAssertEqual(AppCore.seconds(2), 120)", self.files["Tests/ProductAcceptanceTests.swift"])
        self.assertIn("pusula.main-content", self.files["UITests/LayoutTests.swift"])

    def test_missing_source_membership_in_each_target(self):
        for target in self.targets.values():
            with self.subTest(target=target["name"]):
                files = self.source_phase(target)["files"]
                removed = files.pop()
                self.save_graph()
                self.assertTrue(self.check())
                files.append(removed)

    def test_additional_source_membership_and_openstep_comments(self):
        phase = self.source_phase(self.targets["ShiftTimer"])
        file_ref = self.objects[phase["files"][0]]["fileRef"]
        parent = next(obj for obj in self.objects.values() if file_ref in obj.get("children", []))
        new_ref, build = "1234567890ABCDEF00000001", "1234567890ABCDEF00000002"
        self.objects[new_ref] = {**self.objects[file_ref], "path": "ShiftList.swift"}
        parent["children"].append(new_ref)
        phase["files"].append(build)
        self.objects[build] = {"isa": "PBXBuildFile", "fileRef": new_ref}
        (self.root / "Sources/ShiftList.swift").write_text("struct ShiftList {}\n")
        self.save_graph()
        self.pbx_path.write_text(self.pbx_path.read_text().replace(new_ref, new_ref + " /* ShiftList.swift */"))
        self.assertEqual([], self.check())

    def test_deployment_platform_host_and_conditional_override(self):
        target = self.targets["ShiftTimerTests"]
        settings = self.objects[self.objects[target["buildConfigurationList"]]["buildConfigurations"][0]]["buildSettings"]
        for key, value in (("IPHONEOS_DEPLOYMENT_TARGET", "12.0"), ("SUPPORTED_PLATFORMS", "macosx"),
                           ("TEST_HOST", ""), ("IPHONEOS_DEPLOYMENT_TARGET[sdk=iphonesimulator*]", "13.0")):
            with self.subTest(key=key):
                original = settings.copy()
                settings[key] = value
                self.save_graph()
                self.assertTrue(self.check())
                settings.clear()
                settings.update(original)

    def test_reject_shell_phase_and_redirected_group(self):
        phase = self.source_phase(self.targets["ShiftTimer"])
        phase["isa"] = "PBXShellScriptBuildPhase"
        self.save_graph()
        self.assertTrue(self.check())
        phase["isa"] = "PBXSourcesBuildPhase"
        group = next(o for o in self.objects.values() if o.get("path") == "Sources")
        group["path"] = "../Sources"
        self.save_graph()
        self.assertTrue(self.check())

    def test_required_test_source_cannot_be_reused_in_app_target(self):
        tests_source = self.source_phase(self.targets["ShiftTimerTests"])["files"][0]
        self.source_phase(self.targets["ShiftTimer"])["files"].append(tests_source)
        self.save_graph()
        self.assertTrue(self.check())

    def test_hosted_unit_and_ui_dependencies_and_scheme_build_membership(self):
        for target_name in ("ShiftTimerTests", "ShiftTimerUITests"):
            target = self.targets[target_name]
            with self.subTest(target_name=target_name):
                dependency = target["dependencies"].pop()
                self.save_graph()
                self.assertTrue(self.check())
                target["dependencies"].append(dependency)
        self.save_graph()
        tree = ET.parse(self.scheme)
        entry = tree.find(".//BuildActionEntry")
        entry.set("buildForTesting", "NO")
        tree.write(self.scheme)
        self.assertTrue(self.check())

    def test_test_plan_exclusions_or_wrong_target_and_scheme_reference(self):
        path = self.root / "Acceptance.xctestplan"
        original = path.read_text()
        for change in ("skip", "missing", "wrong"):
            with self.subTest(change=change):
                plan = json.loads(original)
                entry = plan["testTargets"][0]
                if change == "skip":
                    entry["skippedTests"] = ["ProductAcceptanceTests"]
                elif change == "missing":
                    plan["testTargets"].pop()
                else:
                    entry["target"]["identifier"] = self.graph["rootObject"]
                path.write_text(json.dumps(plan))
                self.assertTrue(self.check())
        path.write_text(original)
        tree = ET.parse(self.scheme)
        tree.find(".//TestPlanReference").set("reference", "container:Other.xctestplan")
        tree.write(self.scheme)
        self.assertTrue(self.check())

    def test_dynamic_type_launch_harness_is_fixed_while_app_sources_can_change(self):
        for name in ("AppCore.swift", "ContentView.swift"):
            path = self.root / "Sources" / name
            path.write_text(path.read_text() + "// App development edit.\n")
        self.assertEqual(self.check(), [])
        harness = self.root / "Sources/ShiftTimerApp.swift"
        harness.write_text(harness.read_text().replace(".accessibility5", ".large"))
        errors = self.check()
        self.assertTrue(any("Sources/ShiftTimerApp.swift" in error for error in errors), errors)

    def test_required_file_changes_and_unsafe_inputs(self):
        tests = self.root / "Tests/ProductAcceptanceTests.swift"
        original = tests.read_text()
        tests.write_text(original.replace("120", "0"))
        self.assertTrue(self.check())
        tests.unlink()
        tests.symlink_to(self.root / "Sources/AppCore.swift")
        self.assertTrue(self.check())
        for bad in ("../Mallory", 'Bad"; shell', "1Bad"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                render_ios_files(dict(APP, name=bad), PLAN)
        bad = dict(PLAN, acceptance_tests=[{"name": "test() {}", "body": "XCTAssert(true)"}])
        with self.assertRaises(ValueError):
            render_ios_files(APP, bad)

    def test_openstep_unicode_escape_is_not_a_json_escape(self):
        self.assertEqual({"key": "Sources"}, parse_pbx(r'{key="Sou\U0072ces";}'))
        json_escape = self.pbx_path.read_text().replace("path = Sources;", r'path = "Sou\u0072ces";')
        self.pbx_path.write_text(json_escape)
        self.assertTrue(self.check())

    def test_invalid_or_ambiguous_openstep_document(self):
        for invalid in ("{}", "{rootObject=x; rootObject=y;}", "{ /* truncated"):
            self.pbx_path.write_text(invalid)
            self.assertTrue(self.check())
