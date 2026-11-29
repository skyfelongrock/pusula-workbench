"""Render and inspect the native SwiftUI starter project without invoking Xcode."""

import hashlib
import json
from pathlib import Path
import re
import textwrap
import unicodedata
import uuid
import xml.etree.ElementTree as ET

from .app_contract import LAYOUT_TEST_IDS, unit_test_ids, validate_app_config, validate_product_plan
from .io import read_bounded


# Xcode writes comments alongside object references and uses the old-style ASCII plist format.
_TOKEN = re.compile(
    r'(?P<space>\s+|//[^\n]*|/\*[\s\S]*?\*/)|(?P<quoted>"(?:\\.|[^"\\])*")'
    r'|(?P<punct>[{}()=;,])|(?P<atom>(?:[A-Za-z0-9_.+$-]|/(?![/*]))+)', re.DOTALL)
_BARE = re.compile(r"[A-Za-z0-9_./+$-]+\Z")
_PBX_ESCAPES = {"a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v",
                '"': '"', "\\": "\\", "/": "/"}


def _pbx_escape(match):
    escape = match[1]
    if len(escape) == 5 and escape.startswith("U"):
        return chr(int(escape[1:], 16))
    if escape not in _PBX_ESCAPES:
        raise ValueError(f"Unsupported OpenStep escape: {escape}")
    return _PBX_ESCAPES[escape]


def parse_pbx(text):
    def tokens():
        pos = 0
        while pos < len(text):
            match = _TOKEN.match(text, pos)
            if match is None:
                raise ValueError(f"Invalid OpenStep token at offset {pos}")
            pos = match.end()
            if match.lastgroup == "space":
                continue
            value = match[0]
            if match.lastgroup == "quoted":
                value = re.sub(r"\\(U[0-9a-fA-F]{4}|.)", _pbx_escape, value[1:-1], flags=re.DOTALL)
            yield match.lastgroup, value
        yield "end", ""

    stream = tokens()
    current = next(stream)

    def take():
        nonlocal current
        old, current = current, next(stream)
        return old[1]

    def expect(punctuation):
        if current != ("punct", punctuation):
            raise ValueError(f"Expected OpenStep punctuation {punctuation!r}")
        take()

    def string():
        if current[0] not in ("quoted", "atom"):
            raise ValueError("Expected OpenStep string")
        return take()

    def value(depth=0):
        if depth > 80:
            raise ValueError("PBX nesting exceeds limit")
        if current == ("punct", "{"):
            take()
            result = {}
            while current != ("punct", "}"):
                key = string()
                if key in result:
                    raise ValueError(f"Duplicate PBX key {key}")
                expect("=")
                result[key] = value(depth + 1)
                expect(";")
            take()
            return result
        if current == ("punct", "("):
            take()
            items = []
            while current != ("punct", ")"):
                items.append(value(depth + 1))
                if current == ("punct", ")"):
                    break
                expect(",")
            take()
            return items
        return string()

    result = value()
    if current[0] != "end" or not isinstance(result, dict):
        raise ValueError("Invalid PBX document")
    return result


def serialize_pbx(graph):
    def encode(value, depth):
        indent = "\t" * depth
        inner = indent + "\t"
        if isinstance(value, dict):
            return "{\n" + "".join(
                f"{inner}{encode(k, depth + 1)} = {encode(v, depth + 1)};\n"
                for k, v in value.items()) + indent + "}"
        if isinstance(value, list):
            return "(\n" + "".join(inner + encode(v, depth + 1) + ",\n" for v in value) + indent + ")"
        if _BARE.fullmatch(value) and "//" not in value:
            return value
        return json.dumps(value, ensure_ascii=False)
    return "// !$*UTF8*$!\n" + encode(graph, 0) + "\n"


def _id(label):
    return hashlib.sha256(label.encode()).hexdigest()[:24].upper()


def _target_names(name):
    return (name, name + "Tests", name + "UITests")


