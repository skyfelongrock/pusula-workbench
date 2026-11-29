"""Durable accepted-plan export and explicit simulator configuration."""

from copy import deepcopy
import hashlib
import os
from pathlib import Path
import shlex
import sys
import tempfile

from .app_contract import (check_contract_files, contract_files, make_contract,
                           spec_from_contract, validate_contract, verification_from_contract)
from .development import register_project
from .io import atomic_write, digest, read_json, write_json
from .ios_project import render_ios_files, validate_ios_files
from .product import load_app_plan
from .verify import candidate_fingerprint, git


def _require(errors):
    if errors:
        raise ValueError("; ".join(errors))


def _source_path(store, project):
    requested = Path(project).expanduser().absolute()
    if requested.is_symlink():
        raise ValueError("Project output must not be a symlink")
    root = requested.resolve()
    if root.is_relative_to(store.workspace) or store.workspace.is_relative_to(root):
        raise ValueError("The app and Pusula workspace must be separate directories")
    return root


def _journal_path(store, category, project):
    directory = store.workspace / category
    if directory.is_symlink():
        raise ValueError("Invalid journal directory")
    path = directory / (digest(str(project))[:24] + ".json")
    if path.is_symlink():
        raise ValueError("Invalid journal file")
    return path


def _save_journal(path, payload):
    write_json(path, {"payload": payload, "sha256": digest(payload)})


def _load_journal(path):
    record = read_json(path)
    if (not isinstance(record, dict) or set(record) != {"payload", "sha256"}
            or digest(record["payload"]) != record["sha256"]):
        raise ValueError("Project operation journal changed")
    return record["payload"]


def _clean(project):
    if Path(git(project, "rev-parse", "--show-toplevel")).resolve() != project:
        raise ValueError("Expected the app's exact Git root")
    if git(project, "status", "--porcelain=v1", "--untracked-files=all", "--ignore-submodules=none"):
        raise ValueError("Project changed; a clean committed source checkout is required")
    candidate_fingerprint(project)


def _commit(project, names, message):
    git(project, "-c", "core.hooksPath=/dev/null", "add", "-f", "--", *sorted(names))
    git(project, "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgSign=false",
        "-c", "user.name=Pusula Scaffold", "-c", "user.email=scaffold@example.invalid",
        "commit", "-m", message)
    return git(project, "rev-parse", "HEAD")


def latest_research_id(store):
    from .pipeline import load_workflow

    for filename in ("latest-run.json", "latest-research.json"):
        path = store.workspace / filename
        if path.exists():
            pointer = read_json(path)
            if not isinstance(pointer, dict) or set(pointer) != {"workflow_id"}:
                raise ValueError("Invalid research workflow pointer")
            workflow = load_workflow(store, pointer["workflow_id"])
            if workflow["kind"] == "research":
                return workflow["id"]
    raise ValueError("No research workflow selected; use --research-run with a completed research workflow ID")


def check_app(project):
    root = Path(project).expanduser().absolute()
    errors = check_contract_files(root)
    configuration_errors = []
    synthetic = None
    if not errors:
        contract = read_json(root / "Pusula.json")
        synthetic = contract["origin"]["synthetic"]
        errors.extend(validate_ios_files(root, contract["app_config"], contract["plan"]))
        configuration_errors = validate_contract(contract, require_destinations=True)
    status = "blocked" if errors else "configuration_required" if configuration_errors else "structurally_valid"
    return {"status": status, "project": str(root.resolve()), "structure_valid": not errors,
            "execution_verified": False, "synthetic": synthetic, "errors": errors,
            "configuration_errors": configuration_errors,
            "note": "Structure and generated instructions were checked. Xcode tests have not been executed by this command."}


