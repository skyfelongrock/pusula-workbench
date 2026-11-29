"""External verifier and content-bound receipts for trusted local projects."""

import hashlib
import os
from pathlib import Path, PureWindowsPath
import stat
import subprocess
import sys
import tempfile

from .io import digest, file_digest, parse_json, read_bounded, read_json, within, write_json
from .runtime import ProcessCallbackError, run_local_command


def _strings(value):
    return (isinstance(value, list) and bool(value)
            and all(isinstance(s, str) and s.strip() and "\x00" not in s for s in value)
            and len(set(value)) == len(value))


def _relative(value):
    return (isinstance(value, str) and bool(value.strip()) and "\x00" not in value
            and not Path(value).is_absolute() and not PureWindowsPath(value).drive
            and "\\" not in value and ".." not in Path(value).parts and ".git" not in Path(value).parts)


def validate_config(config):
    if not isinstance(config, dict):
        return ["Verification config must be an object"]
    common = {"kind", "timeout_seconds"}
    errors = []
    timeout = config.get("timeout_seconds", 60)
    if type(timeout) is not int or timeout < 1:
        errors.append("timeout_seconds must be a positive integer")
    if config.get("kind") == "unittest":
        allowed = common | {"expected_tests", "pattern", "start_dir"}
        if not _strings(config.get("expected_tests")):
            errors.append("expected_tests requires unique, nonempty exact IDs")
        if not _relative(config.get("start_dir", "tests")):
            errors.append("start_dir must be relative and contained")
        pattern = config.get("pattern", "test*.py")
        if not _relative(pattern) or "/" in pattern:
            errors.append("pattern must be a local discovery filename pattern")
    elif config.get("kind") == "xcode":
        allowed = common | {"project", "workspace", "scheme", "test_plan", "destinations", "expected_test_ids", "protected_paths"}
        targets = set(config) & {"project", "workspace"}
        if len(targets) != 1 or not _relative(config[next(iter(targets))]):
            errors.append("Specify one relative project or workspace")
        for key in ("scheme", "test_plan"):
            value = config.get(key)
            if not isinstance(value, str) or not value.strip() or "\x00" in value or value.startswith("-"):
                errors.append(f"Invalid {key}")
        if not _strings(config.get("protected_paths")) or not all(_relative(p) for p in config["protected_paths"]):
            errors.append("protected_paths must list relative acceptance test sources/directories and the test plan")
        if not _strings(config.get("expected_test_ids")):
            errors.append("expected_test_ids requires unique, nonempty exact IDs")
        if not _strings(config.get("destinations")):
            errors.append("Specify unique simulator destinations")
        else:
            for destination in config["destinations"]:
                pairs = [part.strip().partition("=") for part in destination.split(",")]
                fields = {key: value for key, _, value in pairs}
                if (any(not key or not eq or not value for key, eq, value in pairs)
                        or len(fields) != len(pairs) or set(fields) - {"platform", "id", "name", "OS"}
                        or fields.get("platform") != "iOS Simulator"
                        or not (fields.get("id") or fields.get("name"))):
                    errors.append(f"Invalid explicit iOS Simulator destination: {destination}")
    else:
        return ["Unsupported verification kind"]
    if set(config) - allowed:
        errors.append("Unknown verification keys")
    return errors


