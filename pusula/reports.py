"""Evidence-linked, self-contained local research reports."""

import re
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from urllib.parse import quote

from .io import atomic_write, canonical_json, within, write_json
from .research import valid_source_url, validate_analysis, validate_dataset, validate_review

_HUMAN_REVIEW = (
    "Structural checks verify output shape and evidence references. "
    "Human review is required to assess semantic entailment, representativeness, and any product decision."
)
_METRIC_NOTE = "Catalog data is metadata. Popularity is a published index. Downloads and revenue are estimates."
_EXECUTION_LABELS = {
    "claude": "Claude outputs.",
    "demo": "Offline demo sample outputs.",
    "mixed": "Claude and offline demo outputs.",
    "unknown": "The output engine is unverified.",
    "no_output": "No analysis or critique outputs are available.",
}
_STYLE = """
:root{font-family:system-ui,sans-serif;color:#162522;background:#f3f5f0;line-height:1.55}
body{margin:0}main{max-width:56rem;margin:auto;padding:clamp(1rem,4vw,3rem)}
header{background:#173c35;color:white;padding:1.5rem 2rem;border-radius:1rem}
h1{margin:.2rem 0;font-size:clamp(2rem,6vw,3.25rem);line-height:1.1}
section{background:white;border:1px solid #d9e2db;border-radius:.75rem;padding:.7rem 1.5rem;margin:1rem 0}
h2,h3{line-height:1.25}h3{margin-bottom:.25rem}p{margin:.55rem 0}
a{color:#095a4a;text-underline-offset:.15em;overflow-wrap:anywhere}a:focus-visible{outline:2px solid #cb7235}
.mode{font-weight:700}.status{font-weight:650}.blocked{color:#962424}.needs_more_data{color:#794706}
article{border-top:1px solid #d9e2db;padding:.55rem 0;overflow-wrap:anywhere}
"""


def _objects(value):
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _strings(value):
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _task_id(output):
    identifier = output.get("task_id")
    return identifier if isinstance(identifier, str) and identifier else None


def _execution_mode(outputs, summaries):
    if not outputs:
        return "no_output"
    output_ids = {_task_id(output) for output in outputs}
    matching = [task for task in summaries if _task_id(task) in output_ids]
    modes = [task.get("mode") for task in matching]
    if (
        None in output_ids or len(matching) != len(output_ids)
        or {_task_id(task) for task in matching} != output_ids
        or any(mode not in ("demo", "claude") for mode in modes)
    ):
        return "unknown"
    return modes[0] if len(set(modes)) == 1 else "mixed"


def _report_state(dataset, analyses, reviews, summaries):
    errors = validate_dataset(dataset, allow_synthetic=True)
    analysis_ids = [_task_id(analysis) for analysis in analyses]
    review_ids = [_task_id(review) for review in reviews]
    known_tasks = {_task_id(task) for task in summaries if _task_id(task) is not None}
    output_ids = analysis_ids + review_ids
    if not analyses or len(analyses) != len(reviews):
        errors.append("A completed analysis and independent critique are required for every batch.")
    if not summaries or any(
        _task_id(task) is None or task.get("status") != "accepted" or task.get("current") is not True
        for task in summaries
    ):
        errors.append("Every task must be accepted and current.")
    if (
        None in output_ids or set(output_ids) != known_tasks or len(set(output_ids)) != len(output_ids)
        or len(known_tasks) != len(summaries)
    ):
        errors.append("Output task IDs must match unique task summaries.")
    if not errors:
        for analysis, identifier in zip(analyses, analysis_ids):
            errors.extend(validate_analysis(analysis, dataset, identifier))
        for analysis, review, identifier in zip(analyses, reviews, review_ids):
            errors.extend(validate_review(review, dataset, analysis, identifier))
    blocking_critique = any(
        review.get("verdict") == "rejected" or any(
            issue.get("severity") == "blocking" for issue in _objects(review.get("issues"))
        )
        for review in reviews
    )
    if errors or blocking_critique:
        return "blocked", errors
    if any(analysis["decision"] == "insufficient_data" for analysis in analyses) or any(
        review["verdict"] == "needs_more_data" for review in reviews
    ):
        return "needs_more_data", []
    return "ready_for_review", []


def _markdown_text(value):
    escaped = escape(" ".join(str(value).splitlines()), quote=False)
    return re.sub(r"([\\`*_{}\[\]()#|~])", r"\\\1", escaped)


def _html_text(value):
    return escape(str(value))


