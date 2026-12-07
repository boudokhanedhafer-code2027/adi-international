#!/usr/bin/env python3
"""V8.13 ASF OPERA RTC-S1 catalogue-only preflight for Abobo.

Searches ASF metadata for RTC burst products intersecting the pilot AOI.
It does not download imagery, perform raster analysis, coregister pixels,
or enable/emit leak GPS candidates.
"""
import json
import sys
from datetime import datetime, timezone

import requests

API = "https://api.daac.asf.alaska.edu/services/search/param"
AOI_WKT = "polygon((-4.10 5.37, -3.95 5.37, -3.95 5.50, -4.10 5.50, -4.10 5.37))"
START = "2026-11-11T00:00:00Z"
END = "2026-11-24T23:59:59Z"
OUT_JSON = "v813-asf-opera-rtc-abobo-preflight.json"
OUT_GEOJSON = "v813-asf-opera-rtc-abobo-results.geojson"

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
        API,
        params=params,
        headers={"User-Agent": "ADI-Water-Leak-Finder-V8.13-ASF-preflight/1.0"},
        timeout=120,
    )
    report["http_status"] = response.status_code
    response.raise_for_status()
    payload = response.json()

    if isinstance(payload, dict):
        features = payload.get("features")
        if features is None:
            features = payload.get("results", payload.get("data", []))
    elif isinstance(payload, list):
        # ASF Search API may return a list of result pages/batches.
        features = []
        for batch in payload:
            if isinstance(batch, list):
                features.extend(batch)
            else:
                features.append(batch)
    else:
        features = []

    if not isinstance(features, list):
        raise ValueError("ASF response did not contain a recognizable result list")

    report["search_completed"] = True
    report["result_count"] = len(features)
    counts = {}
    compact = []
    for item in features:
        props = item.get("properties", item) if isinstance(item, dict) else {}
        opera = props.get("opera", {}) if isinstance(props, dict) else {}
        name = (
            props.get("fileName") or props.get("fileID") or
            props.get("granuleName") or props.get("sceneName") or
            props.get("productName") or props.get("name") or ""
        )
        start_time = (
            props.get("startTime") or props.get("start_time") or
            props.get("acquisitionDate") or props.get("date") or ""
        )
        day = str(start_time)[:10] if start_time else "DATE_UNKNOWN"
        counts[day] = counts.get(day, 0) + 1
        compact.append({
            "name": name,
            "start_time": start_time,
            "stop_time": props.get("stopTime") or props.get("stop_time"),
            "platform": props.get("platform") or props.get("missionName"),
            "flight_direction": props.get("flightDirection") or props.get("flight_direction"),
            "relative_orbit": props.get("relativeOrbit") or props.get("relative_orbit"),
            "polarization": props.get("polarization"),
            "burst_id": opera.get("operaBurstID"),
            "group_id": props.get("groupID"),
            "processing_level": props.get("processingLevel") or props.get("processing_level") or props.get("dataset"),
            "url": props.get("downloadUrl") or props.get("url"),
            "vv_url": next((u for u in opera.get("additionalUrls", []) if str(u).endswith("_VV.tif")), None),
            "vh_url": next((u for u in opera.get("additionalUrls", []) if str(u).endswith("_VH.tif")), None),
            "mask_url": next((u for u in opera.get("additionalUrls", []) if str(u).endswith("_mask.tif")), None),
            "geometry": item.get("geometry") if isinstance(item, dict) else None,
        })

    report["results_by_acquisition_date"] = dict(sorted(counts.items()))
    report["results"] = compact
    groups = {}
    for row in compact:
        key = (row.get("burst_id"), row.get("platform"), row.get("flight_direction"),
               row.get("relative_orbit"), tuple(row.get("polarization") or []))
        if all(key[:4]):
            groups.setdefault("|".join(map(str, key)), []).append(row)
    report["repeat_burst_groups"] = [
        {"group_key": key, "count": len(rows),
         "acquisitions": [{"name": r["name"], "start_time": r["start_time"]} for r in rows]}
        for key, rows in groups.items() if len(rows) >= 2
    ]
    report["decision"] = (
        "ASF_OPERA_RTC_ITEMS_FOUND_METADATA_ONLY_NEXT_STEP_DOWNLOAD_AND_RASTER_QA"
        if compact else
        "ASF_OPERA_RTC_NO_ITEMS_FOUND_FOR_ABOBO_WINDOW_CHECK_STANDARD_SENTINEL1_GRD_ALTERNATIVE"
    )

    with open(OUT_GEOJSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    return 0

if __name__ == "__main__":
    code = 1
    try:
        code = main()
    except requests.RequestException as exc:
        report["decision"] = "ASF_SEARCH_PROVIDER_OR_NETWORK_ERROR"
        report["error_type"] = type(exc).__name__
        code = 1
    except Exception as exc:
        report["decision"] = "ASF_PREFLIGHT_RESPONSE_OR_PROCESSING_ERROR"
        report["error_type"] = type(exc).__name__
        code = 1
    finally:
        with open(OUT_JSON, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(code)