def git(project, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        proc = subprocess.run(["git", "-C", str(project), *args], env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"Git unavailable: {exc}") from exc
    if proc.returncode:
        raise ValueError(proc.stderr.decode(errors="replace").strip() or "Git validation failed")
    return os.fsdecode(proc.stdout).rstrip("\n")


def candidate_fingerprint(project):
    project = Path(project).resolve(strict=True)
    if Path(git(project, "rev-parse", "--show-toplevel")).resolve() != project:
        raise ValueError("Candidate must be a Git root")
    head = git(project, "rev-parse", "--verify", "HEAD^{commit}")
    hasher = hashlib.sha256()
    def fail_walk(error):
        raise error
    for folder, directories, files in os.walk(project, onerror=fail_walk):
        base = Path(folder)
        if base == project:
            directories[:] = [d for d in directories if d != ".git"]
            files = [f for f in files if f != ".git"]
        if ".git" in directories or ".git" in files:
            raise ValueError("Nested Git worktrees are unsupported")
        directories.sort()
        for name in sorted(directories + files):
            path = base / name
            info = path.lstat()
            relative = path.relative_to(project)
            ignored = "__pycache__" in relative.parts or name == ".DS_Store"
            if stat.S_ISLNK(info.st_mode):
                resolved = within(project, path)
                if ".git" in resolved.relative_to(project).parts or not resolved.exists():
                    raise ValueError("Unsupported symlink target")
                value = os.readlink(path)
            elif ignored:
                continue
            elif stat.S_ISREG(info.st_mode):
                value = file_digest(path)
            elif stat.S_ISDIR(info.st_mode):
                value = ""
            else:
                raise ValueError(f"Unsupported candidate file type: {path}")
            if ignored:
                continue
            hasher.update(os.fsencode(str(relative)) + b"\x00")
            hasher.update(str(info.st_mode).encode() + b"\x00" + os.fsencode(value) + b"\x00")
    return {"head": head, "sha256": hasher.hexdigest()}


def _run(args, project, folder, label, timeout, *, on_start=None, heartbeat=None):
    stdout, stderr = folder / (label + ".stdout"), folder / (label + ".stderr")
    with stdout.open("xb") as out, stderr.open("xb") as err:
        code = run_local_command(args, cwd=project, stdout=out, stderr=err, timeout=timeout,
                                 on_start=on_start, heartbeat=heartbeat)
    return {"label": label, "argv": list(map(str, args)), "exit_code": code}, stdout, stderr


def _unit_evidence(data, expected):
    cases = data.get("cases")
    count = data.get("tests_run")
    if not isinstance(cases, list) or type(count) is not int or count < 0:
        raise ValueError("Malformed unittest evidence")
    failed, skipped, passed, issues = [], [], [], []
    for case in cases:
        if not isinstance(case, dict) or not isinstance(case.get("id"), str) or not case["id"]:
            raise ValueError("Malformed unittest case")
        status, name = case["status"], case["id"]
        if status == "passed":
            passed.append(name)
        elif status == "skipped":
            skipped.append(name)
        elif status in ("failed", "error", "expected_failure", "unexpected_success"):
            failed.append(name)
        else:
            raise ValueError("Unknown unittest status")
        if status != "passed" and len(issues) < 4:
            issues.append(f"{name} ({status}): {str(case.get('detail', ''))[-1200:]}")
    if len(set(passed)) != len(passed):
        issues.append("Duplicate passing unittest IDs")
    if not count or count != len(passed) or failed or skipped:
        issues.append("Every discovered test must pass, with at least one test")
    missing = sorted(set(expected) - set(passed))
    if missing:
        issues.append("Missing required passing IDs: " + ", ".join(missing))
    return passed, count, failed, skipped, issues


def _check_xcode_destination(summary, details, destination):
    fields = dict(part.strip().split("=", 1) for part in destination.split(","))
    requested = {"platform": "platform", "id": "deviceId", "name": "deviceName", "OS": "osVersion"}
    groups, devices = summary.get("devicesAndConfigurations"), details.get("devices")
    if not isinstance(groups, list) or not groups or not isinstance(devices, list) or len(devices) != 1:
        raise ValueError("Missing or ambiguous xcresult simulator evidence")
    for device in [*(group["device"] for group in groups), devices[0]]:
        if not isinstance(device, dict) or not device.get("deviceId") or not device.get("osVersion"):
            raise ValueError("Missing xcresult simulator identity or OS version")
        if device["deviceId"] != devices[0]["deviceId"] or any(
                fields[k] != device.get(requested[k]) for k in fields):
            raise ValueError(f"xcresult simulator differs from requested destination {destination}")


def parse_xcode_results(summary, details, expected, destination=None):
    """Experimental strict Xcode 16 JSON adapter; unknown layouts require Mac fixtures."""
    if not isinstance(summary, dict) or not isinstance(details, dict):
        raise ValueError("Malformed xcresult evidence")
    keys = ("passedTests", "failedTests", "skippedTests", "expectedFailures", "totalTestCount")
    if any(type(summary.get(k)) is not int or summary[k] < 0 for k in keys):
        raise ValueError("Missing or unsupported xcresult counts")
    if (summary.get("result") != "Passed" or summary["totalTestCount"] <= 0
            or summary["passedTests"] != summary["totalTestCount"] or any(summary[k] for k in keys[1:4])):
        raise ValueError("Xcode summary did not show all tests passing")
    if destination is not None:
        _check_xcode_destination(summary, details, destination)
    nodes = details.get("testNodes")
    if not isinstance(nodes, list) or not nodes:
        raise ValueError("Missing xcresult test tree")
    identifiers, matched = [], set()
    stack = list(reversed(nodes))
    while stack:
        node = stack.pop()
        if not isinstance(node, dict):
            raise ValueError("Malformed xcresult test node")
        children = node.get("children", [])
        if not isinstance(children, list):
            raise ValueError("Malformed xcresult children")
        kind = node.get("nodeType")
        if kind == "Test Case":
            aliases = [node[k] for k in ("testIdentifierURL", "nodeIdentifierURL", "nodeIdentifier") if k in node]
            if node.get("result") != "Passed" or children or not aliases or not all(isinstance(s, str) and s for s in aliases):
                raise ValueError("Unsupported xcresult case identity or status")
            case_matches = set(expected).intersection(aliases)
            if case_matches & matched or len(case_matches) > 1:
                raise ValueError("Ambiguous required xcresult identity")
            identifiers.append(next(iter(case_matches), aliases[0]))
            matched.update(case_matches)
        elif kind in ("Test Plan", "Unit test bundle", "UI test bundle", "Test Suite"):
            if not children or node.get("result") != "Passed":
                raise ValueError("Unsupported or empty xcresult suite")
            stack.extend(reversed(children))
        else:
            raise ValueError(f"Unknown xcresult node type: {kind}")
    if (len(set(identifiers)) != len(identifiers) or len(identifiers) != summary["passedTests"]
            or set(expected) != matched):
        raise ValueError("xcresult test identities do not match counts or required IDs")
    return identifiers


def _bundle_files(bundle):
    if bundle.is_symlink() or not bundle.is_dir():
        raise ValueError("Missing or invalid xcresult bundle")
    files = []
    for entry in bundle.rglob("*"):
        if entry.is_symlink() or not (entry.is_dir() or entry.is_file()):
            raise ValueError("Unsupported xcresult bundle entry")
        if entry.is_file():
            files.append(entry)
    if not files:
        raise ValueError("Empty xcresult bundle")
    return sorted(files)


def _verify_xcode(project, config, folder, receipt, command):
    key = "project" if "project" in config else "workspace"
    target = within(project, project / config[key])
    if not target.exists():
        raise ValueError(f"Missing Xcode {key}")
    for label, args in (("xcode-version", ["xcodebuild", "-version"]),
            ("xcresult-version", ["xcrun", "xcresulttool", "version"]),
            ("summary-help", ["xcrun", "xcresulttool", "get", "test-results", "summary", "--help"]),
            ("tests-help", ["xcrun", "xcresulttool", "get", "test-results", "tests", "--help"])):
        command(label, args)
    for index, destination in enumerate(config["destinations"]):
        stem = f"target-{index}"
        bundle = folder / (stem + ".xcresult")
        command(stem, ["xcodebuild", "test", "-" + key, str(target), "-scheme", config["scheme"],
                       "-testPlan", config["test_plan"], "-destination", destination,
                       "-derivedDataPath", str(folder / (stem + "-build")), "-resultBundlePath", str(bundle)])
        for path in _bundle_files(bundle):
            receipt["artifacts"].append({"path": str(path), "sha256": file_digest(path)})
        outputs = {}
        for kind in ("summary", "tests"):
            _, output = command(stem + "-" + kind, ["xcrun", "xcresulttool", "get", "test-results",
                                                     kind, "--path", str(bundle)])
            outputs[kind] = read_json(output)
        ids = parse_xcode_results(outputs["summary"], outputs["tests"], config["expected_test_ids"], destination)
        receipt["tests_run"] += len(ids)
        receipt["test_ids"] = sorted(set(receipt["test_ids"]) | set(ids))
        receipt["verified_destinations"].append(destination)


def verify_candidate(project, config, output_dir, *, bindings=None, on_start=None, heartbeat=None):
    project, output_dir = Path(project).resolve(), Path(output_dir).resolve()
    if output_dir.is_relative_to(project):
        raise ValueError("Evidence directory must be outside the candidate")
    output_dir.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="verify-", dir=output_dir))
    receipt = {"version": 1, "status": "blocked", "runner": config.get("kind") if isinstance(config, dict) else None,
               "config": config, "bindings": {} if bindings is None else bindings, "test_ids": [], "tests_run": 0,
               "failed": [], "skipped": [], "destinations": [], "verified_destinations": [],
               "fingerprint_before": None, "fingerprint_after": None, "diagnostics": [], "artifacts": [],
               "commands": [], "evidence_dir": str(folder)}
    timeout = config.get("timeout_seconds", 60) if isinstance(config, dict) else 60
    def command(label, argv, *, allow_failure=False):
        record, stdout, _ = _run(argv, project, folder, label, timeout, on_start=on_start, heartbeat=heartbeat)
        receipt["commands"].append(record)
        if not allow_failure and record["exit_code"] != 0:
            raise ValueError(f"{label} exited {record['exit_code']}")
        return record["exit_code"], stdout
    try:
        errors = validate_config(config)
        if errors:
            raise ValueError(", ".join(errors))
        if bindings and "verification_hash" in bindings and bindings["verification_hash"] != digest(config):
            raise ValueError("Pinned verification hash differs from supplied config")
        receipt["destinations"] = config.get("destinations", [])
        receipt["fingerprint_before"] = candidate_fingerprint(project)
        if config["kind"] == "unittest":
            start = within(project, project / config.get("start_dir", "tests"))
            evidence = folder / "unit.json"
            code, _ = command("unittest", [sys.executable, "-I", "-B", "-X", "pycache_prefix=" + str(folder / "cache"),
                    str(Path(__file__).with_name("unit_worker.py").resolve()), str(start),
                    config.get("pattern", "test*.py"), str(evidence)], allow_failure=True)
            ids, count, failures, skips, issues = _unit_evidence(read_json(evidence), config["expected_tests"])
            receipt.update(test_ids=ids, tests_run=count, failed=failures, skipped=skips)
            if code != 0:
                issues.append(f"unittest exited {code}")
            receipt["diagnostics"].extend(issues)
            receipt["status"] = "failed" if issues else "passed"
        else:
            receipt["adapter_status"] = "experimental"
            _verify_xcode(project, config, folder, receipt, command)
            receipt["status"] = "passed"
    except ProcessCallbackError:
        raise
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError, subprocess.TimeoutExpired) as exc:
        receipt["diagnostics"].append(str(exc))
    if receipt["fingerprint_before"] is not None:
        try:
            receipt["fingerprint_after"] = candidate_fingerprint(project)
            if receipt["fingerprint_before"] != receipt["fingerprint_after"]:
                receipt["diagnostics"].append("Candidate changed during verification")
                receipt["status"] = "failed"
        except (ValueError, OSError, RuntimeError) as exc:
            receipt["status"] = "blocked"
            receipt["diagnostics"].append(str(exc))
    for path in sorted(folder.iterdir()):
        if path.is_file() and not path.is_symlink():
            receipt["artifacts"].append({"path": str(path), "sha256": file_digest(path)})
    write_json(output_dir / "receipt.json", receipt)
    return receipt