def _readme(contract):
    name = contract["app_config"]["name"]
    synthetic = "This project uses fictional research data.\n\n" if contract["origin"]["synthetic"] else ""
    return (f"# {name}\n\n{synthetic}"
            "Generated from an accepted Pusula product plan. This is a starter app, not a verified release.\n\n"
            "Pusula.json is the canonical product and rule contract. CLAUDE.md, spec.json and verification.json "
            "are generated projections. Do not edit these or the protected acceptance tests to bypass a failure.\n\n"
            "Inspect the product plan and tests, configure installed iPhone simulators with configure-app, "
            "then run Pusula build from the workbench. The worker receives these instructions explicitly. "
            "It edits a separate candidate checkout and the supervisor executes Xcode tests.\n\n"
            "The initial screen presents the product goal. Product-specific controls, persistence and visual "
            "polish remain development work. The two layout checks cover the main content at default and "
            "accessibility text sizes; manual product and design review is still required.\n\n"
            "See the workbench's docs/APP-WORKFLOW.md for the complete command sequence.\n")


def _export_result(store, project, contract, base_commit, *, files=None):
    errors = check_contract_files(project)
    errors.extend(validate_ios_files(project, contract["app_config"], contract["plan"]))
    _require(errors)
    command = [sys.executable, "-m", "pusula", "--workspace", str(store.workspace)]
    result = {"status": "configuration_required", "project": str(project), "base_commit": base_commit,
              "plan_id": contract["origin"]["plan_id"], "project_id": None,
              "structure_valid": True, "execution_verified": False,
              "synthetic": contract["origin"]["synthetic"],
              "note": "The native starter project exists. Configure your Mac's installed simulators before build; no Xcode tests have run."}
    if files is not None:
        result["files"] = sorted(files)
    if contract["app_config"]["destinations"]:
        manifest = register_project(store.workspace, project, spec_from_contract(contract),
                                    verification_from_contract(contract))
        result.update(status="registered", project_id=manifest["id"],
                      next=shlex.join([*command, "build", "--project-id", manifest["id"]]),
                      note="Project registered with its explicit simulator matrix. Build will run in a separate candidate; Xcode execution remains unverified.")
    else:
        result["next"] = (shlex.join([*command, "configure-app", "--project", str(project)])
                          + " --destination '<installed iPhone and iOS>' --destination '<second installed iPhone and iOS>'")
    return result


def create_app(store, plan_id, output, *, destinations=None):
    """Export only a current accepted plan; repeat an unchanged export without overwriting it."""
    contract = make_contract(load_app_plan(store, plan_id))
    if destinations is not None:
        contract["app_config"]["destinations"] = list(destinations)
    _require(validate_contract(contract))
    project = _source_path(store, output)
    journal_path = _journal_path(store, "app-exports", project)
    files = {**contract_files(contract), **render_ios_files(contract["app_config"], contract["plan"]),
             "README.md": _readme(contract),
             ".gitignore": ".DS_Store\nDerivedData/\n*.xcuserstate\nxcuserdata/\n"}
    identity = {"project": str(project), "plan_id": plan_id, "files_hash": digest(files)}
    if journal_path.exists():
        journal = _load_journal(journal_path)
        if journal.get("identity") != identity:
            raise ValueError("Output already belongs to a different plan or configuration; choose a new directory")
        if not project.exists():
            stage = Path(journal["stage"])
            if (stage.parent != project.parent or not stage.name.startswith(".pusula-")
                    or stage.is_symlink() or not stage.is_dir()
                    or candidate_fingerprint(stage) != journal["fingerprint"]):
                raise ValueError("Interrupted export staging directory is missing or changed")
            os.rename(stage, project)
        _clean(project)
        if candidate_fingerprint(project) != journal["fingerprint"]:
            raise ValueError("Exported project changed; refusing to overwrite user work")
    else:
        if project.exists():
            raise ValueError("Output already exists; choose a new directory")
        project.parent.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix=".pusula-", dir=project.parent))
        for name, contents in files.items():
            atomic_write(stage / name, contents)
        _require(check_contract_files(stage))
        _require(validate_ios_files(stage, contract["app_config"], contract["plan"]))
        git(stage, "-c", "core.hooksPath=/dev/null", "init", "-b", "main")
        _commit(stage, files, "Initialize accepted Pusula app plan")
        journal = {"identity": identity, "stage": str(stage), "fingerprint": candidate_fingerprint(stage)}
        _save_journal(journal_path, journal)
        if project.exists():
            raise ValueError("Output was created while preparing the project; nothing was overwritten")
        os.rename(stage, project)
    return _export_result(store, project, contract, journal["fingerprint"]["head"], files=files)


