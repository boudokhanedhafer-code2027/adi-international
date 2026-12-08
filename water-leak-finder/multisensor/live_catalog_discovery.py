#!/usr/bin/env python3
"""Read-only live catalogue discovery for ADI WATER LEAK FINDER V8.13.

Discovery only: no downloads of raster assets, no pixel arithmetic, no GPS candidates.
"""
from __future__ import annotations

import json
import os
import sys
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


def fetch_json(url: str, method: str = "GET", payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(
        url, data=data, method=method,
        headers={"Accept": "application/geo+json, application/json",
                 "Content-Type": "application/json", "User-Agent": "ADI-V813-readonly-discovery/1.0"},
    )
    with urllib.request.urlopen(request, timeout=45) as response:
        return json.loads(response.read().decode("utf-8"))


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
                          "startTime": props.get("startTime") or props.get(" sceneDate"),
                          "processingLevel": props.get("processingLevel"),
                          "geometry": feature.get("geometry")})
        return {"source": "ASF DAAC NISAR", "status": "OK", "count": len(features), "items": items}
    except Exception as exc:
        return {"source": "ASF DAAC NISAR", "status": "ERROR", "count": 0,
                "error": f"{type(exc).__name__}: {exc}"}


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
        "decision": "DISCOVERY_ONLY_REQUIRES_PRODUCT_QA",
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
    return 0 if all(item["status"] == "OK" for item in results) else 1


if __name__ == "__main__":
    sys.exit(main())