def receipt_is_current(receipt, project, bindings=None):
    try:
        if (receipt["status"] != "passed" or type(receipt["version"]) is not int
                or receipt["version"] != 1 or receipt["diagnostics"] != []):
            return False
        config = receipt["config"]
        if validate_config(config) or receipt["runner"] != config["kind"]:
            return False
        pinned = receipt["bindings"]
        if not isinstance(pinned, dict) or (bindings is not None and bindings != pinned):
            return False
        if "verification_hash" in pinned and pinned["verification_hash"] != digest(config):
            return False
        if receipt["fingerprint_before"] != receipt["fingerprint_after"] or receipt["fingerprint_after"] != candidate_fingerprint(project):
            return False
        folder = Path(receipt["evidence_dir"])
        if not folder.is_absolute() or folder.resolve() != folder or folder.is_relative_to(Path(project).resolve()):
            return False
        labels = ["unittest"] if config["kind"] == "unittest" else ["xcode-version", "xcresult-version", "summary-help", "tests-help"]
        destinations = config.get("destinations", [])
        for index in range(len(destinations)):
            labels.extend(f"target-{index}{suffix}" for suffix in ("", "-summary", "-tests"))
        commands = receipt["commands"]
        if ([item["label"] for item in commands] != labels
                or any(type(item["exit_code"]) is not int or item["exit_code"] != 0 for item in commands)):
            return False
        required = {label + suffix for label in labels for suffix in (".stdout", ".stderr")}
        if config["kind"] == "unittest":
            required.add("unit.json")
        else:
            for index in range(len(destinations)):
                required.update(str(path.relative_to(folder)) for path in _bundle_files(folder / f"target-{index}.xcresult"))
        artifacts = receipt["artifacts"]
        if len(artifacts) != len(required):
            return False
        parsed = {}
        for item in artifacts:
            path = Path(item["path"])
            relative = str(path.relative_to(folder))
            if path.resolve() != path or relative not in required or not path.is_file():
                return False
            required.remove(relative)
            if path.parent == folder and (path.name == "unit.json" or path.name.endswith(("-summary.stdout", "-tests.stdout"))):
                raw = read_bounded(path)
                if hashlib.sha256(raw).hexdigest() != item["sha256"]:
                    return False
                parsed[path.name] = parse_json(raw)
            elif file_digest(path) != item["sha256"]:
                return False
        if (receipt["failed"] != [] or receipt["skipped"] != [] or receipt["destinations"] != destinations
                or receipt["verified_destinations"] != destinations):
            return False
        if config["kind"] == "unittest":
            ids, count, failures, skips, issues = _unit_evidence(parsed["unit.json"], config["expected_tests"])
            if failures or skips or issues:
                return False
        else:
            all_ids = []
            for index in range(len(destinations)):
                all_ids.extend(parse_xcode_results(parsed[f"target-{index}-summary.stdout"],
                          parsed[f"target-{index}-tests.stdout"], config["expected_test_ids"], destinations[index]))
            ids, count = sorted(set(all_ids)), len(all_ids)
        return not required and receipt["test_ids"] == ids and type(receipt["tests_run"]) is int and receipt["tests_run"] == count
    except (TypeError, ValueError, OSError, RuntimeError, KeyError, AttributeError):
        return False
