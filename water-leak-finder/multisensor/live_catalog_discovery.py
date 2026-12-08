#!/usr/bin/env python3
"""Read-only live catalogue discovery for ADI WATER LEAK FINDER V8.13.

Discovery only: no downloads of raster assets, no pixel arithmetic, no GPS candidates.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

STAC_URL = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
ASF_URL = "https://api.daac.asf.alaska.edu/services/search/param"
HAPI_URL = "https://vires.services/hapi/data"
BBOX = [-4.05, 5.35, -3.95, 5.45]
START = os.getenv("DISCOVERY_START", "2025-01-01T00:00:00Z")
STOP = os.getenv("DISCOVERY_STOP", datetime.now(timezone.utc).strftime("%Y-%m-%dT23:59:59Z"))
SWARM_START = os.getenv("SWARM_START", "2026-11-27T00:29:00Z")
SWARM_STOP = os.getenv("SWARM_STOP", "2026-11-27T00:59:00Z")


def fetch_json(url: str, method: str = "GET", payload: dict | None = None,
               attempts: int = 3) -> dict:
    """Fetch JSON with bounded retries for transient HTTP/network failures."""
    data = json.dumps(payload).encode() if payload is not None else None
    retryable_statuses = {408, 425, 429, 500, 502, 503, 504}
    last_error: Exception | None = None
    for attempt in range(attempts):
        request = urllib.request.Request(
            url, data=data, method=method,
            headers={"Accept": "application/geo+json, application/json",
                     "Content-Type": "application/json",
                     "User-Agent": "ADI-V813-readonly-discovery/1.1"},
        )
        try:
            with urllib.request.urlopen(request, timeout=45) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last_error = exc
            if exc.code not in retryable_statuses or attempt == attempts - 1:
                raise
            retry_after = exc.headers.get("Retry-After")
            try:
                delay = min(30.0, max(1.0, float(retry_after))) if retry_after else 2 ** (attempt + 1)
            except ValueError:
                delay = 2 ** (attempt + 1)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            last_error = exc
            if attempt == attempts - 1:
                raise
            delay = 2 ** (attempt + 1)
        print(f"  Temporary request failure (attempt {attempt + 1}/{attempts}); retrying in {delay:g}s")
        time.sleep(delay)
    raise RuntimeError(f"Request failed after {attempts} attempts: {last_error}")


def stac_search(collection: str) -> dict:
    query = {"collections": [collection], "bbox": BBOX,
             "datetime": f"{START}/{STOP}", "limit": 100}
    try:
        data = fetch_json(STAC_URL, "POST", query)
        features = data.get("features", [])
        return {"source": collection, "status": "OK", "count": len(features),
                "items": [{"id": x.get("id"), "datetime": x.get("properties", {}).get("datetime"),
                           "collection": x.get("collection"), "bbox": x.get("bbox")}
                          for x in features]}
    except Exception as exc:
        return {"source": collection, "status": "ERROR", "count": 0,
                "error": f"{type(exc).__name__}: {exc}"}


def nisar_search() -> dict:
    # ASF documents dataset=NISAR, intersectsWith WKT, UTC start/end, GeoJSON output.
    wkt = "polygon((-4.05 5.35, -3.95 5.35, -3.95 5.45, -4.05 5.45, -4.05 5.35))"
    params = urllib.parse.urlencode({
        "dataset": "NISAR", "intersectsWith": wkt, "start": START, "end": STOP,
        "output": "geojson", "maxResults": 100,
    })
    try:
        data = fetch_json(f"{ASF_URL}?{params}")
        features = data.get("features", []) if isinstance(data, dict) else []
        items = []
        for feature in features:
            props = feature.get("properties", {})
            items.append({"id": props.get("fileID") or props.get("granuleName"),
                          "startTime": props.get("startTime") or props.get("sceneDate"),
                          "processingLevel": props.get("processingLevel"),
                          "geometry": feature.get("geometry")})
        return {"source": "ASF DAAC NISAR", "status": "OK", "count": len(features), "items": items}
    except Exception as exc:
        # ASF may intermittently return HTTP 5xx. Keep the source visible as
        # unavailable, but do not discard successful results from other sensors.
        return {"source": "ASF DAAC NISAR", "status": "TEMPORARILY_UNAVAILABLE", "count": 0,
                "error": f"{type(exc).__name__}: {exc}",
                "note": "ASF catalogue did not respond after bounded retries; no conclusion about NISAR coverage."}


def swarm_check() -> dict:
    params = urllib.parse.urlencode({
        "dataset": "SW_OPER_MAGA_LR_1B",
        "parameters": "Timestamp,Latitude,Longitude,Radius,B_NEC,Flags_B",
        "start": SWARM_START, "stop": SWARM_STOP, "format": "json", "include": "header",
    })
    try:
        data = fetch_json(f"{HAPI_URL}?{params}")
        rows = data.get("data", []) if isinstance(data, dict) else []
        return {"source": "ESA VirES HAPI SW_OPER_MAGA_LR_1B", "status": "OK",
                "count": len(rows), "window": [SWARM_START, SWARM_STOP],
                "role": "regional_magnetic_context_only",
                "note": "Swarm observations are not a local buried-pipe or valve locator."}
    except Exception as exc:
        return {"source": "ESA VirES HAPI SW_OPER_MAGA_LR_1B", "status": "ERROR", "count": 0,
                "window": [SWARM_START, SWARM_STOP], "role": "regional_magnetic_context_only",
                "error": f"{type(exc).__name__}: {exc}"}


def main() -> int:
    results = [
        stac_search("sentinel-1-rtc"),
        nisar_search(),
        stac_search("sentinel-2-l2a"),
        stac_search("landsat-c2-l2"),
        swarm_check(),
    ]
    report = {
        "project": "ADI WATER LEAK FINDER V8.13",
        "mode": "READ_ONLY_CATALOG_DISCOVERY",
        "pilot_bbox_wgs84": BBOX,
        "acquisition_interval_utc": [START, STOP],
        "results": results,
        "eligible_sensor_count": 0,
        "preliminary_prospecting_enabled": False,
        "gps_candidates_enabled": False,
        "pixel_fusion_enabled": False,
        "decision": ("DISCOVERY_ONLY_DEGRADED_NISAR_UNAVAILABLE"
                     if any(x["status"] == "TEMPORARILY_UNAVAILABLE" for x in results)
                     else "DISCOVERY_ONLY_REQUIRES_PRODUCT_QA"),
        "unavailable_sources": [x["source"] for x in results
                                if x["status"] not in ("OK", "TEMPORARILY_UNAVAILABLE")],
        "temporarily_unavailable_sources": [x["source"] for x in results
                                             if x["status"] == "TEMPORARILY_UNAVAILABLE"],
        "limitations": [
            "Catalogue presence is not radiometric or geometric validation.",
            "Footprint overlap does not prove usable pixels or co-registration.",
            "Cross-sensor raw pixel arithmetic is prohibited.",
            "No leak, pipe, valve or buried-metal claim is made.",
            "No GPS suspect points are generated.",
        ],
    }
    with open("multisensor-discovery.json", "w", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
    for result in results:
        print(f"{result['source']}: {result['status']} ({result['count']} records)")
        if result.get("error"):
            print("  " + result["error"])
    print("GPS candidates: DISABLED; prospecting: NOT ENABLED BY CATALOGUE DISCOVERY")
    hard_failures = [x for x in results
                     if x["status"] not in ("OK", "TEMPORARILY_UNAVAILABLE")]
    if any(x["status"] == "TEMPORARILY_UNAVAILABLE" for x in results):
        print("WARNING: discovery completed with temporary source unavailability; see JSON report.")
    return 1 if hard_failures else 0


if __name__ == "__main__":
    sys.exit(main())
