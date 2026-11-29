import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from pusula import catalog, research


class CatalogTests(unittest.TestCase):
    def response(self, rows):
        return io.BytesIO(json.dumps({"resultCount": len(rows), "results": rows}).encode())

    def test_catalog_requests_us_and_deduplicates_without_assigning_rank(self):
        requests = []

        def open_search(request, timeout):
            requests.append((urlsplit(request.full_url), timeout))
            return self.response([{
                "trackId": 123, "trackName": "A Catalog App", "bundleId": "example.catalog",
                "trackViewUrl": "https://apps.apple.com/us/app/example/id123",
                "primaryGenreName": "Productivity", "supportedDevices": ["iPhone16-iPhone16"],
                "averageUserRating": 4.5, "userRatingCount": 13, "price": 0, "currency": "USD",
            }])

        with patch("pusula.catalog.urlopen", open_search), patch("pusula.catalog.sleep") as pace:
            data = catalog.collect_catalog(["focus & rest", "timers"], limit=13, timeout=4)
        self.assertEqual(research.validate_dataset(data), [])
        self.assertFalse(data["ai_allowed"])
        self.assertTrue(research.validate_dataset(data, for_ai=True))
        row, = data["observations"]
        self.assertEqual(row["metric"], "catalog")
        self.assertNotIn("rank", row["value"])
        self.assertNotIn("keyword_rank", row["value"])
        self.assertEqual(row["source_url"], "https://apps.apple.com/us/app/example/id123")
        self.assertEqual(len(requests), 2)
        for (url, timeout), term in zip(requests, ("focus & rest", "timers"), strict=True):
            self.assertEqual((url.scheme, url.netloc, url.path, timeout), ("https", "itunes.apple.com", "/search", 4))
            self.assertEqual(
                parse_qs(url.query),
                {"term": [term], "country": ["US"], "media": ["software"], "entity": ["software"],
                 "lang": ["en_us"], "limit": ["13"]},
            )
        self.assertEqual(pace.call_count, 1)
        self.assertGreaterEqual(pace.call_args.args[0], 3)

    def test_collect_validates_terms_limits_and_api_failures(self):
        for terms, limit in (([], 20), (["app"] * 11, 20), ([" "], 20), (["app"], 0), (["app"], True)):
            with self.subTest(terms=terms, limit=limit), self.assertRaises(ValueError):
                catalog.collect_catalog(terms, limit=limit)
        for error in (URLError("offline"), HTTPError("https://itunes.apple.com/", 503, "unavailable", {}, None)):
            with self.subTest(error=error), patch("pusula.catalog.urlopen", side_effect=error):
                with self.assertRaisesRegex(ValueError, "Apple"):
                    catalog.collect_catalog(["app"])

    def test_rejects_unusable_json_empty_results_or_oversize_body(self):
        for body in (
            b"not JSON", b'{"resultCount":2,"results":[{}]}', b'{"resultCount":0,"results":[]}',
            b'{"resultCount":1,"results":[null]}',
        ):
            with self.subTest(body=body), patch("pusula.catalog.urlopen", return_value=io.BytesIO(body)):
                with self.assertRaises(ValueError):
                    catalog.collect_catalog(["app"])
        with patch("pusula.catalog.MAX_RESPONSE_BYTES", 12), patch(
            "pusula.catalog.urlopen", return_value=self.response([{"trackId": 1, "trackName": "App"}])
        ):
            with self.assertRaisesRegex(ValueError, "exceeds"):
                catalog.collect_catalog(["app"])

    def test_catalog_observation_ids_distinguish_repeated_captures(self):
        rows = [
            {"trackId": 123, "trackName": "iPhone App", "supportedDevices": ["iPhone16-iPhone16"]},
            {"trackId": 456, "trackName": "iPad App", "supportedDevices": ["iPadPro-iPadPro"]},
        ]
        with patch("pusula.catalog.urlopen", side_effect=lambda *_, **__: self.response(rows)):
            first = catalog.collect_catalog(["one"], allow_ai=True)
            second = catalog.collect_catalog(["two"])
        self.assertEqual(research.validate_dataset(first, for_ai=True), [])
        self.assertEqual([row["app_id"] for row in first["observations"]], ["123"])
        self.assertNotEqual(first["observations"][0]["id"], second["observations"][0]["id"])
        self.assertEqual(research.build_trends([first, second])["status"], "insufficient_history")

    def test_save_is_content_addressed_and_preserves_ai_veto(self):
        data = {**research.demo_dataset(), "ai_allowed": False}
        with tempfile.TemporaryDirectory() as root:
            path = catalog.save_dataset(Path(root), data)
            self.assertEqual(path.parent, Path(root) / "datasets")
            self.assertRegex(path.name, r"^[a-f0-9]{64}\.json$")
            self.assertEqual(json.loads(path.read_text()), data)
            self.assertEqual(catalog.save_dataset(Path(root), data), path)
            with self.assertRaises(ValueError):
                catalog.save_dataset(root, {**data, "market": "GB"})
