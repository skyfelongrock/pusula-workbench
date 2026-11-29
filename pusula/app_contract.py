"""Validate accepted app inputs and project the required bootstrap files."""

from copy import deepcopy
import json
from pathlib import Path
import re

from .io import canonical_json, digest, parse_json, read_bounded
from .research import _array, _enum, _object, _text


_VERSION_PART = r"(?:0|[1-9][0-9]{0,8})"
_VERSION = rf"{_VERSION_PART}\.{_VERSION_PART}"
_DESTINATION = re.compile(
    rf"platform=iOS Simulator,name=(iPhone [A-Za-z0-9][A-Za-z0-9 ()-]*),OS=({_VERSION}(?:\.{_VERSION_PART})?)"
)
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9]{1,39}")
_DNS_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
_BUNDLE_ID = re.compile(rf"{_DNS_LABEL}(?:\.{_DNS_LABEL})+")
_TEST_NAME = re.compile(r"test[A-Za-z0-9_]*")
_APP_CONFIG_FIELDS = {"name", "bundle_id", "minimum_ios", "destinations"}

_MAX_PLAN_CHARS = 60000
_MAX_CORE_CHARS = 20000
_MAX_BODY_CHARS = 3000
_MAX_REQUIREMENTS = 12
_MAX_TESTS = 12

_STRING = {"type": "string"}
_STRINGS = _array(_STRING)
_REQUIREMENT = _object(id=_STRING, description=_STRING, test_names=_STRINGS)
_ACCEPTANCE_TEST = _object(name=_STRING, body=_STRING)
PRODUCT_PLAN_SCHEMA = _object(
    task_id=_STRING,
    status=_enum("reported_complete", "blocked"),
    title=_STRING,
    goal=_STRING,
    target_user=_STRING,
    rationale=_STRING,
    evidence_ids=_array(_STRING, "Unique supporting observation IDs from the selected source."),
    requirements=_array(_REQUIREMENT, "One to twelve requirements, each mapping to declared test names."),
    core_source={**_STRING, "description": "Foundation Swift declaring AppCore, at most 20000 characters."},
    acceptance_tests=_array(_ACCEPTANCE_TEST, "One to twelve synchronous XCTest bodies, at most 3000 characters each."),
    constraints=_STRINGS,
    manual_checks=_STRINGS,
)

LAYOUT_TEST_IDS = (
    "LayoutTests/testMainContentFitsDefaultSize()",
    "LayoutTests/testMainContentFitsAccessibilitySize()",
)


def _matches(value, pattern):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def _version(value):
    return tuple(int(part) for part in value.split(".")) + (0,) * (2 - value.count("."))


def validate_app_config(config, *, require_destinations=False):
    if not isinstance(config, dict) or config.keys() != _APP_CONFIG_FIELDS:
        return ["App config must contain exactly name, bundle_id, minimum_ios and destinations"]
    errors = []
    if not _matches(config["name"], _NAME):
        errors.append("name must be an ASCII Swift module identifier of 2 to 40 letters or digits")
    if not _matches(config["bundle_id"], _BUNDLE_ID):
        errors.append("bundle_id must be a non-wildcard reverse-DNS identifier")
    minimum = config["minimum_ios"]
    if not _matches(minimum, _VERSION) or _version(minimum) < (17, 0, 0):
        errors.append("minimum_ios must be a numeric major.minor version at or above 17.0")
        minimum = "17.0"
    floor = _version(minimum)
    destinations = config["destinations"]
    if not isinstance(destinations, list):
        return [*errors, "destinations must be a list"]
    if not destinations:
        if require_destinations:
            errors.append("Registration requires explicit iPhone simulator destinations")
        return errors

    pairs = set()
    for index, destination in enumerate(destinations):
        match = _DESTINATION.fullmatch(destination) if isinstance(destination, str) else None
        if match is None or match[1] != match[1].rstrip():
            errors.append(f"destinations[{index}] must specify an iPhone name and numeric OS on iOS Simulator")
            continue
        name, version = match[1], _version(match[2])
        if version < floor:
            errors.append(f"destinations[{index}] OS must be at or above minimum_ios")
        if (name, version) in pairs:
            errors.append(f"destinations[{index}] duplicates an iPhone name and OS")
        pairs.add((name, version))
    if len({name for name, _ in pairs}) < 2 or len({version for _, version in pairs}) < 2:
        errors.append("destinations must cover at least two distinct iPhone names and two distinct iOS versions")
    return errors


