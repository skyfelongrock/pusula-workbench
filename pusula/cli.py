"""Small local CLI. Demo has no network, model, or package-install prerequisite."""

import argparse
import json
import os
import platform
import shlex
import shutil
import signal
import subprocess
import sys
from pathlib import Path

from . import __version__
from .app_bootstrap import check_app, configure_app, create_app, latest_research_id
from .catalog import collect_catalog, save_dataset
from .development import load_project, register_project
from .diagnostics import diagnose
from .io import file_digest, read_json, within, write_json
from .pipeline import (DEFAULT_OPTIONS, ResearchPreflightError, owning_workflow, prepare_research,
                       resume_workflow, run_build, run_research, run_verification, task_summary)
from .product import list_opportunities, run_app_plan
from .research import DEFAULT_BATCH_BYTES, build_trends, demo_dataset, validate_dataset
from .research_log import research_log
from .runtime import supports_group_supervision
from .state import Store, WorkspaceBusy


def _parser():
    parser = argparse.ArgumentParser(prog="pusula", description="Yerel, kanıta bağlı Claude Code araştırma ve geliştirme aracı")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--workspace", default=".pusula", help="Yerel durum ve kanıt dizini (varsayılan .pusula)")
    parser.add_argument("--json", action="store_true", help="Makine tarafından okunabilir JSON çıktı")
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, help):
        child = commands.add_parser(name, help=help)
        child.add_argument("--workspace", default=argparse.SUPPRESS)
        child.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
        return child

    def runtime_options(child):
        child.add_argument("--claude-bin", default="claude")
        child.add_argument("--model", default="sonnet")
        child.add_argument("--timeout", type=int, default=300)
        child.add_argument("--max-turns", type=int, default=12)
        child.add_argument("--call-budget-usd", type=float)
        child.add_argument("--allow-api-key", action="store_true", help="API anahtarı ile ücretli kullanım için açık seçim")

    doctor = command("doctor", "Python, Git, Claude ve Xcode kullanılabilirliğini göster")
    doctor.add_argument("--claude-bin", default="claude")
    doctor.add_argument("--require-claude", action="store_true")
    doctor.add_argument("--require-xcode", action="store_true")
    command("init", "Boş yerel çalışma alanı oluştur")
    demo = command("demo", "Sentetik araştırma ve gerçek Python testleriyle çevrimdışı demo")
    demo.add_argument("--pause-after-analysis", action="store_true")
    demo_app = command("demo-app", "Sentetik araştırmadan gerçek iOS proje dosyalarına çevrimdışı demo")
    demo_app.add_argument("--output", type=Path, required=True, help="Henüz var olmayan uygulama dizini")
    collect = command("collect", "ABD Apple katalog verisini topla (ASO sırası değildir)")
    collect.add_argument("--term", action="append", required=True, dest="terms")
    collect.add_argument("--limit", type=int, default=20)
    collect.add_argument("--allow-ai", action="store_true", help="Toplanan verinin Claude'a aktarılmasına izin ver")
    imported = command("import-data", "Kaynak ve kullanım izinleri belirtilmiş JSON verisi ekle")
    imported.add_argument("file", type=Path)
    research = command("research", "Parçalanmış analiz ve bağımsız eleştiri üret")
    research.add_argument("--dataset", type=Path)
    research.add_argument("--engine", choices=["claude", "demo"], default="claude")
    research.add_argument("--allow-synthetic", action="store_true")
    research.add_argument("--max-batches", type=int, default=8)
    research.add_argument("--batch-bytes", type=int, default=DEFAULT_BATCH_BYTES,
                          help="Bir partideki kanıt JSON’u için UTF-8 bayt sınırı (4096–60000)")
    research.add_argument("--preflight", action="store_true", help="Model çağrısı yapmadan veri ve parti planını denetle")
    research.add_argument("--fresh", action="store_true", help="Yeni kayıtla çalış; önceki kabulü kullanma")
    runtime_options(research)
    ideas = command("ideas", "Güncel araştırmadan projeye aktarılabilir önerileri listele")
    ideas.add_argument("--research-run")
    ideas.add_argument("--allow-synthetic", action="store_true")
    plan = command("plan-app", "Seçilen öneriden ürün planı, Swift iş kodu ve kabul testleri tasarla")
    plan.add_argument("--research-run")
    plan.add_argument("--opportunity", required=True)
    plan.add_argument("--name", required=True)
    plan.add_argument("--bundle-id", required=True)
    plan.add_argument("--minimum-ios", default="17.0")
    plan.add_argument("--destination", action="append", default=[])
    plan.add_argument("--engine", choices=["claude", "demo"], default="claude")
    plan.add_argument("--allow-synthetic", action="store_true")
    plan.add_argument("--pause-after-plan", action="store_true")
    plan.add_argument("--fresh", action="store_true")
    runtime_options(plan)
    create = command("create-app", "Kabul edilen plandan Git, Xcode ve CLAUDE.md dosyalarını oluştur")
    create.add_argument("--plan-id", required=True)
    create.add_argument("--output", type=Path, required=True)
    create.add_argument("--destination", action="append")
    configure = command("configure-app", "Üretilmiş projeyi Mac'inizdeki simülatör hedefleriyle kaydet")
    configure.add_argument("--project", type=Path, required=True)
    configure.add_argument("--destination", action="append", required=True)
    check = command("check-app", "Üretilmiş kuralları ve Xcode yapısını denetle; testleri çalıştırmaz")
    check.add_argument("--project", type=Path, required=True)
    command("status", "Görevler, denemeler ve güncel kabul durumunu göster")
    diagnostics = command("diagnose", "Hata aşamasını, deneme dosyalarını ve toparlanma komutlarını göster")
    diagnostics.add_argument("--task", help="Belirli bir görev kimliğini incele")
    diagnostics.add_argument("--share", action="store_true", help="Paylaşılabilir araştırma günlüğünü JSON olarak yaz")
    diagnostics.add_argument("--workflow-id", help="Paylaşım günlüğü için bir araştırma akışı seç")
    diagnostics.add_argument("--include-notes", action="store_true", help="Paylaşım günlüğüne yerel hata ve model notlarını da ekle")
    resume = command("resume", "İş akışını kalıcı kontrol noktasından sürdür (varsayılan son akış)")
    resume.add_argument("--workflow-id", help="Sürdürülecek iş akışının kimliği")
    retry = command("retry", "Engelli görevi kalan deneme bütçesiyle yeniden kuyruğa al")
    retry.add_argument("task_id")
    events = command("events", "Olay günlüğünü göster")
    events.add_argument("--task")
    trends = command("trends", "7/30 günlük dönemleri yeterli veri varsa karşılaştır")
    trends.add_argument("--window", type=int, choices=[7, 30], default=7)
    trends.add_argument("--mode", choices=["live", "demo"], default="live", help="Gerçek ve sentetik geçmişi ayrı tut")
    report = command("report", "Üretilmiş rapor dosyalarını göster")
    report.add_argument("--open", action="store_true", help="HTML raporunu yerel tarayıcıda aç")
    project = command("project-init", "Git projesini şartname ve zorunlu testlerle kaydet")
    project.add_argument("--project", required=True, type=Path)
    project.add_argument("--spec", required=True, type=Path)
    project.add_argument("--verification", required=True, type=Path)
    verify = command("verify", "Kaydedilmiş projenin gerçek testlerini çalıştır")
    verify.add_argument("--project-id")
    build = command("build", "Ayrı aday çalışma alanında Claude ile geliştir ve doğrula")
    build.add_argument("--project-id")
    build.add_argument("--fresh", action="store_true")
    runtime_options(build)
    return parser


