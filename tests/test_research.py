import math
import unittest
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone

from pusula import research
from pusula.io import canonical_json


def live_dataset(*rows):
    return {
        "schema_version": 1, "market": "US", "language": "en-US", "device": "iphone",
        "synthetic": False, "ai_allowed": True, "rights_basis": "Owned measurement data",
        "observations": list(rows),
    }


def rank_row(day, value, *, identifier=None, keyword="focus timer", source="Research export"):
    return {
        "id": identifier or f"rank-{day}", "app_id": "123", "app_name": "App Example",
        "metric": "keyword_rank", "value": value, "unit": "position", "keyword": keyword,
        "evidence_type": "observed", "source_name": source, "source_url": "https://example.com/ranks",
        "observed_at": f"{day}T12:00:00Z", "effective_date": str(day),
    }


class DatasetTests(unittest.TestCase):
    def setUp(self):
        self.data = live_dataset(rank_row(date(2024, 1, 1), 5))

    def test_valid_dataset_and_synthetic_opt_in(self):
        self.assertEqual(research.validate_dataset(self.data, for_ai=True), [])
        demo = research.demo_dataset()
        self.assertTrue(research.validate_dataset(demo))
        self.assertEqual(research.validate_dataset(demo, allow_synthetic=True, for_ai=True), [])
        self.assertTrue(all(row["evidence_type"] == "synthetic" for row in demo["observations"]))
        self.assertGreaterEqual(sum(row["metric"] == "review" for row in demo["observations"]), 2)

    def test_invalid_headers_scope_and_provenance(self):
        for field, value in (
            ("schema_version", True), ("market", "GB"), ("language", "de-DE"),
            ("device", "ipad"), ("rights_basis", " "), ("synthetic", "false"),
        ):
            with self.subTest(field=field):
                self.assertTrue(research.validate_dataset({**self.data, field: value}))
        for field, value in (
            ("market", "GB"), ("source_name", ""), ("app_id", 5), ("keyword", None),
            ("source_url", "http://example.com"), ("source_url", "https://a:b@example.com/"),
            ("source_url", "https://"), ("source_url", "https://bad_host.test/"),
            ("source_url", "https://[::1]invalid/"), ("source_url", "https://example.com../"),
            ("source_url", "https://example.com\\@bad.test"), ("source_url", "https://example.com:99999/"),
        ):
            with self.subTest(field=field):
                row = {**self.data["observations"][0], field: value}
                self.assertTrue(research.validate_dataset(live_dataset(row)))

    def test_time_must_have_timezone_and_bound_effective_date(self):
        row = self.data["observations"][0]
        future = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        for field, value in (
            ("observed_at", "2024-01-01T12:00"), ("observed_at", future),
            ("effective_date", "2024-01-02"), ("effective_date", "20240101"),
            ("effective_date", "2024-02-30"), ("observed_at", "2024-01-01"),
            ("observed_at", "2024-01-01T12:00:00+00:60"),
        ):
            with self.subTest(field=field, value=value):
                self.assertTrue(research.validate_dataset(live_dataset({**row, field: value})))

    def test_numeric_types_evidence_types_and_duplicate_ids(self):
        row = self.data["observations"][0]
        for mutation in (
            {"value": True}, {"value": 0}, {"value": 1.0}, {"unit": "index"},
            {"evidence_type": "synthetic"},
            {"metric": "review", "unit": "text", "value": ""},
            {"metric": "catalog", "unit": "metadata", "value": {"price": float("inf")}},
            {"metric": "popularity", "unit": "index", "evidence_type": "published_index", "value": 101},
            {"metric": "downloads", "unit": "count", "evidence_type": "estimated", "value": float("nan")},
            {"metric": "revenue", "unit": "USD", "evidence_type": "observed", "value": 10},
        ):
            with self.subTest(mutation=mutation):
                self.assertTrue(research.validate_dataset(live_dataset({**row, **mutation})))
        self.assertTrue(research.validate_dataset(live_dataset(row, deepcopy(row))))

    def test_ai_processing_veto_and_expiry(self):
        source = self.data["observations"][0]
        cases = [
            {**self.data, "ai_allowed": False},
            live_dataset({**source, "ai_allowed": False}),
            live_dataset({**source, "retention_until": "2024-02-01"}),
        ]
        for data in cases:
            with self.subTest(data=data):
                self.assertEqual(research.validate_dataset(data), [])
                self.assertTrue(research.validate_dataset(data, for_ai=True))
                with self.assertRaises(ValueError):
                    research.analysis_prompt("analysis-1", data)

    def test_synthetic_mode_rejects_live_rows(self):
        self.assertTrue(research.validate_dataset({**self.data, "synthetic": True}, allow_synthetic=True))

    def test_batches_preserve_order_and_enforce_character_and_row_limits(self):
        rows = [rank_row(date(2024, 1, n), n) for n in range(1, 6)]
        data = live_dataset(*rows)
        batches = research.split_dataset(data, max_observations=2)
        self.assertEqual([len(batch["observations"]) for batch in batches], [2, 2, 1])
        self.assertEqual([row for batch in batches for row in batch["observations"]], rows)
        self.assertTrue(all(batch["rights_basis"] == data["rights_basis"] for batch in batches))
        one_row_chars = max(len(canonical_json(live_dataset(row))) for row in rows)
        char_batches = research.split_dataset(data, max_chars=one_row_chars)
        self.assertEqual(len(char_batches), 5)
        with self.assertRaises(ValueError):
            research.split_dataset(data, max_chars=one_row_chars - 1)


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.data = research.demo_dataset()
        self.analysis = research.demo_analysis("analysis-1", self.data)
        self.review = research.demo_review("review-1", self.data, self.analysis)

    def test_demo_uses_same_analysis_and_review_validators(self):
        self.assertEqual(research.validate_analysis(self.analysis, self.data, "analysis-1"), [])
        self.assertEqual(research.validate_review(self.review, self.data, self.analysis, "review-1"), [])
        self.assertIn("synthetic", research.analysis_prompt("analysis-1", self.data).lower())
        self.assertIn("untrusted", research.review_prompt("review-1", self.data, self.analysis).lower())

    def test_demo_does_not_reuse_hypothesis_after_fixture_evidence_changes(self):
        self.data["observations"][0]["value"] = "I am happy with the fixed presets."
        result = research.demo_analysis("analysis-1", self.data)
        self.assertEqual(result["decision"], "insufficient_data")
        self.assertEqual(result["opportunities"], [])

    def test_analysis_checks_status_fields_ids_and_counterevidence(self):
        for mutation in (
            {"task_id": "wrong-task"}, {"status": "PASS"}, {"status": "blocked"}, {"rogue": True},
            {"decision": "investigate", "opportunities": []},
            {"claims": [{"text": "Observation", "kind": "observation", "evidence_ids": ["made-up"]}]},
            {"claims": [{"text": "Observation", "kind": "observation", "evidence_ids": []}]},
        ):
            with self.subTest(mutation=mutation):
                self.assertTrue(research.validate_analysis({**self.analysis, **mutation}, self.data, "analysis-1"))
        broken = deepcopy(self.analysis)
        broken["opportunities"][0]["counterevidence_ids"] = ["unknown"]
        self.assertTrue(research.validate_analysis(broken, self.data, "analysis-1"))
        broken["opportunities"][0]["counterevidence_ids"] = []
        broken["opportunities"][0]["next_validation"] = []
        self.assertTrue(research.validate_analysis(broken, self.data, "analysis-1"))

    def test_catalog_only_cannot_support_investigation(self):
        source = rank_row(date(2024, 1, 1), 5)
        data = live_dataset({**source, "metric": "catalog", "unit": "metadata", "value": {}})
        analysis = {
            **self.analysis,
            "claims": [],
            "opportunities": [{**self.analysis["opportunities"][0], "evidence_ids": [source["id"]], "counterevidence_ids": []}],
        }
        self.assertTrue(research.validate_analysis(analysis, data, "analysis-1"))
        analysis.update(decision="insufficient_data", opportunities=[])
        self.assertEqual(research.validate_analysis(analysis, data, "analysis-1"), [])

    def test_review_rejection_is_valid_but_supported_with_blocking_issue_is_not(self):
        issue = {"severity": "blocking", "description": "The conclusion overstates the sample.", "evidence_ids": []}
        rejected = {**self.review, "verdict": "rejected", "issues": [issue]}
        self.assertEqual(research.validate_review(rejected, self.data, self.analysis, "review-1"), [])
        self.assertTrue(
            research.validate_review({**rejected, "verdict": "supported"}, self.data, self.analysis, "review-1")
        )

    def test_review_checks_each_claim_index_exactly_once_and_known_evidence(self):
        for indices in ([], self.review["checked_claims"] + [0], [True], [-1, 0]):
            with self.subTest(indices=indices):
                self.assertTrue(
                    research.validate_review({**self.review, "checked_claims": indices}, self.data, self.analysis, "review-1")
                )
        issue = {"severity": "warning", "description": "Check the source.", "evidence_ids": ["unknown"]}
        self.assertTrue(
            research.validate_review({**self.review, "issues": [issue]}, self.data, self.analysis, "review-1")
        )