def _shape_errors(value, schema, path):
    if schema["type"] == "object":
        fields = schema["properties"]
        if not isinstance(value, dict) or value.keys() != fields.keys():
            return [f"{path} must contain exactly the required fields"]
        return [error for name, spec in fields.items()
                for error in _shape_errors(value[name], spec, f"{path}.{name}")]
    if schema["type"] == "array":
        minimum, maximum = {
            "requirements": (1, _MAX_REQUIREMENTS),
            "acceptance_tests": (1, _MAX_TESTS),
            "test_names": (1, _MAX_TESTS),
            "evidence_ids": (1, _MAX_PLAN_CHARS),
        }.get(path.rpartition(".")[2], (0, _MAX_PLAN_CHARS))
        if not isinstance(value, list) or not minimum <= len(value) <= maximum:
            return [f"{path} must be an array of {minimum} to {maximum} items"]
        return [error for index, item in enumerate(value)
                for error in _shape_errors(item, schema["items"], f"{path}[{index}]")]
    limit = {"core_source": _MAX_CORE_CHARS, "body": _MAX_BODY_CHARS}.get(path.rpartition(".")[2], _MAX_PLAN_CHARS)
    if not _text(value, limit):
        return [f"{path} must be nonempty text of at most {limit} characters"]
    if "enum" in schema and value not in schema["enum"]:
        return [f"{path} must be one of {', '.join(schema['enum'])}"]
    return []


_SWIFT_NONCODE = re.compile(r'//[^\n]*|/\*|(?P<hashes>\#*)(?P<quote>"""|")')
_SWIFT_COMMENT = re.compile(r"/\*|\*/")
_SKIPPED_TEST = re.compile(r"\b(?:XCTSkip(?:If|Unless)?|XCTExpectFailure)\s*\(")
_ASSERTION = re.compile(r"\bXCTAssert[A-Za-z]*\s*\(")
_LITERAL = r"(?:true|false|nil|\$literal|[+-]?[0-9]+(?:\.[0-9]+)?)"
_CONSTANT_ASSERTION = re.compile(
    rf"\bXCTAssert(?:(?:True|False|Nil|NotNil)?\s*\(\s*{_LITERAL}|"
    rf"(?:Equal|NotEqual|GreaterThan(?:OrEqual)?|LessThan(?:OrEqual)?)\s*\(\s*{_LITERAL}\s*,\s*{_LITERAL})\s*[,)]"
)
_GENERIC_CHECK = re.compile(r"\bsatisfies\s*\(\s*(?:requirementID\b|\$literal\b)")


def _swift_code(source):
    """Mask Swift comments and ordinary/raw strings for structural checks."""
    parts = []
    cursor = 0
    while match := _SWIFT_NONCODE.search(source, cursor):
        parts.append(source[cursor:match.start()])
        cursor = match.end()
        if match[0].startswith("//"):
            continue
        if match[0] == "/*":
            depth = 1
            for marker in _SWIFT_COMMENT.finditer(source, cursor):
                cursor = marker.end()
                depth += 1 if marker[0] == "/*" else -1
                if depth == 0:
                    break
            if depth:
                return None
            parts.append(" " + "\n" * source.count("\n", match.start(), cursor))
            continue

        hashes = match["hashes"]
        closer = match["quote"] + hashes
        escaped = "\\" + hashes
        marker = re.compile(f"{re.escape(escaped)}.|{re.escape(closer)}", re.DOTALL)
        interpolated = False
        for token in marker.finditer(source, cursor):
            if token[0] == closer:
                cursor = token.end()
                break
            interpolated |= token[0] == escaped + "("
        else:
            return None
        parts.append("$interpolation" if interpolated else "$literal")
    parts.append(source[cursor:])
    return "".join(parts)


def _balanced_braces(code):
    depth = 0
    for brace in re.findall(r"[{}]", code):
        depth += 1 if brace == "{" else -1
        if depth < 0:
            return False
    return depth == 0


