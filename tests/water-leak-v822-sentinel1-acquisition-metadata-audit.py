#!/usr/bin/env python3
"""V8.22 read-only Sentinel-1 RTC acquisition metadata audit for Abobo.

Queries Microsoft Planetary Computer STAC for the two explicitly recorded
Sentinel-1 acquisition dates and compares full product IDs where available.
No raster bytes are downloaded, no pixels are read, no resampling or GPS
candidate generation occurs. Metadata presence is not scientific validation.
"""
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
COLLECTION = "sentinel-1-rtc"
BBOX = [-4.10, 5.37, -3.95, 5.50]
TARGETS = [
    {
        "label": "A",
        "date": "2026-11-11",
        "expected_product_id": "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_A9A2",
    },
    {
        "label": "B",
        "date": "2026-11-23",
        "expected_product_id": "S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A_6463",
    },
]
OUT = Path("v822-sentinel1-acquisition-metadata-audit.json")
TIMEOUT = (20, 120)


def compact_item(item):
    props = item.get("properties") or {}
    assets = item.get("assets") or {}
    platform = props.get("platform") or props.get("constellation")
    polarizations = props.get("sar:polarizations") or []
    return {
        "id": item.get("id"),
        "datetime": props.get("datetime"),
        "start_datetime": props.get("start_datetime"),
        "end_datetime": props.get("end_datetime"),
        "platform": platform,
        "constellation": props.get("constellation"),
        "orbit_state": props.get("sat:orbit_state"),
        "relative_orbit": props.get("sat:relative_orbit") or props.get("sat:relative_orbit_number"),
        "absolute_orbit": props.get("sat:absolute_orbit"),
        "instrument_mode": props.get("sar:instrument_mode"),
        "product_type": props.get("sar:product_type"),
        "polarizations": sorted(polarizations) if isinstance(polarizations, list) else polarizations,
        "resolution_range": props.get("sar:resolution_range"),
        "resolution_azimuth": props.get("sar:resolution_azimuth"),
        "incidence_angle": props.get("sar:incidence_angle"),
        "processing:software": props.get("processing:software"),
        "proj:code": props.get("proj:code"),
        "proj:epsg": props.get("proj:epsg"),
        "proj:shape": props.get("proj:shape"),
        "proj:transform": props.get("proj:transform"),
        "geometry_present": bool(item.get("geometry")),
        "bbox": item.get("bbox"),
        "asset_keys": sorted(assets.keys()),
        "vv_asset_present": "vv" in assets,
        "vh_asset_present": "vh" in assets,
        "vv_asset_type": (assets.get("vv") or {}).get("type"),
        "vh_asset_type": (assets.get("vh") or {}).get("type"),
        "vv_asset_href_present": bool((assets.get("vv") or {}).get("href")),
        "vh_asset_href_present": bool((assets.get("vh") or {}).get("href")),
        "self_link_present": any(x.get("rel") == "self" for x in item.get("links", [])),
    }


def search_target(target):
    day = target["date"]
    body = {
        "collections": [COLLECTION],
        "bbox": BBOX,
        "datetime": f"{day}T00:00:00Z/{day}T23:59:59Z",
        "limit": 100,
        "sortby": [{"field": "properties.datetime", "direction": "asc"}],
    }
    response = requests.post(
        STAC,
        json=body,
        headers={"User-Agent": "ADI-Water-Leak-Finder-V8.22-read-only-metadata-audit/1.0"},
        timeout=TIMEOUT,
    )
    result = {
        "label": target["label"],
        "target_date_utc": day,
        "expected_product_id": target["expected_product_id"],
        "http_status": response.status_code,
        "query_bbox_epsg4326": BBOX,
        "collection": COLLECTION,
        "items": [],
        "exact_product_id_match": False,
        "same_date_items_found": False,
        "query_error": None,
    }
    response.raise_for_status()
    payload = response.json()
    features = payload.get("features") or []
    rows = [compact_item(x) for x in features]
    result["items"] = rows
    result["same_date_items_found"] = bool(rows)
    # RTC item IDs replace the source GRD checksum suffix with "_rtc".
    # Compare the stable acquisition identity prefix (platform, mode, product,
    # polarization mode, start/stop timestamps, absolute orbit, datatake ID)
    # and independently confirm matching metadata fields.
    expected_parts = target["expected_product_id"].split("_")
    expected_identity = "_".join(expected_parts[:8]) if len(expected_parts) >= 8 else ""
    identity_matches = []
    for row in rows:
        item_parts = (row.get("id") or "").split("_")
        item_identity = "_".join(item_parts[:8]) if len(item_parts) >= 8 else ""
        metadata_identity_ok = (
            row.get("datetime", "").startswith(target["date"])
            and row.get("platform") == "sentinel-1c"
            and row.get("orbit_state") == "descending"
            and row.get("relative_orbit") == 37
            and row.get("instrument_mode") == "IW"
            and row.get("product_type") == "GRD"
            and set(row.get("polarizations") or []) == {"VV", "VH"}
        )
        if expected_identity and item_identity == expected_identity and metadata_identity_ok:
            identity_matches.append(row.get("id"))
    result["acquisition_identity_match"] = bool(identity_matches)
    result["matching_rtc_item_ids"] = identity_matches
    result["exact_product_id_match"] = any(
        (x.get("id") or "").casefold() == target["expected_product_id"].casefold()
        for x in rows
    )
    result["number_of_items"] = len(rows)
    result["context_links"] = {
        "next_link_present": any(x.get("rel") == "next" for x in payload.get("links", [])),
        "returned_context": payload.get("context"),
    }
    return result