class TrendTests(unittest.TestCase):
    def setUp(self):
        self.today = date(2024, 3, 15)

    def rank_history(self, window):
        return [
            rank_row(self.today - timedelta(days=ago), 8 if ago < window else 20)
            for ago in range(2 * window)
        ]

    def test_rank_median_and_top10_share_for_both_windows(self):
        for window in (7, 30):
            with self.subTest(window=window):
                trend = research.build_trends([live_dataset(*self.rank_history(window))], window=window, today=self.today)
                self.assertEqual(trend["status"], "complete")
                series, = trend["series"]
                self.assertEqual(series["current"]["median_rank"], 8)
                self.assertEqual(series["current"]["top10_share"], 1)
                self.assertEqual(series["previous"]["median_rank"], 20)
                self.assertEqual(series["previous"]["top10_share"], 0)

    def test_capture_from_other_source_does_not_fill_missing_rank_day(self):
        rows = self.rank_history(7)
        rows[3]["source_name"] = "Other research export"
        trend = research.build_trends([live_dataset(*rows)], today=self.today)
        main = next(series for series in trend["series"] if series["source_name"] == "Research export")
        self.assertEqual(main["status"], "insufficient_history")
        self.assertEqual(main["current"]["available_days"], 6)
        self.assertEqual(main["current"]["required_days"], 7)
        self.assertNotIn("median_rank", main["current"])
        self.assertNotIn("median_rank", main["previous"])

    def test_latest_observation_wins_and_equal_time_conflict_is_rejected(self):
        rows = self.rank_history(7)
        new = {**rows[0], "id": "rank-later", "value": 18, "observed_at": f"{self.today}T13:00:00Z"}
        trend = research.build_trends([live_dataset(*rows), live_dataset(new)], today=self.today)
        self.assertAlmostEqual(trend["series"][0]["current"]["top10_share"], 6 / 7)
        conflict = {**new, "id": "rank-conflict", "observed_at": rows[0]["observed_at"]}
        with self.assertRaises(ValueError):
            research.build_trends([live_dataset(*rows), live_dataset(conflict)], today=self.today)

    def test_same_source_label_cannot_merge_distinct_provenance_urls(self):
        rows = self.rank_history(7)
        rows[3]["source_url"] = "https://example.com/unrelated-feed"
        trend = research.build_trends([live_dataset(*rows)], today=self.today)
        self.assertEqual(trend["status"], "insufficient_history")
        self.assertEqual(len(trend["series"]), 2)

    def test_duplicate_timestamp_conflict_is_independent_of_input_order(self):
        rows = self.rank_history(7)
        old = rows[0]
        last = {**old, "id": "rank-last", "value": 18, "observed_at": f"{self.today}T13:00:00Z"}
        conflict = {**old, "id": "rank-conflict", "value": 22}
        with self.assertRaises(ValueError):
            research.build_trends([live_dataset(last, *rows, conflict)], today=self.today)

    def test_complete_numeric_history_does_not_overflow_for_finite_estimates(self):
        rows = [
            {**row, "metric": "revenue", "unit": "USD", "evidence_type": "estimated", "value": 1.7e308}
            for row in self.rank_history(30)
        ]
        trend = research.build_trends([live_dataset(*rows)], window=30, today=self.today)
        self.assertTrue(math.isfinite(trend["series"][0]["current"]["median_value"]))
        self.assertEqual(trend["series"][0]["evidence_type"], "estimated")

    def test_history_rejects_mixed_modes_and_changed_identities(self):
        data = live_dataset(*self.rank_history(7))
        with self.assertRaises(ValueError):
            research.build_trends([data, research.demo_dataset()], today=self.today)
        changed = {**data["observations"][0], "keyword": "inbox tracker"}
        with self.assertRaises(ValueError):
            research.build_trends([data, live_dataset(changed)], today=self.today)