def _body_errors(body, name):
    code = _swift_code(body)
    if code is None or not _balanced_braces(code):
        return [f"{name} must contain a complete Swift method body"]
    if re.search(r"\bawait\b", code):
        return [f"{name} must use a synchronous XCTest body without await"]
    if _SKIPPED_TEST.search(code):
        return [f"{name} must not skip or expect a test failure"]
    if _GENERIC_CHECK.search(code) or _CONSTANT_ASSERTION.search(code) or not _ASSERTION.search(code):
        return [f"{name} requires an XCTest assertion on behavior"]
    depth = 0
    for token in re.findall(r"[{}]|\bXCTFail\s*\(", code):
        if token == "{":
            depth += 1
        elif token == "}":
            depth -= 1
        elif depth == 0:
            return [f"{name} contains an unconditional test failure"]
    return []


def validate_product_plan(plan, task_id=None, evidence_ids=None):
    """Check output shape, bounded Swift text, evidence and complete test mappings."""
    errors = _shape_errors(plan, PRODUCT_PLAN_SCHEMA, "plan")
    if errors:
        return errors
    if len(canonical_json(plan)) > _MAX_PLAN_CHARS:
        return [f"plan must serialize to at most {_MAX_PLAN_CHARS} characters"]
    if task_id is not None and plan["task_id"] != task_id:
        errors.append("plan.task_id must match the assigned task ID")
    if plan["status"] != "reported_complete":
        errors.append("plan.status must be reported_complete")
    citations = set(plan["evidence_ids"])
    if len(citations) != len(plan["evidence_ids"]):
        errors.append("plan.evidence_ids must be unique")
    if evidence_ids is not None and not citations.issubset(evidence_ids):
        errors.append("plan.evidence_ids contains IDs outside the selected source")

    core = _swift_code(plan["core_source"])
    if (core is None or not re.search(r"(?m)^[ \t]*import[ \t]+Foundation\b", core)
            or not re.search(r"\b(?:struct|enum|class|actor)\s+AppCore\b[^{]*\{", core)
            or not _balanced_braces(core)):
        errors.append("plan.core_source must import Foundation and define AppCore")

    tests = set()
    for test in plan["acceptance_tests"]:
        name = test["name"]
        if not _matches(name, _TEST_NAME):
            errors.append("Each acceptance test name must start with test and use ASCII identifier characters")
        if name in tests:
            errors.append(f"Duplicate acceptance test: {name}")
        tests.add(name)
        errors.extend(_body_errors(test["body"], name))

    requirements = set()
    mapped_tests = set()
    for requirement in plan["requirements"]:
        identifier, names = requirement["id"], requirement["test_names"]
        if identifier in requirements:
            errors.append(f"Duplicate requirement: {identifier}")
        requirements.add(identifier)
        if len(set(names)) != len(names) or not set(names) <= tests:
            errors.append(f"Requirement {identifier} must reference unique declared tests")
        mapped_tests.update(names)
    if tests - mapped_tests:
        errors.append("Every declared acceptance test must map to a requirement")
    return errors


def _unit_test_id(name):
    return f"ProductAcceptanceTests/{name}()"


def unit_test_ids(plan):
    return [_unit_test_id(test["name"]) for test in plan["acceptance_tests"]]


_RULES = {
    "CLAUDE-001": ("claude_sync", "Require CLAUDE.md to match the canonical contract projection."),
    "SPEC-001": ("spec_sync", "Require spec.json to match the canonical contract projection."),
    "TESTS-001": ("required_tests", "Run every required product test by its exact XCTest identity."),
    "IOS-MATRIX-001": ("ios_matrix", "Use the explicit iPhone simulator names and iOS versions in the contract."),
    "LAYOUT-001": ("layout_tests", "Run the main-content layout smoke tests at standard and accessibility text sizes."),
    "XCODE-001": ("xcode_structure", "Preserve the app and test targets and their shared Acceptance test plan."),
}
_PROTECTED_PATHS = (
    "Tests", "UITests", "Acceptance.xctestplan", "CLAUDE.md", "Pusula.json", "spec.json", "verification.json",
)
_BINDING_FIELDS = {
    "research_workflow_id", "dataset_hash", "batch_index", "opportunity_index",
    "opportunity_hash", "coverage_hash", "analysis", "review",
}
_ORIGIN_FIELDS = _BINDING_FIELDS | {"plan_id", "opportunity_id", "synthetic"}
_RECEIPT_HASHES = {"input_hash", "policy_hash", "output_hash", "gates_hash"}
_MAX_FILE_BYTES = 1_000_000


