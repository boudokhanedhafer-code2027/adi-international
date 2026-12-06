#!/usr/bin/env python3
"""V8.13 ASF OPERA RTC-S1 catalogue preflight for Abobo.

Catalogue-only: no imagery is downloaded or analysed here. Nested ASF
responses are flattened recursively and OPERA COG asset URLs are retained.
This script does not perform raster QA/coregistration or emit leak candidates.
"""
import json
import sys
from datetime import datetime, timezone
from itertools import combinations

import requests

API = "https://api.daac.asf.alaska.edu/services/search/param"
AOI_WKT = "polygon((-4.10 5.37, -3.95 5.37, -3.95 5.50, -4.10 5.50, -4.10 5.37))"
START = "2026-11-11T00:00:00Z"
END = "2026-11-24T23:59:59Z"
OUT_JSON = "v813-asf-opera-rtc-abobo-preflight.json"
OUT_GEOJSON = "v813-asf-opera-rtc-abobo-results.geojson"


def flatten_records(value):
    """Return record dictionaries from FeatureCollections or nested lists."""
    if isinstance(value, dict):
        if isinstance(value.get("features"), list):
            for child in value["features"]:
                yield from flatten_records(child)
        elif isinstance(value.get("results"), list):
            for child in value["results"]:
                yield from flatten_records(child)
        elif isinstance(value.get("data"), list):
            for child in value["data"]:
                yield from flatten_records(child)
        else:
            yield value
    elif isinstance(value, list):
        for child in value:
            yield from flatten_records(child)


def record_properties(item):
    if not isinstance(item, dict):
        return {}
    props = item.get("properties")
    return props if isinstance(props, dict) else item


def build_record(item):
    props = record_properties(item)
    opera = props.get("opera") if isinstance(props.get("opera"), dict) else {}
    additional_urls = opera.get("additionalUrls") or props.get("additionalUrls") or []
    if not isinstance(additional_urls, list):
        additional_urls = []
    urls = [u for u in additional_urls if isinstance(u, str)]
    assets = {
        "vv": next((u for u in urls if u.lower().endswith("_vv.tif")), None),
        "vh": next((u for u in urls if u.lower().endswith("_vh.tif")), None),
        "mask": next((u for u in urls if u.lower().endswith("_mask.tif")), None),
        "metadata_xml": next((u for u in urls if u.lower().endswith(".iso.xml")), None),
    }
    return {
        "name": (props.get("granuleName") or props.get("productName")
                 or props.get("fileName") or props.get("name") or ""),
        "start_time": props.get("startTime") or props.get("start_time")
                      or props.get("acquisitionDate") or props.get("date") or "",
        "stop_time": props.get("stopTime") or props.get("stop_time"),
        "platform": props.get("platform"),
        "flight_direction": props.get("flightDirection") or props.get("flight_direction"),
        "relative_orbit": props.get("relativeOrbit") or props.get("relative_orbit"),
        "polarization": props.get("polarization") or [],
        "processing_level": props.get("processingLevel") or props.get("processing_level"),
        "burst_id": opera.get("operaBurstID") or props.get("operaBurstID"),
        "absolute_orbit": props.get("absoluteOrbit"),
        "download_url": props.get("downloadUrl") or props.get("url"),
        "browse_urls": props.get("browse") if isinstance(props.get("browse"), list) else [],
        "assets": assets,
        "asset_url_count": len(urls),
        "footprint_wkt": props.get("stringFootprint"),
    }