def _probe(command):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=10, check=False)
        return result.returncode, (result.stdout + result.stderr)[:20000]
    except (OSError, subprocess.TimeoutExpired) as exc:
        return -1, str(exc)


def doctor(executable):
    path = shutil.which(executable)
    required = ["--safe-mode", "--restricted", "--permission-prompts", "--json-schema", "--strict-mcp-config"]
    code, version = _probe([path, "--version"]) if path else (-1, "Claude Code bulunamadı")
    help_code, help_text = _probe([path, "--help"]) if path else (-1, "")
    missing = [flag for flag in required if flag not in help_text]
    xcode = shutil.which("xcodebuild")
    xcode_code, xcode_version = _probe([xcode, "-version"]) if xcode else (-1, "Xcode bulunamadı")
    return {"version": __version__, "python": platform.python_version(), "platform": platform.system(),
            "demo_ready": sys.version_info >= (3, 11) and bool(shutil.which("git")) and supports_group_supervision(),
            "git": shutil.which("git"),
            "claude": {"available": bool(path), "path": path, "version": version.strip(),
                       "required_flags_missing": missing, "ready": bool(path) and code == 0 and help_code == 0 and not missing and os.name == "posix",
                       "live_verified": False, "authentication": "Checked by official auth status before a model request; not tested by doctor"},
            "xcode": {"available": bool(xcode) and xcode_code == 0, "version": xcode_version.strip(),
                      "live_verified": False},
            "note": "Demo çevrimdışıdır. Live Claude ve gerçek iOS doğrulaması ayrı kontrollerdir."}