def _graph(app):
    name = app["name"]
    objects = {}

    def add(label, isa, **fields):
        identifier = _id(label)
        if identifier in objects:
            raise ValueError(f"Duplicate project object: {label}")
        objects[identifier] = {"isa": isa, **fields}
        return identifier

    def configurations(owner, common):
        configurations = []
        for mode in ("Debug", "Release"):
            settings = dict(common)
            if mode == "Debug":
                settings.update(ENABLE_TESTABILITY="YES", SWIFT_OPTIMIZATION_LEVEL="-Onone")
            configurations.append(add(f"config/{owner}/{mode}", "XCBuildConfiguration",
                                      name=mode, buildSettings=settings))
        return add("configs/" + owner, "XCConfigurationList", buildConfigurations=configurations,
                   defaultConfigurationIsVisible="0", defaultConfigurationName="Release")

    targets = _target_names(name)
    groups, products, target_ids = [], [], []
    sources = ((name + "App.swift", "ContentView.swift", "AppCore.swift"),
               ("ProductAcceptanceTests.swift",), ("LayoutTests.swift",))
    root = _id("project")
    app_id = _id("target/app")
    for ix, (role, directory, kind) in enumerate(zip(
            ("app", "unit", "ui"), ("Sources", "Tests", "UITests"),
            ("application", "bundle.unit-test", "bundle.ui-testing"))):
        target = targets[ix]
        children, build_files = [], []
        for filename in sources[ix]:
            path = directory + "/" + filename
            ref = add("file/" + path, "PBXFileReference", lastKnownFileType="sourcecode.swift",
                      path=filename, sourceTree="<group>")
            children.append(ref)
            build_files.append(add("build/" + path, "PBXBuildFile", fileRef=ref))
        groups.append(add("group/" + directory, "PBXGroup", children=children, path=directory, sourceTree="<group>"))
        phases = []
        for phase in ("Sources", "Frameworks", "Resources"):
            phases.append(add(f"phase/{role}/{phase}", f"PBX{phase}BuildPhase", buildActionMask="2147483647",
                              files=build_files if phase == "Sources" else [], runOnlyForDeploymentPostprocessing="0"))
        is_app = role == "app"
        product = add("product/" + role, "PBXFileReference", includeInIndex="0",
                      explicitFileType="wrapper.application" if is_app else "wrapper.cfbundle",
                      path=target + (".app" if is_app else ".xctest"), sourceTree="BUILT_PRODUCTS_DIR")
        products.append(product)
        settings = {
            "PRODUCT_NAME": "$(TARGET_NAME)", "PRODUCT_BUNDLE_IDENTIFIER": app["bundle_id"] +
            ("", ".tests", ".uitests")[ix], "GENERATE_INFOPLIST_FILE": "YES",
            "SDKROOT": "iphoneos", "SUPPORTED_PLATFORMS": "iphoneos iphonesimulator",
            "TARGETED_DEVICE_FAMILY": "1", "IPHONEOS_DEPLOYMENT_TARGET": app["minimum_ios"],
            "SWIFT_VERSION": "5.0", "CURRENT_PROJECT_VERSION": "1", "MARKETING_VERSION": "1.0",
        }
        dependencies = []
        if is_app:
            settings.update(PRODUCT_MODULE_NAME="PusulaProduct_" + name,
                            INFOPLIST_KEY_UILaunchScreen_Generation="YES",
                            INFOPLIST_KEY_UIApplicationSceneManifest_Generation="YES")
        else:
            proxy = add("proxy/" + role, "PBXContainerItemProxy", containerPortal=root, proxyType="1",
                        remoteGlobalIDString=app_id, remoteInfo=name)
            dependencies.append(add("dependency/" + role, "PBXTargetDependency", target=app_id, targetProxy=proxy))
            settings["SKIP_INSTALL"] = "YES"
            if role == "unit":
                settings.update(BUNDLE_LOADER="$(TEST_HOST)", TEST_HOST=f"$(BUILT_PRODUCTS_DIR)/{name}.app/{name}")
            else:
                settings["TEST_TARGET_NAME"] = name
        target_ids.append(add("target/" + role, "PBXNativeTarget", name=target, productName=target,
                              productReference=product, productType="com.apple.product-type." + kind,
                              buildConfigurationList=configurations(role, settings), buildPhases=phases,
                              dependencies=dependencies, buildRules=[]))

    product_group = add("products", "PBXGroup", children=products, name="Products", sourceTree="<group>")
    plan_ref = add("file/Acceptance.xctestplan", "PBXFileReference", lastKnownFileType="text",
                   path="Acceptance.xctestplan", sourceTree="<group>")
    main = add("main", "PBXGroup", children=groups + [plan_ref, product_group], sourceTree="<group>")
    add("project", "PBXProject", attributes={"LastUpgradeCheck": "1500", "TargetAttributes": {
        target_id: ({"CreatedOnToolsVersion": "15.0", "TestTargetID": app_id} if target_id != app_id
                    else {"CreatedOnToolsVersion": "15.0"}) for target_id in target_ids}},
        buildConfigurationList=configurations("project", {"CLANG_ENABLE_MODULES": "YES", "SDKROOT": "iphoneos"}),
        compatibilityVersion="Xcode 14.0", developmentRegion="en", hasScannedForEncodings="0",
        knownRegions=["en", "Base"], mainGroup=main, productRefGroup=product_group,
        projectDirPath="", projectRoot="", targets=target_ids)
    return {"archiveVersion": "1", "classes": {}, "objectVersion": "56", "objects": objects, "rootObject": root}