def main():
    report = {
        "version": "V8.22-sentinel1-acquisition-metadata-audit-1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "READ_ONLY_STAC_ACQUISITION_METADATA_QUERY",
        "provider": "Microsoft Planetary Computer STAC",
        "collection": COLLECTION,
        "area": "Abobo pilot AOI, Abidjan, Côte d'Ivoire",
        "target_acquisitions": [],
        "source_rasters_modified": False,
        "raster_bytes_downloaded": False,
        "raster_pixels_read": False,
        "radiometric_calibration_validated": False,
        "geometric_coregistration_validated": False,
        "common_pixel_overlap_validated": False,
        "resampling": "NONE",
        "gps_candidates_enabled": False,
        "leak_diagnosis_enabled": False,
        "production_deployment": False,
        "main_branch_modified": False,
        "adi_international_commerce_modified": False,
        "decision": "STAC_METADATA_AUDIT_NOT_COMPLETED",
        "limitations": [
            "STAC metadata can confirm catalogued product metadata, not the correctness of radiometric calibration.",
            "A footprint intersection does not establish common valid pixels or sub-pixel geometric co-registration.",
            "Asset href presence does not prove that raster access or download will succeed.",
            "No raster is downloaded or opened; no calibration, pixel comparison, leak diagnosis, or GPS candidate is produced.",
            "The CalVal scene-ID catalog is not an exhaustive inventory of all Sentinel-1 RTC acquisitions."
        ],
    }
    for target in TARGETS:
        try:
            report["target_acquisitions"].append(search_target(target))
        except Exception as exc:
            report["target_acquisitions"].append({
                "label": target["label"],
                "target_date_utc": target["date"],
                "expected_product_id": target["expected_product_id"],
                "query_error": f"{type(exc).__name__}: {str(exc)[:1200]}",
                "same_date_items_found": False,
                "exact_product_id_match": False,
                "items": [],
            })
    successful_queries = sum(x.get("http_status") == 200 for x in report["target_acquisitions"])
    exact_matches = sum(bool(x.get("exact_product_id_match")) for x in report["target_acquisitions"])
    identity_matches = sum(bool(x.get("acquisition_identity_match")) for x in report["target_acquisitions"])
    date_hits = sum(bool(x.get("same_date_items_found")) for x in report["target_acquisitions"])
    report["summary"] = {
        "target_queries": len(TARGETS),
        "successful_http_queries": successful_queries,
        "target_dates_with_items": date_hits,
        "exact_product_id_matches": exact_matches,
        "acquisition_identity_matches": identity_matches,
        "all_target_queries_completed": successful_queries == len(TARGETS),
        "scene_specific_scientific_validation_certified": False,
    }
    if successful_queries != len(TARGETS):
        report["decision"] = "STAC_QUERY_INCOMPLETE_REVIEW_REQUIRED"
    elif identity_matches == len(TARGETS):
        report["decision"] = "BOTH_TARGET_ACQUISITIONS_IDENTIFIED_METADATA_ONLY_RASTER_QA_REQUIRED"
    elif exact_matches == len(TARGETS):
        report["decision"] = "BOTH_EXACT_PRODUCTS_FOUND_METADATA_ONLY_RASTER_QA_REQUIRED"
    elif date_hits:
        report["decision"] = "DATE_LEVEL_ITEMS_FOUND_EXACT_PRODUCT_ID_NOT_CONFIRMED_REVIEW_REQUIRED"
    else:
        report["decision"] = "NO_TARGET_DATE_ITEMS_FOUND_IN_QUERY_REVIEW_FILTERS_OR_ALTERNATIVE_CATALOG"
    canonical = json.dumps(report, sort_keys=True, ensure_ascii=False).encode("utf-8")
    report["report_sha256_before_hash_field"] = hashlib.sha256(canonical).hexdigest()
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"decision": report["decision"], "summary": report["summary"],
                      "targets": [{"label": x.get("label"), "http_status": x.get("http_status"),
                                   "same_date_items_found": x.get("same_date_items_found"),
                                   "exact_product_id_match": x.get("exact_product_id_match"),
                                   "acquisition_identity_match": x.get("acquisition_identity_match"),
                                   "matching_rtc_item_ids": x.get("matching_rtc_item_ids"),
                                   "query_error": x.get("query_error")} for x in report["target_acquisitions"]],
                      "report_sha256_before_hash_field": report["report_sha256_before_hash_field"]},
                     indent=2, ensure_ascii=False))
    return 0 if successful_queries == len(TARGETS) else 2


if __name__ == "__main__":
    raise SystemExit(main())