def _options(args):
    result = dict(DEFAULT_OPTIONS)
    result.update(executable=args.claude_bin, model=args.model, timeout_seconds=args.timeout,
                  max_turns=args.max_turns, max_budget_usd=args.call_budget_usd, allow_api_key=args.allow_api_key)
    if args.timeout < 1 or args.max_turns < 1:
        raise ValueError("Timeout and max-turns must be positive")
    return result


def _save_current(store, data):
    path = save_dataset(store.workspace, data)
    write_json(store.workspace / "current-dataset.json", {"path": str(path.relative_to(store.workspace)), "sha256": file_digest(path)})
    return path


def _load_current(workspace):
    pointer = read_json(workspace / "current-dataset.json")
    path = within(workspace, workspace / pointer["path"])
    if file_digest(path) != pointer["sha256"]:
        raise ValueError("Current dataset changed; import it explicitly again")
    return read_json(path)


def _research_data(args, workspace):
    try:
        return read_json(args.dataset) if args.dataset else _load_current(workspace)
    except FileNotFoundError as exc:
        raise ResearchPreflightError("Araştırma verisi bulunamadı. --dataset ile bir dosya verin "
                                     "veya önce collect/import-data çalıştırın.", code="dataset_missing") from exc
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ResearchPreflightError(f"Araştırma girdisi okunamadı: {exc}", code="dataset_unreadable") from exc