def _reference(name, role):
    return {"containerPath": f"container:{name}.xcodeproj", "identifier": _id("target/" + role),
            "name": {"app": name, "unit": name + "Tests", "ui": name + "UITests"}[role]}


def _test_plan(name):
    return {
        "configurations": [{"id": str(uuid.uuid5(uuid.NAMESPACE_URL, name + "/Acceptance")).upper(),
                            "name": "Acceptance", "options": {}}],
        "defaultOptions": {"targetForVariableExpansion": _reference(name, "app")},
        "testTargets": [{"target": _reference(name, role)} for role in ("unit", "ui")],
        "version": 1,
    }


def _scheme(name):
    def buildable(parent, role):
        ref = _reference(name, role)
        ET.SubElement(parent, "BuildableReference", BuildableIdentifier="primary",
                      BlueprintIdentifier=ref["identifier"], BlueprintName=ref["name"],
                      BuildableName=ref["name"] + (".app" if role == "app" else ".xctest"),
                      ReferencedContainer=ref["containerPath"])

    root = ET.Element("Scheme", LastUpgradeVersion="1500", version="1.7")
    build = ET.SubElement(root, "BuildAction", parallelizeBuildables="YES", buildImplicitDependencies="YES")
    entries = ET.SubElement(build, "BuildActionEntries")
    for role in ("app", "unit", "ui"):
        app_action = "YES" if role == "app" else "NO"
        entry = ET.SubElement(entries, "BuildActionEntry", buildForTesting="YES", buildForRunning=app_action,
                              buildForProfiling=app_action, buildForArchiving=app_action, buildForAnalyzing=app_action)
        buildable(entry, role)
    debugger = {"selectedDebuggerIdentifier": "Xcode.DebuggerFoundation.Debugger.LLDB",
                "selectedLauncherIdentifier": "Xcode.DebuggerFoundation.Launcher.LLDB"}
    test = ET.SubElement(root, "TestAction", buildConfiguration="Debug", **debugger,
                         shouldUseLaunchSchemeArgsEnv="YES")
    plans = ET.SubElement(test, "TestPlans")
    ET.SubElement(plans, "TestPlanReference", reference="container:Acceptance.xctestplan", default="YES")
    launch = ET.SubElement(root, "LaunchAction", buildConfiguration="Debug", **debugger, launchStyle="0",
                           useCustomWorkingDirectory="NO", ignoresPersistentStateOnLaunch="NO",
                           debugDocumentVersioning="YES", allowLocationSimulation="YES")
    buildable(ET.SubElement(launch, "BuildableProductRunnable", runnableDebuggingMode="0"), "app")
    profile = ET.SubElement(root, "ProfileAction", buildConfiguration="Release", shouldUseLaunchSchemeArgsEnv="YES",
                            savedToolIdentifier="", useCustomWorkingDirectory="NO", debugDocumentVersioning="YES")
    buildable(ET.SubElement(profile, "BuildableProductRunnable", runnableDebuggingMode="0"), "app")
    ET.SubElement(root, "AnalyzeAction", buildConfiguration="Debug")
    ET.SubElement(root, "ArchiveAction", buildConfiguration="Release", revealArchiveInOrganizer="YES")
    return root


