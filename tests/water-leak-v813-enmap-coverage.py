#!/usr/bin/env python3
"""Read-only EnMAP L2A STAC coverage check for the ADI Abobo pilot AOI.

This checks catalogue footprints only. It does not download imagery, create map
markers, infer leaks, or modify any dashboard data.
"""
import json
import os
import sys
from datetime import datetime, timezone
from urllib.parse import urljoin

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

STAC_ROOT = "https://geoservice.dlr.de/eoc/ogc/stac/v1"
COLLECTION = "ENMAP_HSI_L2A"
# Same project AOI bounding box already used by the Water Leak Finder Sentinel-1
# tests. It is an approximate regional search envelope, not a parcel boundary.
BBOX = [-4.10, 5.37, -3.95, 5.50]
START = "2019-01-01T00:00:00Z"
END = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
OUT = "v813-enmap-abobo-coverage.json"


def geom_bounds(geometry):
    coords = geometry.get("coordinates", []) if geometry else []
    xs, ys = [], []

    def walk(value):
        if isinstance(value, (list, tuple)) and value:
            if len(value) >= 2 and all(isinstance(x, (int, float)) for x in value[:2]):
                xs.append(float(value[0]))
                ys.append(float(value[1]))
            else:
                for child in value:
                    walk(child)

    walk(coords)
    if not xs:
        return None
    return [min(xs), min(ys), max(xs), max(ys)]


def intersects(a, b):
    return not (a[2] < b[0] or a[0] > b[2] or a[3] < b[1] or a[1] > b[3])


def main():
    session = requests.Session()
    session.headers.update({
        "Accept": "application/geo+json, application/json",
        "Content-Type": "application/json",
        "User-Agent": "ADI-Water-Leak-Finder-V8.13-coverage-audit/1.0",
    })
    retry = Retry(
        total=4, connect=3, read=3, status=3, backoff_factor=1.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET", "POST"]),
        raise_on_status=False,
    )
    session.mount("https://", HTTPAdapter(max_retries=retry))
    payload = {
        "collections": [COLLECTION],
        "bbox": BBOX,
        "datetime": f"{START}/{END}",
        "limit": 100,
    }
    url = f"{STAC_ROOT}/search"
    features = []
    pages = 0
    next_request = None
    result_endpoint = url
    try:
        while url and pages < 10:
            pages += 1
            if next_request:
                method = next_request.get("method", "GET").upper()
                body = next_request.get("body")
                response = session.request(method, url, json=body if method == "POST" else None, timeout=60)
                response.raise_for_status()
                page = response.json()
            else:
                try:
                    response = session.post(url, json=payload, timeout=60)
                    response.raise_for_status()
                    page = response.json()
                except requests.RequestException as primary_error:
                    # OGC API Features fallback if the STAC /search route is unavailable.
                    fallback_url = f"{STAC_ROOT}/collections/{COLLECTION}/items"
                    params = {
                        "bbox": ",".join(str(x) for x in BBOX),
                        "datetime": f"{START}/{END}",
                        "limit": 100,
                    }
                    response = session.get(fallback_url, params=params, timeout=60)
                    response.raise_for_status()
                    page = response.json()
                    result_endpoint = fallback_url
            features.extend(page.get("features", []))
            next_link = next((x for x in page.get("links", []) if x.get("rel") == "next"), None)
            if next_link:
                url = urljoin(url, next_link.get("href", ""))
                next_request = next_link
            else:
                url = None
                next_request = None

        items = []
        for feature in features:
            bounds = geom_bounds(feature.get("geometry"))
            if bounds and intersects(bounds, BBOX):
                props = feature.get("properties", {})
                assets = feature.get("assets", {})
                items.append({
                    "id": feature.get("id"),
                    "datetime": props.get("datetime") or props.get("start_datetime"),
                    "cloud_cover_percent": props.get("eo:cloud_cover"),
                    "platform": props.get("platform"),
                    "processing_level": props.get("processing:level") or props.get("product:type"),
                    "footprint_bounds_wgs84": bounds,
                    "assets_available": sorted(assets.keys()),
                    "collection": feature.get("collection", COLLECTION),
                })

        result = {
            "project": "ADI WATER LEAK FINDER",
            "module": "V8.13 hyperspectral catalogue coverage",
            "source": result_endpoint,
            "collection": COLLECTION,
            "aoi_bbox_wgs84": BBOX,
            "aoi_note": "Approximate Abobo regional search envelope; not a cadastral boundary.",
            "date_range_utc": [START, END],
            "pages_read": pages,
            "catalogue_features_returned": len(features),
            "intersecting_scenes": len(items),
            "status": "SCENES_FOUND_REQUIRES_QUALITY_REVIEW" if items else "NO_INTERSECTING_SCENE_IN_QUERY",
            "scenes": items,
            "limits": [
                "Footprint overlap only; no raster pixels were downloaded or analyzed.",
                "No cloud/quality acceptance decision was made.",
                "No leak, pipe, valve, or GPS candidate was generated.",
                "No dashboard or production deployment was changed."
            ],
        }
    except Exception as exc:
        result = {
            "project": "ADI WATER LEAK FINDER",
            "module": "V8.13 hyperspectral catalogue coverage",
            "source": STAC_ROOT,
            "collection": COLLECTION,
            "aoi_bbox_wgs84": BBOX,
            "status": "CATALOG_QUERY_ERROR",
            "error": f"{type(exc).__name__}: {exc}",
            "pages_read": pages,
            "catalogue_features_returned": len(features),
            "scenes": [],
            "limits": ["A query error is not evidence that no scenes exist."],
        }

    with open(OUT, "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    # Keep the Actions run green for an honest zero-result or catalog outage;
    # the JSON status is the scientific outcome, not the CI exit code.
    return 0


if __name__ == "__main__":
    sys.exit(main())