def _demo_project(store):
    root = Path(__file__).resolve().parents[1]
    locations = [root / "examples", root / "share" / "pusula" / "examples",
                 Path(sys.prefix) / "share" / "pusula" / "examples"]
    examples = next((path for path in locations if (path / "demo-project").is_dir()), None)
    if examples is None:
        raise ValueError("Demo fixtures missing; use the full source checkout for the demo")
    example = examples / "demo-project"
    source = store.workspace / "demo-source"
    if not source.exists():
        shutil.copytree(example, source, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git"))
        for argv in (["git", "init", "-b", "main"], ["git", "add", "."],
                     ["git", "-c", "user.name=Pusula Demo", "-c", "user.email=demo@example.invalid",
                      "commit", "-m", "Synthetic demo project baseline"]):
            result = subprocess.run(argv, cwd=source, capture_output=True, text=True, timeout=15)
            if result.returncode:
                raise ValueError(result.stderr.strip() or "Demo Git initialization failed")
    return register_project(store.workspace, source, read_json(examples / "demo-spec.json"),
                            read_json(examples / "unit-policy.json"))


def _dispatch(args, store):
    if args.command == "init":
        return {"status": "ready", "workspace": str(store.workspace), "version": __version__}
    if args.command == "demo":
        data = demo_dataset()
        result = run_research(store, data, engine="demo", allow_synthetic=True, pause_after_analysis=args.pause_after_analysis)
        if result["status"] != "paused":
            verification = run_verification(store, _demo_project(store))
            result["verification"] = verification["verification"]
            result["candidate"] = verification["candidate"]
            if verification["status"] == "blocked":
                result["status"] = "blocked"
        return result
    if args.command == "demo-app":
        research = run_research(store, demo_dataset(), engine="demo", allow_synthetic=True)
        opportunities = list_opportunities(store, research["workflow_id"], allow_synthetic=True)
        if not opportunities:
            return {"status": "blocked", "mode": "demo", "message": "Demo research has no eligible opportunity"}
        app = {"name": "ShiftPresets", "bundle_id": "com.example.shiftpresets", "minimum_ios": "17.0",
               "destinations": []}
        plan = run_app_plan(store, research["workflow_id"], opportunities[0]["id"], app,
                            engine="demo", allow_synthetic=True)
        if plan["status"] != "planned":
            return plan
        result = create_app(store, plan["plan_id"], args.output)
        return {**result, "mode": "demo", "research_workflow_id": research["workflow_id"],
                "workflow_id": plan["workflow_id"], "report": research["report"],
                "research_plan": research["research_plan"], "tasks": research["tasks"] + plan["tasks"]}
    if args.command in {"collect", "import-data"}:
        data = (collect_catalog(args.terms, limit=args.limit, allow_ai=args.allow_ai)
                if args.command == "collect" else read_json(args.file))
        path = _save_current(store, data)
        return {"status": "collected", "dataset": str(path), "observations": len(data["observations"]),
                "synthetic": data["synthetic"], "ai_allowed": data["ai_allowed"],
                "note": "Katalog sırası organik App Store sıralaması olarak kullanılmaz."}
    if args.command == "research":
        data = _research_data(args, store.workspace)
        return run_research(store, data, engine=args.engine, options=_options(args),
                            allow_synthetic=args.allow_synthetic, max_batches=args.max_batches,
                            batch_bytes=args.batch_bytes, fresh=args.fresh)
    if args.command == "ideas":
        research_id = args.research_run or latest_research_id(store)
        opportunities = list_opportunities(store, research_id, allow_synthetic=args.allow_synthetic)
        return {"status": "available", "research_workflow_id": research_id,
                "opportunities": [{"id": item["id"], **item["opportunity"], "synthetic": item["synthetic"],
                                   "limitations": item["limitations"]} for item in opportunities]}
    if args.command == "plan-app":
        app = {"name": args.name, "bundle_id": args.bundle_id, "minimum_ios": args.minimum_ios,
               "destinations": args.destination}
        return run_app_plan(store, args.research_run or latest_research_id(store), args.opportunity, app,
                            engine=args.engine, options=_options(args), allow_synthetic=args.allow_synthetic,
                            pause_after_plan=args.pause_after_plan, fresh=args.fresh)
    if args.command == "create-app":
        return create_app(store, args.plan_id, args.output, destinations=args.destination)
    if args.command == "configure-app":
        return configure_app(store, args.project, args.destination)
    if args.command == "check-app":
        return check_app(args.project)
    if args.command == "resume":
        return resume_workflow(store, args.workflow_id)
    if args.command == "retry":
        task = store.task(args.task_id)
        command = [sys.executable, "-m", "pusula", "--workspace", str(store.workspace)]
        if task["mode"] == "verification":
            return {"status": "blocked", "task": task_summary(store, task),
                    "message": "Verification uses a fresh attempt for each invocation.",
                    "next": shlex.join([*command, "verify", "--project-id", task["input"]["project_id"]])}
        workflow_id = owning_workflow(store, task)
        return {"status": "queued", "task": task_summary(store, store.requeue(args.task_id)),
                "next": shlex.join([*command, "resume", "--workflow-id", workflow_id])}
    if args.command == "project-init":
        manifest = register_project(store.workspace, args.project, read_json(args.spec), read_json(args.verification))
        return {"status": "registered", "project_id": manifest["id"], "base_commit": manifest["base_commit"],
                "required_rules": manifest["policy"]["required_rules"],
                "next": shlex.join([sys.executable, "-m", "pusula", "--workspace", str(store.workspace),
                                    "verify", "--project-id", manifest["id"]])}
    if args.command == "verify":
        return run_verification(store, load_project(store.workspace, args.project_id))
    if args.command == "build":
        return run_build(store, load_project(store.workspace, args.project_id), options=_options(args), fresh=args.fresh)
    raise ValueError("Unknown command")


def _emit(result, machine):
    if machine:
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
        return
    if result.get("mode") == "demo":
        print("DEMO — sentetik pazar verisi; gerçek araştırma önerisi değildir.")
    print(f"Durum: {result.get('status', 'bilgi')}")
    for key in ("stage", "error", "message", "note", "notice", "workspace", "dataset", "project", "candidate",
                "research_workflow_id", "workflow_id", "plan_id", "project_id", "next", "diagnose", "share_log"):
        if result.get(key):
            print(f"{key}: {result[key]}")
    if "report" in result:
        for key, value in result["report"].items():
            print(f"rapor {key}: {value}")
    if "verification" in result:
        verification = result["verification"]
        print(f"Testler: {verification['status']} — {verification.get('tests_run', 0)} çalıştırıldı")
        for diagnostic in verification.get("diagnostics", []):
            print(f"  {diagnostic}")
    if plan := result.get("research_plan"):
        print(f"Araştırma planı: {len(plan['batches'])} parti, {plan['coverage']['observations']} gözlem")
        if "reviewed_batches" in plan:
            print(f"  Analiz edilen: {plan['analyzed_batches']}, eleştirisi tamamlanan: {plan['reviewed_batches']}")
        else:
            print(f"  Planlanan ilk model çağrıları: {plan['planned_model_calls']}")
        for batch in plan["batches"]:
            metrics = ", ".join(f"{name} ({count})" for name, count in sorted(batch["metrics"].items()))
            print(f"  Parti {batch['number']}: {batch['observations']} gözlem, "
                  f"{batch['evidence_bytes']} UTF-8 bayt, {metrics}")
        if plan["coverage"]["missing_metrics"]:
            print("  Veri türü eksikleri: " + ", ".join(plan["coverage"]["missing_metrics"]))
    for task in result.get("tasks", [result["task"]] if "task" in result else []):
        print(f"{task['task_id']}  {task['kind']}  {task['status']}  deneme={task['attempt_count']}")
        if task.get("batch_number") is not None:
            print(f"  Parti {task['batch_number']}")
        if task.get("last_error"):
            print(f"  {task['last_error']}")
        for attempt in task.get("attempts", []):
            print(f"  Deneme {attempt['number']} ({attempt['status']}): {attempt['directory']}")
            for name, path in attempt["files"].items():
                print(f"    {name}: {path}")
        for item in task.get("guidance", []):
            print(f"  {item}")
        for name, command in task.get("commands", {}).items():
            print(f"  {name}: {command}")
    if "claude" in result or "series" in result or "events" in result:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    for opportunity in result.get("opportunities", []):
        print(f"{opportunity['id']}  {opportunity['title']}")
        print(f"  {opportunity['problem']}")
    for issue in result.get("errors", []) + result.get("configuration_errors", []):
        print(f"  {issue}")


def main(argv=None):
    args = _parser().parse_args(argv)
    if args.command == "diagnose" and args.share:
        args.json = True
    store = None
    previous_handler = None
    try:
        if hasattr(signal, "SIGTERM"):
            def interrupted(signum, frame):
                raise KeyboardInterrupt
            previous_handler = signal.signal(signal.SIGTERM, interrupted)
        if args.command == "doctor":
            result = doctor(args.claude_bin)
            _emit(result, args.json)
            return 2 if (args.require_claude and not result["claude"]["ready"] or args.require_xcode and not result["xcode"]["available"]) else 0
        workspace = Path(args.workspace).expanduser().resolve()
        if args.command == "research" and args.preflight:
            _, plan = prepare_research(_research_data(args, workspace), engine=args.engine,
                                       allow_synthetic=args.allow_synthetic, max_batches=args.max_batches,
                                       batch_bytes=args.batch_bytes)
            _emit({"status": "preflight_ok", "mode": args.engine, "research_plan": plan}, args.json)
            return 0
        if args.command == "diagnose" and not (workspace / "state.sqlite3").is_file():
            raise ValueError("Bu çalışma alanında bir durum veritabanı bulunamadı. --workspace yolunu denetleyin.")
        store = Store(Path(args.workspace))
        if args.command == "status":
            result = {"status": "ok", "workspace": str(store.workspace), "tasks": [task_summary(store, task) for task in store.tasks()]}
        elif args.command == "events":
            result = {"status": "ok", "events": store.events(args.task)}
        elif args.command == "diagnose":
            if args.share:
                if args.task:
                    raise ValueError("--share ile bir görev kimliği yerine --workflow-id kullanın.")
                _emit(research_log(store, args.workflow_id, include_notes=args.include_notes), True)
                return 0
            if args.workflow_id or args.include_notes:
                raise ValueError("--workflow-id ve --include-notes için --share gerekir.")
            result = diagnose(store, args.task)
        elif args.command == "trends":
            available = [read_json(path) for path in sorted((store.workspace / "datasets").glob("*.json"))]
            if any(not isinstance(data, dict) for data in available):
                raise ValueError("Malformed stored dataset")
            datasets = [data for data in available if data.get("synthetic") is (args.mode == "demo")]
            result = build_trends(datasets, window=args.window)
            result.update(mode=args.mode, datasets_used=len(datasets), datasets_ignored=len(available) - len(datasets))
        elif args.command == "report":
            report = {"json": str(store.workspace / "reports" / "report.json"),
                      "markdown": str(store.workspace / "reports" / "report.md"),
                      "html": str(store.workspace / "reports" / "report.html")}
            if not Path(report["html"]).is_file():
                raise ValueError("No report yet; run demo or research first")
            result = {"status": "available", "report": report}
            if args.open:
                import webbrowser
                webbrowser.open(Path(report["html"]).as_uri())
        else:
            with store.lock():
                store.recover()
                try:
                    result = _dispatch(args, store)
                except ResearchPreflightError as exc:
                    store.event(None, "research_preflight_failed", {"error_code": exc.code, "detail": str(exc)})
                    raise
        if result.get("status") in {"blocked", "needs_more_data", "stale"} and (result.get("tasks") or result.get("task")):
            result["diagnose"] = shlex.join([sys.executable, "-m", "pusula", "--workspace", str(store.workspace),
                                             "diagnose"])
        if "research_plan" in result:
            result["share_log"] = _share_log_command(store, result["research_plan"]["workflow_id"])
        _emit(result, args.json)
        return 2 if result.get("status") in {"blocked", "failed", "stale"} else 0
    except KeyboardInterrupt:
        _emit({"status": "paused", "message": "Çalışma kesildi; kayıtlar korundu. Durumu kontrol edip resume kullanın."}, args.json)
        return 130
    except ResearchPreflightError as exc:
        result = {"status": "blocked", "stage": "research_preflight", "error": str(exc), "error_code": exc.code}
        if store is not None:
            result["share_log"] = _share_log_command(store)
        _emit(result, args.json)
        return 2
    except (ValueError, OSError, RuntimeError, KeyError) as exc:
        _emit({"status": "blocked", "stage": args.command, "error": f"{type(exc).__name__}: {exc}"}, args.json)
        return 2
    finally:
        if store is not None:
            store.close()
        if previous_handler is not None:
            signal.signal(signal.SIGTERM, previous_handler)


def _share_log_command(store, workflow_id=None):
    command = [sys.executable, "-m", "pusula", "--workspace", str(store.workspace), "diagnose", "--share"]
    if workflow_id:
        command.extend(("--workflow-id", workflow_id))
    return shlex.join(command)