def _changed_paths(project):
    commands = [("diff", "--name-only", "-z"), ("diff", "--cached", "--name-only", "-z"),
                ("ls-files", "--others", "--exclude-standard", "-z")]
    return {name for command in commands for name in git(project, *command).split("\0") if name}


def _check_metadata_index(project, before, after):
    """A resumed git-add must not replace a user's draft retained only in the index."""
    algorithm = git(project, "rev-parse", "--show-object-format")
    if algorithm not in {"sha1", "sha256"}:
        raise ValueError("Unsupported Git index object format")

    def blob_id(text):
        data = text.encode("utf-8")
        return hashlib.new(algorithm, b"blob " + str(len(data)).encode("ascii") + b"\0" + data).hexdigest()

    for name in before:
        entry = git(project, "ls-files", "--stage", "--", name).split()
        if (len(entry) != 4 or entry[0] != "100644" or entry[2:] != ["0", name]
                or entry[1] not in {blob_id(before[name]), blob_id(after[name])}):
            raise ValueError(f"Staged metadata changed outside the recorded operation: {name}")


def configure_app(store, project, destinations):
    """Journal metadata replacements so an interruption cannot leave a permanently half-written contract."""
    root = _source_path(store, project)
    if not root.is_dir():
        raise ValueError("Generated app directory does not exist")
    journal_path = _journal_path(store, "app-configurations", root)
    journal = _load_journal(journal_path) if journal_path.exists() else None
    if journal is None or journal.get("complete"):
        _clean(root)
        _require(check_contract_files(root))
        contract = read_json(root / "Pusula.json")
        _require(validate_ios_files(root, contract["app_config"], contract["plan"]))
        updated = deepcopy(contract)
        updated["app_config"]["destinations"] = list(destinations)
        _require(validate_contract(updated, require_destinations=True))
        if updated == contract:
            return _export_result(store, root, updated, git(root, "rev-parse", "HEAD"))
        before, after = contract_files(contract), contract_files(updated)
        journal = {"project": str(root), "destinations": list(destinations), "old_head": git(root, "rev-parse", "HEAD"),
                   "before": before, "after": after, "complete": False}
        _save_journal(journal_path, journal)
    if journal["project"] != str(root) or journal["destinations"] != list(destinations):
        raise ValueError("Resume the interrupted configuration with the same project and destinations first")
    before, after = journal["before"], journal["after"]
    if set(before) != {"Pusula.json", "CLAUDE.md", "spec.json", "verification.json"} or before.keys() != after.keys():
        raise ValueError("Invalid configuration journal file list")
    for name in before:
        path = root / name
        if (path.resolve() != path or not path.is_file()
                or path.read_text(encoding="utf-8") not in (before[name], after[name])):
            raise ValueError(f"Configuration file changed outside the recorded operation: {name}")
    if not _changed_paths(root) <= before.keys():
        raise ValueError("Source changed during interrupted configuration; preserve and resolve those edits first")
    head = git(root, "rev-parse", "HEAD")
    if head == journal["old_head"]:
        _check_metadata_index(root, before, after)
        for name, contents in after.items():
            atomic_write(root / name, contents)
        _require(check_contract_files(root, require_destinations=True))
        updated = read_json(root / "Pusula.json")
        _require(validate_ios_files(root, updated["app_config"], updated["plan"]))
        head = _commit(root, after, "Configure Pusula iPhone simulator matrix")
    else:
        _clean(root)
        committed_changes = set(git(root, "diff", "--name-only", "-z", journal["old_head"], "HEAD").split("\0")) - {""}
        if (git(root, "rev-parse", "HEAD^") != journal["old_head"]
                or not committed_changes <= before.keys()
                or any((root / name).read_text(encoding="utf-8") != text for name, text in after.items())):
            raise ValueError("Project HEAD changed outside the interrupted configuration")
    _clean(root)
    _require(check_contract_files(root, require_destinations=True))
    result = _export_result(store, root, read_json(root / "Pusula.json"), head)
    _save_journal(journal_path, {**journal, "complete": True})
    return result
