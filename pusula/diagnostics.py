"""Explain recorded failures without dumping prompts, environment or raw logs."""

import shlex
import sys

from .io import within
from .pipeline import owning_workflow, task_summary


_FILES = ("context.json", "runtime.json", "gates.json", "stderr.log", "stdout.ndjson", "output.json",
          "verification/receipt.json")
_ADVICE = {
    "context_limit": "İşin girdisini küçültüp yeni bir akış başlatın.",
    "output_limit": "Görev aşamasını ve çıktı sınırını inceleyin. Daha küçük partiler analiz ve eleştiri çıktısını da kısaltabilir.",
    "authentication": "Claude Code oturumunu `claude auth status` ile kontrol edin ve gerekirse `claude auth login` çalıştırın.",
    "api_key_opt_in": "Abonelik için ANTHROPIC_API_KEY değişkenini kaldırın. API faturalandırmasını tercih ediyorsanız araştırmayı --allow-api-key ile başlatın.",
    "quota": "Claude kullanım veya bütçe sınırını kontrol edin. Limit yenilenince aynı görevi yeniden deneyin.",
    "timeout": "Bağlantıyı ve Claude sürecini kontrol edin. Sabit süre değişecekse yeni akışı --timeout ile başlatın.",
    "configuration": "İşletim sistemini, Claude sürümünü ve gereken bayrakları `doctor --require-claude` ile kontrol edin.",
    "executable": "Resmi Claude Code CLI’ı yükleyin veya mevcut --claude-bin yolunu düzeltin.",
    "permission_denied": "Günlükte reddedilen araç veya yolu bulun ve girdiyi çalışma alanı sınırlarına uygun hale getirin.",
    "protocol": "Resmi Claude CLI sürümünü `doctor --require-claude` ile kontrol edin, sonra deneme günlüğündeki sonuç zarfına bakın.",
    "validation": "Başarısız kural veya test ayrıntısı için gates.json dosyasına ve varsa verification/receipt.json dosyasına bakın.",
    "negative_review": "Rapor veya kabul edilmiş eleştiri çıktısındaki gerekçeleri inceleyin. Yeni kanıt ekleyip yeniden araştırın.",
    "stale": "Çalışma alanındaki değişmiş ya da kayıp kabul dosyalarını inceleyin. Aynı akışı sürdürmek, bütçe kaldığında geçersiz sonucu yeniden hesaplar.",
}


def diagnose(store, task_id=None):
    base = [sys.executable, "-m", "pusula", "--workspace", str(store.workspace)]
    tasks = []
    for task in [store.task(task_id)] if task_id else store.tasks():
        summary = task_summary(store, task)
        status = summary["status"]
        failure = (task["last_error"] or "").partition(":")[0]
        if status == "accepted" and task["kind"] in {"review", "product_review"}:
            if store.output(task["id"])["verdict"] != "supported":
                failure = "negative_review"
        if task_id or status != "accepted" or failure:
            attempts = []
            for attempt in store.attempts(task["id"]):
                directory = within(store.workspace, store.workspace / attempt["log_dir"])
                files = {name: str(path) for name in _FILES
                         if (path := within(directory, directory / name)).is_file()}
                attempts.append({**{key: attempt[key] for key in ("number", "status", "error", "writer_uncertain")},
                                 "directory": str(directory), "files": files})
            if status == "stale":
                failure = "stale"
            elif failure.startswith(("OUTPUT-", "EVIDENCE-", "DATA-", "REVIEW-", "TEST-", "SOURCE-", "POLICY-", "PLAN-")):
                failure = "validation"
            workflow_id = task["input"].get("workflow_id")
            remaining = task["max_attempts"] - task["attempt_count"]
            commands = {"events": shlex.join([*base, "events", "--task", task["id"]])}
            guidance = [_ADVICE.get(failure, "Son denemenin hata metnini ve listelenen dosyaları inceleyin.")] if failure else []
            if failure == "context_limit" and task["kind"] in {"analysis", "review"}:
                guidance = ["Daha küçük --batch-bytes ile ön kontrol ve yeni araştırma çalıştırın. "
                            "Tek gözlem sığmazsa kaynağı izinli ve daha küçük bir kayıt olarak yeniden dışa aktarın."]
            if any(item["writer_uncertain"] for item in attempts):
                guidance.append("Önceki yazıcı süreçleri kapandığında akışı yeniden kontrol edin.")
            elif task["mode"] == "verification" and status == "blocked":
                commands["verify"] = shlex.join([*base, "verify", "--project-id", task["input"]["project_id"]])
            elif workflow_id and status in {"queued", "blocked", "stale"}:
                try:
                    owning_workflow(store, task)
                except (KeyError, OSError, ValueError) as exc:
                    guidance.append(f"Kayıtlı akış doğrulanamadı: {exc}")
                else:
                    if status == "blocked" and remaining and failure != "context_limit":
                        commands["retry"] = shlex.join([*base, "retry", task["id"]])
                    if (status in {"queued", "stale"} and remaining) or "retry" in commands:
                        commands["resume"] = shlex.join([*base, "resume", "--workflow-id", workflow_id])
            if status == "blocked" and not remaining and task["mode"] != "verification":
                guidance.append("Deneme bütçesi tükendi. Sorunu giderip yeni iş akışı başlatın.")
            batch_index = task["input"].get("batch_index")
            tasks.append({**summary, "workflow_id": workflow_id,
                          "batch_number": batch_index + 1 if type(batch_index) is int else None,
                          "attempts_remaining": remaining, "failure_kind": failure or None,
                          "guidance": guidance, "commands": commands, "attempts": attempts})
    return {"status": "ok", "workspace": str(store.workspace), "tasks": tasks,
            "message": "Kayıtlı sorun bulunamadı." if not tasks else "Deneme dosyaları yereldir ve kaynak verisi içerebilir."}
