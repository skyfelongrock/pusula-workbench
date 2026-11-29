import json
import tempfile
import unittest
from pathlib import Path

from pusula.reports import render_report
from pusula.research import demo_analysis, demo_dataset, demo_review


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.dataset = demo_dataset()
        self.analysis = demo_analysis("analysis-1", self.dataset)
        self.review = demo_review("review-1", self.dataset, self.analysis)
        self.summaries = [
            {"task_id": identifier, "status": "accepted", "current": True}
            for identifier in ("analysis-1", "review-1")
        ]

    def render(self, root):
        return render_report(Path(root), self.dataset, [self.analysis], [self.review], self.summaries)

    def test_report_labels_fictional_evidence_and_escapes_untrusted_content(self):
        self.analysis["claims"][0]["text"] = '<script>alert("x")</script>'
        self.dataset["observations"][0]["source_url"] = 'https://example.com/?a=" onfocus="x&b=2'.replace(" ", "%20")
        self.dataset["observations"][0]["app_name"] = '<img src=x onerror=alert(1)>'
        with tempfile.TemporaryDirectory() as root:
            result = self.render(root)
            self.assertEqual(result["status"], "ready_for_review")
            page = Path(result["html"]).read_text()
            self.assertIn("SYNTHETIC", page)
            self.assertIn("&lt;script&gt;", page)
            self.assertIn("&quot;", page)
            self.assertIn("&amp;b=2", page)
            self.assertNotIn("<script>", page)
            self.assertNotIn("<img", page)
            markdown = Path(result["markdown"]).read_text()
            self.assertIn("SYNTHETIC", markdown)
            self.assertIn("https://example.com", markdown)
            self.assertNotIn("<script>", markdown)
            payload = json.loads(Path(result["json"]).read_text())
            self.assertEqual(payload["status"], "ready_for_review")
            self.assertTrue(payload["synthetic"])
            self.assertEqual(payload["analyses"][0]["claims"][0]["text"], '<script>alert("x")</script>')

    def test_synthetic_data_reports_the_recorded_output_engine(self):
        with tempfile.TemporaryDirectory() as root:
            for mode, expected in (("claude", "Claude outputs"), ("demo", "Offline demo sample outputs")):
                with self.subTest(mode=mode):
                    for task in self.summaries:
                        task["mode"] = mode
                    result = self.render(root)
                    payload = json.loads(Path(result["json"]).read_text())
                    self.assertTrue(payload["synthetic"])
                    self.assertEqual(payload.get("execution_mode"), mode)
                    for key in ("html", "markdown"):
                        report = Path(result[key]).read_text()
                        self.assertIn("SYNTHETIC DATA", report)
                        execution = next(line for line in report.splitlines() if "Execution ·" in line)
                        self.assertIn(expected, execution)
                        self.assertEqual("offline" in execution.lower(), mode == "demo")
                        self.assertNotIn("offline sample outputs", report.lower())

    def test_blocked_synthetic_report_does_not_claim_an_output_exists(self):
        with tempfile.TemporaryDirectory() as root:
            result = render_report(root, self.dataset, [], [], [
                {"task_id": "analysis-1", "status": "blocked", "current": False, "mode": "demo"},
            ])
            self.assertEqual(result["status"], "blocked")
            payload = json.loads(Path(result["json"]).read_text())
            self.assertEqual(payload.get("execution_mode"), "no_output")
            for key in ("html", "markdown"):
                report = Path(result[key]).read_text()
                self.assertIn("SYNTHETIC DATA", report)
                self.assertIn("No analysis or critique outputs are available.", report)
                self.assertNotIn("offline", report.lower())

    def test_each_rank_evidence_entry_shows_its_keyword_and_app_id(self):
        dataset = demo_dataset()
        for index, (row, rank, keyword) in enumerate(zip(
            dataset["observations"], (2, 27), ("daily violin practice", "beginner <b>banjo</b> lessons")
        ), 1):
            row.update(
                id=f"feed-{index}", app_id="app-<841>", metric="keyword_rank", unit="position",
                value=rank, keyword=keyword, source_url="https://example.com/search-measurements",
            )
        analysis = demo_analysis("analysis-1", dataset)
        analysis["claims"] = [{
            "text": "The same app appears in two fictional search measurements.",
            "kind": "observation", "evidence_ids": ["feed-1", "feed-2"],
        }]
        review = demo_review("review-1", dataset, analysis)
        with tempfile.TemporaryDirectory() as root:
            result = render_report(root, dataset, [analysis], [review], self.summaries)
            self.assertEqual(result["status"], "needs_more_data")
            for key, separator in (("html", "<article"), ("markdown", '<a id="evidence-')):
                report = Path(result[key]).read_text()
                for entry, expected in zip(
                    report.split(separator)[1:],
                    ("daily violin practice", "beginner &lt;b&gt;banjo&lt;/b&gt; lessons"),
                    strict=True,
                ):
                    self.assertIn(f"Keyword {expected}", entry)
                    self.assertIn("App ID app-&lt;841&gt;", entry)
                self.assertNotIn("<b>banjo</b>", report)

    def test_rejection_or_blocking_issue_keeps_report_blocked_and_visible(self):
        self.review["verdict"] = "rejected"
        self.review["issues"] = [{
            "severity": "blocking", "description": "Insufficient support for this claim.",
            "evidence_ids": self.analysis["claims"][0]["evidence_ids"],
        }]
        with tempfile.TemporaryDirectory() as root:
            result = self.render(root)
            self.assertEqual(result["status"], "blocked")
            self.assertIn("Insufficient support for this claim.", Path(result["markdown"]).read_text())
            self.assertIn("rejected", Path(result["html"]).read_text())

    def test_stale_or_missing_task_cannot_produce_ready_status(self):
        self.summaries[0]["current"] = False
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(self.render(root)["status"], "blocked")
            self.summaries = self.summaries[1:]
            self.assertEqual(self.render(root)["status"], "blocked")

    def test_accepted_task_with_missing_output_blocks_report(self):
        self.summaries.append({"task_id": "analysis-2", "status": "accepted", "current": True})
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(self.render(root)["status"], "blocked")

    def test_more_data_is_reported_separately_from_blocking(self):
        self.review["verdict"] = "needs_more_data"
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(self.render(root)["status"], "needs_more_data")

    def test_invalid_live_header_keeps_synthetic_rows_visibly_labeled(self):
        self.dataset["synthetic"] = False
        with tempfile.TemporaryDirectory() as root:
            result = self.render(root)
            self.assertEqual(result["status"], "blocked")
            page = Path(result["html"]).read_text()
            self.assertIn("SYNTHETIC", page)
            self.assertNotIn("LIVE DATA", page)

    def test_unsafe_url_is_not_emitted_as_a_link(self):
        self.dataset["observations"][0]["source_url"] = 'javascript:alert(1)'
        with tempfile.TemporaryDirectory() as root:
            result = self.render(root)
            self.assertEqual(result["status"], "blocked")
            self.assertNotIn('href="javascript:', Path(result["html"]).read_text())
