#!/usr/bin/env python3
"""V8.13 ASF Sentinel-1 GRD catalogue-only preflight for Abobo.

Queries ASF's public metadata API for Sentinel-1 IW GRD High Resolution
products over the Abobo pilot AOI and the two target acquisition dates.
It does not download products, process rasters, calibrate, co-register,
or create/enable leak GPS candidates.
"""
import json
import os
import sys
from datetime import datetime, timezone

import requests

API = "https://api.daac.asf.alaska.edu/services/search/param"
AOI_WKT = "POLYGON((-4.10 5.37,-3.95 5.37,-3.95 5.50,-4.10 5.50,-4.10 5.37))"
START = "2026-11-11T00:00:00Z"
END = "2026-11-24T23:59:59Z"
TARGET_DAYS = {"2026-11-11", "2026-11-23"}
OUT = "v813-asf-grd-abobo-catalog-preflight.json"


def normalize_features(payload):
    if isinstance(payload, dict):
        if isinstance(payload.get("features"), list):
            return payload["features"]
        if isinstance(payload.get("results"), list):
            return payload["results"]
        if isinstance(payload.get("data"), list):
            return payload["data"]
    if isinstance(payload, list):
        return payload
    raise ValueError("ASF response did not contain a recognizable result list")


def compact_feature(item):
    props = item.get("properties", item) if isinstance(item, dict) else {}
    if not isinstance(props, dict):
        props = {}
    start_time = (props.get("startTime") or props.get("start_time")
                  or props.get("acquisitionDate") or props.get("date"))
    return {
        "granule_name": (props.get("fileName") or props.get("fileID")
                         or props.get("granuleName") or props.get("sceneName")
                         or props.get("productName") or props.get("name")),
        "start_time": start_time,
        "stop_time": props.get("stopTime") or props.get("stop_time"),
        "platform": props.get("platform") or props.get("missionName"),
        "beam_mode": props.get("beamMode") or props.get("beam_mode"),
        "processing_level": props.get("processingLevel") or props.get("processing_level"),
        "polarization": props.get("polarization"),
        "flight_direction": props.get("flightDirection") or props.get("flight_direction"),
        "relative_orbit": props.get("relativeOrbit") or props.get("relative_orbit"),
        "absolute_orbit": props.get("orbit") or props.get("absoluteOrbit"),
        "group_id": props.get("groupID") or props.get("groupId"),
        "download_url_present": bool(props.get("downloadUrl") or props.get("url")),
        "geometry": item.get("geometry") if isinstance(item, dict) else None,
    }


def main():
    report = {
        "version": "V8.13-ASF-Sentinel1-GRD-catalog-preflight-1.0",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "provider": "Alaska Satellite Facility (ASF) Search API",
        "dataset": "SENTINEL-1",
        "processing_level_filter": "GRD_HD",
        "beam_mode_filter": "IW",
        "polarization_filter": "VV+VH",
        "aoi_name": "Abobo pilot AOI, Abidjan, Côte d'Ivoire",
        "aoi_wkt": AOI_WKT,
        "date_window_utc": {"start": START, "end": END},
        "target_acquisition_days": sorted(TARGET_DAYS),
        "catalogue_search_completed": False,
        "http_status": None,
        "result_count": 0,
        "results_by_day": {},
        "target_day_matches": {},
        "results": [],
        "download_attempted": False,
        "raster_opened": False,
        "radiometric_calibration_validated": False,
        "coregistration_performed": False,
        "gps_candidates_enabled": False,
        "decision": "ASF_GRD_CATALOGUE_PREFLIGHT_NOT_COMPLETED",
        "limitations": [
            "Catalogue metadata presence does not prove raster download accessibility.",
            "GRD is not RTC; this preflight performs no terrain correction or radiometric calibration.",
            "No raster pixels are opened or compared; no leak diagnosis or GPS candidate is produced."
        ],
    }

    params = {
        "dataset": "SENTINEL-1",
        "processingLevel": "GRD_HD",
        "beamMode": "IW",
        "polarization": "VV+VH",
        "intersectsWith": AOI_WKT,
        "start": START,
        "end": END,
        "output": "geojson",
        "maxResults": 500,
    }
    response = requests.get(
        API, params=params,
        headers={"User-Agent": "ADI-Water-Leak-Finder-V8.13-ASF-GRD-preflight/1.0"},
        timeout=120,
    )
    report["http_status"] = response.status_code
    response.raise_for_status()
    features = normalize_features(response.json())
    rows = [compact_feature(item) for item in features]
    report["catalogue_search_completed"] = True
    report["result_count"] = len(rows)
    counts = {}
    matches = {day: [] for day in sorted(TARGET_DAYS)}
    for row in rows:
        day = str(row.get("start_time") or "")[:10] or "DATE_UNKNOWN"
        counts[day] = counts.get(day, 0) + 1
        if day in matches:
            matches[day].append({
                "granule_name": row["granule_name"],
                "start_time": row["start_time"],
                "platform": row["platform"],
                "flight_direction": row["flight_direction"],
                "relative_orbit": row["relative_orbit"],
                "polarization": row["polarization"],
                "processing_level": row["processing_level"],
            })
    report["results_by_day"] = dict(sorted(counts.items()))
    report["target_day_matches"] = matches
    report["results"] = rows

    found_days = [day for day, items in matches.items() if items]
    report["decision"] = (
        "ASF_GRD_TARGET_DATES_BOTH_FOUND_METADATA_ONLY_DOWNLOAD_PREFLIGHT_REQUIRED"
        if len(found_days) == 2 else
        "ASF_GRD_PARTIAL_TARGET_DATE_COVERAGE_METADATA_ONLY"
        if found_days else
        "ASF_GRD_NO_TARGET_DATE_ITEMS_FOUND_CHECK_SEARCH_FILTERS_OR_ALTERNATIVE_SOURCE"
    )
    return report


if __name__ == "__main__":
    try:
        result = main()
        with open(OUT, "w", encoding="utf-8") as handle:
            json.dump(result, handle, ensure_ascii=False, indent=2)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception as exc:
        failed = {
            "version": "V8.13-ASF-Sentinel1-GRD-catalog-preflight-1.0",
            "catalogue_search_completed": False,
            "download_attempted": False,
            "raster_opened": False,
            "radiometric_calibration_validated": False,
            "coregistration_performed": False,
            "gps_candidates_enabled": False,
            "decision": "ASF_GRD_CATALOGUE_PREFLIGHT_ERROR",
            "error_type": type(exc).__name__,
            "error": str(exc)[:1500],
        }
        with open(OUT, "w", encoding="utf-8") as handle:
            json.dump(failed, handle, ensure_ascii=False, indent=2)
        print(json.dumps(failed, ensure_ascii=False, indent=2))
        sys.exit(1)