def _mandatory_rules():
    return [{"id": identifier, "check": check} for identifier, (check, _) in _RULES.items()]


def make_contract(bundle):
    """Snapshot a loaded, accepted product bundle for independent project use."""
    try:
        source = bundle["source"]
        binding = source["binding"]
        if not isinstance(binding, dict) or binding.keys() != _BINDING_FIELDS:
            raise ValueError("Invalid opportunity source binding")
        contract = deepcopy({
            "version": 1,
            "app_config": bundle["app_config"],
            "origin": {
                **binding, "plan_id": bundle["id"], "opportunity_id": source["id"], "synthetic": source["synthetic"],
            },
            "plan": bundle["plan"],
            "review": bundle["review"],
            "rules": _mandatory_rules(),
        })
    except (KeyError, TypeError) as exc:
        raise ValueError("Malformed accepted product bundle") from exc
    errors = validate_contract(contract)
    if errors:
        raise ValueError("; ".join(errors))
    return contract


def _origin_errors(origin):
    if not isinstance(origin, dict) or origin.keys() != _ORIGIN_FIELDS:
        return ["origin must contain the plan ID and complete opportunity source binding"]
    errors = []
    for key in ("plan_id", "opportunity_id", "research_workflow_id"):
        if not _matches(origin[key], r"[0-9a-f]{24}"):
            errors.append(f"origin.{key} must be a 24-character hexadecimal ID")
    for key in ("dataset_hash", "opportunity_hash", "coverage_hash"):
        if not _matches(origin[key], r"[0-9a-f]{64}"):
            errors.append(f"origin.{key} must be a SHA-256 hash")
    for key in ("batch_index", "opportunity_index"):
        if type(origin[key]) is not int or origin[key] < 0:
            errors.append(f"origin.{key} must be a nonnegative index")
    if type(origin["synthetic"]) is not bool:
        errors.append("origin.synthetic must be a boolean")
    for key in ("analysis", "review"):
        receipt = origin[key]
        if (not isinstance(receipt, dict) or receipt.keys() != _RECEIPT_HASHES | {"task_id"}
                or not _matches(receipt["task_id"], r"[0-9a-f]{32}")
                or any(not _matches(receipt[field], r"[0-9a-f]{64}") for field in _RECEIPT_HASHES)):
            errors.append(f"origin.{key} must contain a task ID and the four source receipt hashes")
    if errors:
        return errors
    if origin["analysis"]["task_id"] == origin["review"]["task_id"]:
        errors.append("origin needs distinct research analysis and review tasks")
    if digest({key: origin[key] for key in _BINDING_FIELDS})[:24] != origin["opportunity_id"]:
        errors.append("origin.opportunity_id differs from its source binding")
    return errors


def validate_contract(contract, *, require_destinations=False):
    required_fields = {"version", "app_config", "origin", "plan", "review", "rules"}
    if not isinstance(contract, dict) or contract.keys() != required_fields:
        return ["Pusula.json must contain version, app_config, origin, plan, review and rules"]
    errors = []
    if type(contract["version"]) is not int or contract["version"] != 1:
        errors.append("Unsupported Pusula contract version")
    errors.extend(validate_app_config(contract["app_config"], require_destinations=require_destinations))
    errors.extend(_origin_errors(contract["origin"]))
    plan_errors = validate_product_plan(contract["plan"])
    errors.extend(plan_errors)
    if not plan_errors:
        from .product import validate_product_review

        review = contract["review"]
        review_errors = validate_product_review(review, contract["plan"])
        errors.extend(review_errors)
        if not review_errors and review["verdict"] != "supported":
            errors.append("The product critique must support the plan")
    rules = contract["rules"]
    if (not isinstance(rules, list) or len(rules) != len(_RULES)
            or any(rules.count(rule) != 1 for rule in _mandatory_rules())):
        errors.append("rules must contain every mandatory ID and check exactly once")
    return errors