report = {
    "version": "V8.13-ASF-OPERA-RTC-S1-catalogue-preflight",
    "created_utc": datetime.now(timezone.utc).isoformat(),
    "provider": "Alaska Satellite Facility (ASF) Search API",
    "dataset": "OPERA-S1",
    "processing_level": "RTC",
    "aoi_name": "Abobo pilot AOI",
    "aoi_wkt": AOI_WKT,
    "aoi_bbox_wgs84": [-4.10, 5.37, -3.95, 5.50],
    "date_window_utc": {"start": START, "end": END},
    "search_completed": False,
    "http_status": None,
    "result_count": 0,
    "results_by_acquisition_date": {},
    "results": [],
    "strict_metadata_pairs": [],
    "imagery_downloaded": False,
    "raster_opened": False,
    "radiometric_calibration_revalidated": False,
    "common_burst_pair_confirmed": False,
    "pixel_coregistration_performed": False,
    "gps_candidates_enabled": False,
    "decision": "ASF_OPERA_CATALOGUE_PREFLIGHT_NOT_COMPLETED",
}


def main():
    params = {
        "dataset": "OPERA-S1",
        "processingLevel": "RTC",
        "intersectsWith": AOI_WKT,
        "start": START,
        "end": END,
        "output": "json",
        "maxResults": 2000,
    }
    response = requests.get(
        API, params=params,
        headers={"User-Agent": "ADI-Water-Leak-Finder-V8.13-ASF-preflight/1.1"},
        timeout=120,
    )
    report["http_status"] = response.status_code
    response.raise_for_status()
    payload = response.json()
    records = [build_record(item) for item in flatten_records(payload)]
    report["search_completed"] = True
    report["result_count"] = len(records)

    counts = {}
    for rec in records:
        day = str(rec["start_time"])[:10] if rec["start_time"] else "DATE_UNKNOWN"
        counts[day] = counts.get(day, 0) + 1
    report["results_by_acquisition_date"] = dict(sorted(counts.items()))
    report["results"] = records

    # Metadata grouping only. This does not establish pixel alignment or QA.
    groups = {}
    for rec in records:
        pol = tuple(sorted(rec["polarization"])) if isinstance(rec["polarization"], list) else ()
        key = (rec["platform"], rec["flight_direction"], rec["relative_orbit"],
               rec["burst_id"], pol)
        if all(key[:4]) and pol:
            groups.setdefault(key, []).append(rec)
    pairs = []
    for key, members in groups.items():
        for left, right in combinations(sorted(members, key=lambda x: x["start_time"]), 2):
            pairs.append({
                "platform": key[0], "flight_direction": key[1],
                "relative_orbit": key[2], "burst_id": key[3],
                "polarization": list(key[4]),
                "acquisition_a": left["start_time"], "product_a": left["name"],
                "acquisition_b": right["start_time"], "product_b": right["name"],
                "vv_assets_present": bool(left["assets"]["vv"] and right["assets"]["vv"]),
                "vh_assets_present": bool(left["assets"]["vh"] and right["assets"]["vh"]),
                "metadata_pair_only": True,
                "raster_pair_validated": False,
            })
    report["strict_metadata_pairs"] = pairs
    report["decision"] = (
        "ASF_ITEMS_FOUND_METADATA_AND_ASSET_LINKS_EXTRACTED_RASTER_QA_REQUIRED"
        if records else
        "ASF_OPERA_RTC_NO_ITEMS_FOUND_FOR_ABOBO_WINDOW"
    )

    # A valid FeatureCollection: ASF response has WKT footprints, not GeoJSON
    # geometry objects. Keep WKT as a property; never fabricate coordinates.
    features = []
    for rec in records:
        features.append({
            "type": "Feature",
            "geometry": None,
            "properties": rec,
        })
    with open(OUT_GEOJSON, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": features},
                  f, ensure_ascii=False, indent=2)
    return 0


if __name__ == "__main__":
    code = 1
    try:
        code = main()
    except requests.RequestException as exc:
        report["decision"] = "ASF_SEARCH_PROVIDER_OR_NETWORK_ERROR"
        report["error_type"] = type(exc).__name__
    except Exception as exc:
        report["decision"] = "ASF_PREFLIGHT_RESPONSE_OR_PROCESSING_ERROR"
        report["error_type"] = type(exc).__name__
    finally:
        with open(OUT_JSON, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(code)