def _swift_string(text):
    escaped = {'"': r'\"', "\\": r"\\", "\n": r"\n", "\t": r"\t", "\r": r"\r"}
    characters = []
    for ch in text:
        if ch in escaped:
            characters.append(escaped[ch])
        elif unicodedata.category(ch).startswith("C") or ch in "\u2028\u2029":
            characters.append(f"\\u{{{ord(ch):x}}}")
        else:
            characters.append(ch)
    return '"' + "".join(characters) + '"'


def _unit_source(name, plan):
    methods = []
    for case, expected in zip(plan["acceptance_tests"], unit_test_ids(plan), strict=True):
        method = case["name"]
        if f"ProductAcceptanceTests/{method}()" != expected:
            raise ValueError("Product test ID and Swift method disagree")
        body = textwrap.indent(case["body"].strip("\n"), "        ")
        methods.append(f"    func {method}() throws {{\n{body}\n    }}")
    return ("import Foundation\nimport XCTest\n@testable import PusulaProduct_" + name +
            "\n\nfinal class ProductAcceptanceTests: XCTestCase {\n" + "\n\n".join(methods) + "\n}\n")


def _layout_source():
    default, accessible = [test_id.split("/")[1] for test_id in LAYOUT_TEST_IDS]
    return f'''import XCTest

final class LayoutTests: XCTestCase {{
    @MainActor
    func {default} {{
        checkMainContent(accessibilitySize: false)
    }}

    @MainActor
    func {accessible} {{
        checkMainContent(accessibilitySize: true)
    }}

    @MainActor
    private func checkMainContent(accessibilitySize: Bool) {{
        let app = XCUIApplication()
        app.launchEnvironment["PUSULA_ACCESSIBILITY_TEST"] = accessibilitySize ? "1" : "0"
        app.launch()
        let content = app.descendants(matching: .any).matching(identifier: "pusula.main-content").firstMatch
        XCTAssertTrue(content.waitForExistence(timeout: 10))
        XCTAssertTrue(content.isHittable)
        let frame = content.frame
        XCTAssertGreaterThan(frame.width, 0)
        XCTAssertGreaterThan(frame.height, 0)
        XCTAssertTrue(app.windows.firstMatch.frame.insetBy(dx: -1, dy: -1).contains(frame))
    }}
}}
'''