def spec_from_contract(contract):
    plan = contract["plan"]
    return {
        "title": plan["title"],
        "goal": plan["goal"],
        "constraints": list(plan["constraints"]),
        "manual_checks": list(plan["manual_checks"]),
        "requirements": [
            {"id": item["id"], "description": item["description"],
             "test_ids": [_unit_test_id(name) for name in item["test_names"]]}
            for item in plan["requirements"]
        ],
    }


def verification_from_contract(contract):
    config = contract["app_config"]
    return {
        "kind": "xcode",
        "project": config["name"] + ".xcodeproj",
        "scheme": config["name"],
        "test_plan": "Acceptance",
        "destinations": list(config["destinations"]),
        "expected_test_ids": unit_test_ids(contract["plan"]) + list(LAYOUT_TEST_IDS),
        "protected_paths": [*_PROTECTED_PATHS, f"Sources/{config['name']}App.swift"],
        "timeout_seconds": 300,
    }


def render_claude(contract):
    config, origin = contract["app_config"], contract["origin"]
    plan = contract["plan"]
    verification = verification_from_contract(contract)
    names = ", ".join(f"`{path}`" for path in verification["protected_paths"])
    source = "synthetic research fixture" if origin["synthetic"] else "reviewed research opportunity"
    lines = [
        f"# {config['name']} development contract",
        "",
        f"Keep the {config['name']} iPhone app compatible with iOS {config['minimum_ios']} and later.",
        f"The product plan {origin['plan_id']} comes from a {source}.",
        f"Preserve the protected acceptance inputs at {names}.",
        "Use the shared Acceptance test plan and the exact test IDs listed in verification.json.",
        "",
        "## Mandatory checks",
        "",
    ]
    lines.extend(f"- **{identifier}** (`{check}`). {description}"
                 for identifier, (check, description) in _RULES.items())
    lines.extend(["", "## Simulator destinations", ""])
    if verification["destinations"]:
        lines.extend(f"- `{destination}`" for destination in verification["destinations"])
    else:
        lines.append("Configure explicit iPhone simulator destinations before registration.")
    lines.extend([
        "", "## Product context", "",
        "Use the following accepted requirements and explanatory constraints to guide the implementation.",
        "The manual checks are reserved for human review.",
        "", "```json",
        json.dumps({
            **spec_from_contract(contract), "target_user": plan["target_user"], "rationale": plan["rationale"],
        }, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True),
        "```", "",
    ])
    return "\n".join(lines)


def contract_files(contract):
    def formatted(value):
        return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True) + "\n"

    return {
        "Pusula.json": formatted(contract),
        "CLAUDE.md": render_claude(contract),
        "spec.json": formatted(spec_from_contract(contract)),
        "verification.json": formatted(verification_from_contract(contract)),
    }


def check_contract_files(project, *, require_destinations=False):
    """Compare the canonical contract and three generated projections on disk."""
    root = Path(project)
    try:
        if root.is_symlink():
            return ["Project root must be a directory without symlinks"]
        root = root.resolve(strict=True)
        if not root.is_dir():
            return ["Project root must be a directory"]
    except (OSError, RuntimeError, ValueError) as exc:
        return [f"Invalid project root: {exc}"]

    def read_project_file(name):
        path = root / name
        if path.is_symlink() or not path.is_file() or path.resolve(strict=True) != path:
            raise ValueError("missing, linked, or not a regular file")
        return read_bounded(path, _MAX_FILE_BYTES)

    try:
        contents = read_project_file("Pusula.json")
        contract = parse_json(contents)
        errors = validate_contract(contract, require_destinations=require_destinations)
        if errors:
            return errors
        files = contract_files(contract)
    except (OSError, RuntimeError, ValueError) as exc:
        return [f"Pusula.json: {exc}"]

    errors = []
    for name, expected in files.items():
        try:
            actual = contents if name == "Pusula.json" else read_project_file(name)
            if actual != expected.encode("utf-8"):
                errors.append(f"{name} differs from the canonical contract projection")
        except (OSError, RuntimeError, ValueError) as exc:
            errors.append(f"{name}: {exc}")
    return errors
