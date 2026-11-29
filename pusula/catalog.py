"""Apple iTunes Search API metadata collection and local dataset storage."""

import math
from datetime import datetime, timezone
from http.client import HTTPException
from pathlib import Path
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from .io import MAX_JSON_BYTES, digest, parse_json, within, write_json
from .research import SCOPE, valid_source_url, validate_dataset

SEARCH_URL = "https://itunes.apple.com/search"
MAX_RESPONSE_BYTES = 8_000_000

_METADATA_FIELDS = (
    "bundleId", "artistName", "primaryGenreName", "version", "price", "currency",
    "averageUserRating", "userRatingCount", "minimumOsVersion",
)


def _fetch_results(url, timeout):
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "Pusula-Workbench/0.1"})
    try:
        with urlopen(request, timeout=timeout) as response:
            content = response.read(MAX_RESPONSE_BYTES + 1)
    except HTTPError as error:
        error.close()
        raise ValueError(f"Apple catalog request returned HTTP {error.code}") from error
    except (URLError, OSError, HTTPException) as error:
        raise ValueError("Apple catalog request failed (network or timeout)") from error
    if len(content) > MAX_RESPONSE_BYTES:
        raise ValueError(f"Apple catalog response exceeds {MAX_RESPONSE_BYTES} bytes")
    try:
        payload = parse_json(content)
    except (ValueError, RecursionError) as error:
        raise ValueError("Apple catalog response is invalid JSON") from error
    if (
        not isinstance(payload, dict) or not isinstance(payload.get("results"), list)
        or type(payload.get("resultCount")) is not int or payload["resultCount"] != len(payload["results"])
    ):
        raise ValueError("Apple catalog response is missing a valid results list and result count")
    return payload["results"]


def _listing_url(value, fallback):
    if valid_source_url(value) and urlsplit(value).hostname in {"apps.apple.com", "itunes.apple.com"}:
        return value
    return fallback


def collect_catalog(terms, *, limit=20, timeout=20, allow_ai=False):
    """Collect software metadata for U.S. search terms without preserving result order."""
    if not isinstance(terms, (list, tuple)) or not 1 <= len(terms) <= 10:
        raise ValueError("Provide between 1 and 10 Apple catalog search terms")
    if any(
        not isinstance(term, str) or not term.strip() or len(term) > 150 or not term.isprintable()
        for term in terms
    ):
        raise ValueError("Catalog terms must be nonempty printable text of at most 150 characters")
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("Apple catalog limit must be an integer from 1 to 200")
    if type(timeout) not in (float, int) or not 0 < timeout <= 300 or not math.isfinite(timeout):
        raise ValueError("Apple catalog timeout must be a positive number of seconds up to 300")
    if type(allow_ai) is not bool:
        raise ValueError("allow_ai must be a boolean")
    observations = {}
    for index, term in enumerate(dict.fromkeys(term.strip() for term in terms)):
        if index:
            sleep(3)
        query = urlencode({
            "term": term, "country": "US", "media": "software", "entity": "software",
            "lang": "en_us", "limit": limit,
        })
        url = f"{SEARCH_URL}?{query}"
        results = _fetch_results(url, timeout)
        if len(results) > limit:
            raise ValueError("Apple catalog returned more results than the requested limit")
        captured_at = datetime.now(timezone.utc)
        for item in results:
            if (
                not isinstance(item, dict) or type(item.get("trackId")) is not int
                or item["trackId"] < 1 or not isinstance(item.get("trackName"), str)
                or not item["trackName"].strip()
            ):
                raise ValueError("Apple catalog result is missing a valid app ID or name")
            devices = item.get("supportedDevices")
            if devices is not None and (
                not isinstance(devices, list) or not all(isinstance(device, str) for device in devices)
            ):
                raise ValueError("Apple catalog result contains an invalid supported devices list")
            if devices and not any(device.startswith("iPhone") for device in devices):
                continue
            app_id = item["trackId"]
            if app_id in observations:
                terms_seen = observations[app_id]["value"]["catalog_search_terms"]
                if term not in terms_seen:
                    terms_seen.append(term)
                continue
            metadata = {key: item[key] for key in _METADATA_FIELDS if key in item}
            metadata["catalog_search_terms"] = [term]
            observations[app_id] = {
                "app_id": str(app_id), "app_name": item["trackName"],
                "metric": "catalog", "unit": "metadata", "value": metadata, "evidence_type": "observed",
                "source_name": "Apple iTunes Search API", "source_url": _listing_url(item.get("trackViewUrl"), url),
                "observed_at": captured_at.isoformat(), "effective_date": captured_at.date().isoformat(),
            }
    if not observations:
        raise ValueError("Apple catalog returned no usable iPhone results for the supplied terms")
    data = {
        "schema_version": 1, **SCOPE, "synthetic": False, "ai_allowed": allow_ai,
        "rights_basis": (
            "Apple iTunes Search API public listing metadata. AI processing explicitly opted in by the operator."
            if allow_ai else "Apple iTunes Search API public listing metadata. AI processing disabled by default."
        ),
        "observations": [
            {**row, "id": f"apple-catalog-{digest(row)}"}
            for _, row in sorted(observations.items())
        ],
    }
    errors = validate_dataset(data)
    if errors:
        raise ValueError("Invalid Apple catalog data: " + "; ".join(errors[:8]))
    return data


def save_dataset(workspace, data):
    """Validate and atomically store a content-addressed local dataset."""
    errors = validate_dataset(data, allow_synthetic=True)
    if errors:
        raise ValueError("; ".join(errors[:8]))
    workspace = Path(workspace)
    path = within(workspace, workspace / "datasets" / f"{digest(data)}.json")
    write_json(path, data, max_bytes=MAX_JSON_BYTES)
    return path