def render_ios_files(app_config, plan):
    errors = validate_app_config(app_config) + validate_product_plan(plan)
    if errors:
        raise ValueError("; ".join(errors))
    name = app_config["name"]
    project = name + ".xcodeproj"
    scheme = _scheme(name)
    ET.indent(scheme)
    return {
        project + "/project.pbxproj": serialize_pbx(_graph(app_config)),
        f"{project}/xcshareddata/xcschemes/{name}.xcscheme":
            '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(scheme, encoding="unicode") + "\n",
        "Acceptance.xctestplan": json.dumps(_test_plan(name), indent=2) + "\n",
        f"Sources/{name}App.swift": f'''import Foundation
import SwiftUI

@main
struct {name}App: App {{
    var body: some Scene {{
        WindowGroup {{
            switch ProcessInfo.processInfo.environment["PUSULA_ACCESSIBILITY_TEST"] {{
            case "1": ContentView().dynamicTypeSize(.accessibility5)
            case "0": ContentView().dynamicTypeSize(.large)
            default: ContentView()
            }}
        }}
    }}
}}
''',
        "Sources/ContentView.swift": f'''import SwiftUI

struct ContentView: View {{
    var body: some View {{
        VStack(alignment: .leading, spacing: 12) {{
            Text(verbatim: {_swift_string(plan["title"])}).font(.title)
            Text(verbatim: {_swift_string(plan["goal"])})
        }}
        .fixedSize(horizontal: false, vertical: true)
        .padding()
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("pusula.main-content")
    }}
}}
''',
        "Sources/AppCore.swift": plan["core_source"].rstrip() + "\n",
        "Tests/ProductAcceptanceTests.swift": _unit_source(name, plan),
        "UITests/LayoutTests.swift": _layout_source(),
    }


def _contained(root, relative):
    path = Path(relative)
    if (path.is_absolute() or ".." in path.parts or ".git" in path.parts
            or any(char in str(path) for char in ("$", "\\", "\x00", "~"))):
        raise ValueError(f"Invalid project-relative path: {relative}")
    current = root
    for part in path.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"Symlink in Xcode project path: {relative}")
    return current


def _contents(root, relative):
    path = _contained(root, relative)
    if not path.is_file():
        raise ValueError(f"Missing project file: {relative}")
    return read_bounded(path, 4 * 1024 * 1024).decode("utf-8")


def _check_graph(root, actual, app):
    baseline = _graph(app)
    objects = actual["objects"]
    if not isinstance(objects, dict) or {k: v for k, v in actual.items() if k != "objects"} != {
            k: v for k, v in baseline.items() if k != "objects"}:
        raise ValueError("PBX project header or root object differs")
    # Check each connected required object, including target/configuration/dependency links.
    # Group membership and build phase files can grow as the app gains code and resources.
    expandable = {"PBXGroup": "children", "PBXSourcesBuildPhase": "files",
                  "PBXResourcesBuildPhase": "files", "PBXFrameworksBuildPhase": "files"}
    for identifier, expected in baseline["objects"].items():
        obj = objects.get(identifier)
        isa = expected["isa"]
        if not isinstance(obj, dict) or obj.keys() != expected.keys():
            raise ValueError(f"Missing or changed {isa} fields: {identifier}")
        for key, value in expected.items():
            found = obj[key]
            if key == expandable.get(isa):
                if not isinstance(found, list) or len(found) != len(set(found)) or not set(value) <= set(found):
                    raise ValueError(f"Invalid {isa}.{key} membership: {identifier}")
            elif found != value:
                if key == "buildSettings" and isinstance(found, dict):
                    changed = sorted(k for k in found.keys() | value.keys() if found.get(k) != value.get(k))
                    raise ValueError(f"{expected['name']} configuration differs in {', '.join(changed)} ({identifier})")
                raise ValueError(f"Required {isa}.{key} differs: {identifier}")
    extra_types = {"PBXGroup", "PBXFileReference", "PBXBuildFile"}
    for identifier, obj in objects.items():
        if not isinstance(obj, dict) or not re.fullmatch(r"[a-fA-F0-9]{24}", identifier):
            raise ValueError("Invalid PBX object")
        if identifier not in baseline["objects"] and obj.get("isa") not in extra_types:
            raise ValueError(f"Unsupported additional PBX object: {obj.get('isa')}")

    # Resolve actual file references through their parent groups. A second group
    # parent changes how Xcode resolves <group> paths, even for a required file.
    project = objects[actual["rootObject"]]
    todo = [(project["mainGroup"], Path("."))]
    seen = set()
    references = {}
    while todo:
        identifier, parent = todo.pop()
        if identifier in seen:
            raise ValueError(f"Ambiguous PBX group membership: {identifier}")
        seen.add(identifier)
        obj = objects[identifier]
        isa, tree = obj["isa"], obj["sourceTree"]
        if tree == "BUILT_PRODUCTS_DIR" and identifier in baseline["objects"] and isa == "PBXFileReference":
            continue
        if tree not in ("<group>", "SOURCE_ROOT") or isa not in ("PBXGroup", "PBXFileReference"):
            raise ValueError(f"Unsupported group child: {identifier}")
        path = obj.get("path", "") if isa == "PBXGroup" else obj["path"]
        relative = (parent if tree == "<group>" else Path(".")) / path
        location = _contained(root, relative)
        if isa == "PBXGroup":
            if not location.is_dir() or not isinstance(obj["children"], list):
                raise ValueError(f"Missing or malformed PBX group: {relative}")
            todo.extend((child, relative) for child in obj["children"])
        else:
            if not location.exists():
                raise ValueError(f"Missing PBX file reference: {relative}")
            references[identifier] = relative
    required_sources = {}
    for phase_id, obj in baseline["objects"].items():
        if obj["isa"] == "PBXSourcesBuildPhase":
            for build_id in obj["files"]:
                required_sources[references[objects[build_id]["fileRef"]]] = phase_id
    for target_id in project["targets"]:
        target = objects[target_id]
        for phase_id in target["buildPhases"]:
            phase = objects[phase_id]
            paths = set()
            for build_id in phase["files"]:
                build = objects[build_id]
                if build.get("isa") != "PBXBuildFile":
                    raise ValueError(f"Invalid build file: {build_id}")
                relative = references[build["fileRef"]]
                if relative in required_sources and required_sources[relative] != phase_id:
                    raise ValueError(f"Required source in the wrong build phase: {relative}")
                if relative in paths:
                    raise ValueError(f"Duplicate build input: {relative}")
                paths.add(relative)
                if phase["isa"] == "PBXSourcesBuildPhase" and not (root / relative).is_file():
                    raise ValueError(f"Missing source file: {relative}")