def _fragments(analyses, reviews, summaries, errors):
    # Each report uses the same text, hierarchy and evidence references.
    for index, analysis in enumerate(analyses, 1):
        lines = [
            (0, f"Task {analysis.get('task_id', '')} · Decision {analysis.get('decision', '')}", []),
            (0, analysis.get("summary", ""), []),
        ]
        for claim in _objects(analysis.get("claims")):
            lines.append((0, f"{claim.get('kind', 'Claim')} · {claim.get('text', '')}", _strings(claim.get("evidence_ids"))))
        for opportunity in _objects(analysis.get("opportunities")):
            lines.append((1, opportunity.get("title", "Opportunity"), []))
            for label, field in (
                ("Target user", "target_user"), ("Problem", "problem"), ("Differentiation", "differentiation"),
            ):
                lines.append((0, f"{label} · {opportunity.get(field, '')}", []))
            for label, field in (("MVP", "mvp"), ("Uncertainty", "uncertainties"), ("Next validation", "next_validation")):
                for item in _strings(opportunity.get(field)):
                    lines.append((0, f"{label} · {item}", []))
            for label, field in (("Supporting evidence", "evidence_ids"), ("Counterevidence", "counterevidence_ids")):
                lines.append((0, label, _strings(opportunity.get(field))))
        for limitation in _strings(analysis.get("limitations")):
            lines.append((0, f"Limitation · {limitation}", []))
        yield f"Analysis {index}", lines
    for index, review in enumerate(reviews, 1):
        lines = [
            (0, f"Task {review.get('task_id', '')} · Verdict {review.get('verdict', '')}", []),
            (0, review.get("summary", ""), []),
            (0, f"Checked claim indices · {review.get('checked_claims', [])}", []),
        ]
        for issue in _objects(review.get("issues")):
            description = f"{issue.get('severity', 'Issue')} · {issue.get('description', '')}"
            lines.append((0, description, _strings(issue.get("evidence_ids"))))
        yield f"Independent critique {index}", lines
    yield "Task status", [
        (0, f"{task.get('task_id', '')} · {task.get('status', '')} · {'current' if task.get('current') is True else 'stale or unverified'}", [])
        for task in summaries
    ]
    if errors:
        yield "Validation", [(0, error, []) for error in errors]


def _evidence_links(identifiers, anchors):
    markdown, html = [], []
    for identifier in identifiers:
        anchor = anchors.get(identifier)
        if anchor:
            markdown.append(f"[{_markdown_text(identifier)}](#{anchor})")
            html.append(f'<a href="#{anchor}">{escape(identifier)}</a>')
        else:
            markdown.append(_markdown_text(identifier))
            html.append(escape(identifier))
    return ", ".join(markdown), ", ".join(html)