def _scheme_node(element):
    # Whitespace, XML attribute order, and generated upgrade metadata are immaterial.
    attributes = {k: v for k, v in element.attrib.items() if k != "LastUpgradeVersion"}
    return (element.tag, attributes, [_scheme_node(child) for child in element])


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate test plan key {key}")
        result[key] = value
    return result


def validate_ios_files(project, app_config, plan):
    """Check project structure and acceptance files. Swift execution requires Xcode."""
    root = Path(project)
    if root.is_symlink() or not root.is_dir():
        return ["Missing or symlinked Xcode project directory"]
    try:
        expected_files = render_ios_files(app_config, plan)
    except ValueError as exc:
        return [str(exc)]
    errors = []
    for relative, expected in expected_files.items():
        try:
            if relative in ("Sources/AppCore.swift", "Sources/ContentView.swift"):
                if not _contained(root, relative).is_file():
                    raise ValueError("Required Swift source missing")
                continue
            actual = _contents(root, relative)
            if relative.endswith(".pbxproj"):
                _check_graph(root, parse_pbx(actual), app_config)
            elif relative.endswith(".xcscheme"):
                if _scheme_node(ET.fromstring(actual)) != _scheme_node(_scheme(app_config["name"])):
                    raise ValueError("Shared scheme actions, test plan or target references differ")
            elif relative.endswith(".xctestplan"):
                parsed = json.loads(actual, object_pairs_hook=_unique_keys)
                # Strict JSON types matter: in Python True and 1 compare equal.
                if json.dumps(parsed, sort_keys=True) != json.dumps(_test_plan(app_config["name"]), sort_keys=True):
                    raise ValueError("Acceptance test plan configurations, options or target references differ")
            elif actual != expected:
                raise ValueError("Generated Swift acceptance source differs from its contract")
        except (ValueError, KeyError, TypeError, OSError, RecursionError, ET.ParseError) as exc:
            errors.append(f"{relative}: {exc}")
    return errors