def _render_text(payload, rows):
    mode = payload["evidence_mode"]
    execution = _EXECUTION_LABELS[payload["execution_mode"]]
    status = payload["status"]
    scope = "US · English (en-US) · iPhone"
    date = payload["generated_at"]
    markdown = [
        "# Pusula research report", "", f"**{mode}**", "",
        f"- Status · `{status}`", f"- Execution · {execution}",
        f"- Scope · {scope}", f"- Generated UTC · {date}",
        "", _HUMAN_REVIEW, "", _METRIC_NOTE, "",
    ]
    html = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>Pusula research report</title><style>{_STYLE}</style></head><body><main>",
        f'<header><h1>Pusula research report</h1><p class="mode">{mode}</p>'
        f'<p>Execution · {execution}</p><p>{scope} · {date}</p></header>',
        f'<section><p class="status {status}">Status · {status}</p><p>{_HUMAN_REVIEW}</p><p>{_METRIC_NOTE}</p></section>',
    ]
    if (plan := payload.get("research_plan")) is not None:
        coverage = plan["coverage"]
        lines = [f"Batches reviewed: {plan['reviewed_batches']} of {len(plan['batches'])}.",
                 f"Observations: {coverage['observations']}. App IDs: {coverage['distinct_app_ids']}. "
                 f"Source names: {coverage['distinct_source_names']}.",
                 f"Effective dates: {coverage['earliest_effective_date']} to {coverage['latest_effective_date']}.",
                 "Present metrics: " + ", ".join(f"{metric} ({count})" for metric, count in coverage["metrics"].items()),
                 "Missing metrics: " + (", ".join(coverage["missing_metrics"]) or "none")]
        markdown.extend(("## Evidence coverage", "", *(f"- {line}" for line in lines), ""))
        html.extend(("<section><h2>Evidence coverage</h2>", *(f"<p>{escape(line)}</p>" for line in lines), "</section>"))
    anchors = {row["id"]: f"evidence-{index}" for index, row in enumerate(rows, 1)}
    for title, lines in _fragments(
        payload["analyses"], payload["reviews"], payload["tasks"], payload["validation_errors"]
    ):
        markdown.extend((f"## {title}", ""))
        html.append(f"<section><h2>{title}</h2>")
        for heading, value, identifiers in lines:
            md_links, html_links = _evidence_links(identifiers, anchors)
            md_text, html_text = _markdown_text(value), _html_text(value)
            if md_links:
                md_text += f" · {md_links}"
                html_text += f" · {html_links}"
            if heading:
                markdown.extend(("", f"### {md_text}", ""))
                html.append(f"<h3>{html_text}</h3>")
            else:
                markdown.append(f"- {md_text}")
                html.append(f"<p>{html_text}</p>")
        markdown.append("")
        html.append("</section>")
    markdown.extend(("## Evidence and provenance", ""))
    html.append("<section><h2>Evidence and provenance</h2>")
    for row in rows:
        anchor = anchors[row["id"]]
        title = f"{row['id']} · {row.get('app_name', '')}"
        metadata = [
            f"App ID {row.get('app_id', '')}", row.get("evidence_type", ""), row.get("metric", ""),
            row.get("unit", ""), row.get("effective_date", ""), f"Captured {row.get('observed_at', '')}",
        ]
        if isinstance(row.get("keyword"), str) and row["keyword"]:
            metadata.append(f"Keyword {row['keyword']}")
        summary = " · ".join(str(field) for field in metadata)
        value = row.get("value")
        detail = value if isinstance(value, str) else canonical_json(value)
        source_name = row.get("source_name", "")
        url = row.get("source_url")
        md_source = _markdown_text(source_name)
        html_source = escape(str(source_name))
        if valid_source_url(url):
            safe_destination = quote(url, safe=":/?#[]@!$&'()*+,;=%")
            md_source = f"[{md_source}](<{safe_destination}>)"
            html_source = f'<a rel="noreferrer" href="{escape(url, quote=True)}">{html_source}</a>'
        markdown.extend((
            f'<a id="{anchor}"></a>', f"### {_markdown_text(title)}", "",
            f"- {_markdown_text(summary)}", f"- Source · {md_source}", f"- {_markdown_text(detail)}", "",
        ))
        html.append(
            f'<article id="{anchor}"><h3>{_html_text(title)}</h3><p>{_html_text(summary)}</p>'
            f'<p>Source · {html_source}</p><p>{_html_text(detail)}</p></article>'
        )
    html.append("</section></main></body></html>")
    return "\n".join(markdown), "\n".join(html) + "\n"


def render_report(workspace, dataset, analyses, reviews, task_summaries, *, research_plan=None):
    """Write a report for ordered analysis/critique pairs and their current task summaries."""
    analysis_results = _objects(analyses)
    review_results = _objects(reviews)
    summaries = _objects(task_summaries)
    status, errors = _report_state(dataset, analysis_results, review_results, summaries)
    for value, objects in ((analyses, analysis_results), (reviews, review_results), (task_summaries, summaries)):
        if not isinstance(value, list) or len(objects) != len(value):
            status = "blocked"
            errors.append("Report inputs must be arrays of output or task objects.")
            break
    observations = _objects(dataset.get("observations")) if isinstance(dataset, dict) else []
    synthetic_dataset = isinstance(dataset, dict) and dataset.get("synthetic") is True
    has_synthetic_rows = any(row.get("evidence_type") == "synthetic" for row in observations)
    if synthetic_dataset and all(row.get("evidence_type") == "synthetic" for row in observations):
        mode = "SYNTHETIC DATA · Fictional evidence."
    elif synthetic_dataset or has_synthetic_rows:
        mode = "SYNTHETIC EVIDENCE PRESENT · Invalid dataset mode."
    else:
        mode = "LIVE DATA · Imported or collected market evidence."
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "synthetic": synthetic_dataset or has_synthetic_rows,
        "evidence_mode": mode,
        "execution_mode": _execution_mode(analysis_results + review_results, summaries),
        "status": status,
        "human_review": _HUMAN_REVIEW,
        "dataset": dataset,
        "analyses": analysis_results,
        "reviews": review_results,
        "tasks": summaries,
        "validation_errors": errors,
    }
    if research_plan is not None:
        payload["research_plan"] = research_plan
    rows = {
        row["id"]: row for row in observations if isinstance(row.get("id"), str)
    }
    markdown, html = _render_text(payload, list(rows.values()))
    workspace = Path(workspace)
    report_dir = within(workspace, workspace / "reports")
    paths = {key: within(report_dir, report_dir / filename) for key, filename in (
        ("json", "report.json"), ("markdown", "report.md"), ("html", "report.html"),
    )}
    atomic_write(paths["markdown"], markdown)
    atomic_write(paths["html"], html)
    write_json(paths["json"], payload)
    return {**{key: str(path) for key, path in paths.items()}, "status": status}
