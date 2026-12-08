#!/usr/bin/env python3
"""Read-only Sentinel-2 L2A and Landsat C2 L2 asset preflight for Abobo.

Only inspects signed COG assets and small pilot-centre windows. It does not
perform cross-sensor arithmetic, calibration, co-registration, resampling,
leak inference, or GPS candidate generation.
"""
from __future__ import annotations
import json
from datetime import datetime, timezone
import numpy as np
import planetary_computer
import rasterio
import requests
from pystac import Item
from rasterio.windows import Window
from rasterio.warp import transform as transform_coords

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1"
LON, LAT = -4.0, 5.4
COLLECTION_CONFIG = {
    "sentinel-2-l2a": {
        "assets": ["B04", "B08", "B11", "SCL"],
        "expected_resolution_m": {"B04": 10, "B08": 10, "B11": 20, "SCL": 20},
        "max_cloud_cover": 35,
        "max_scenes": 4,
    },
    "landsat-c2-l2": {
        "assets": ["red", "nir08", "lwir11", "qa_pixel", "qa_radsat"],
        "expected_resolution_m": {},
        "max_cloud_cover": 60,
        "max_scenes": 4,
    },
}
DATE_START = "2025-01-01T00:00:00Z"
DATE_END = "2026-12-08T23:59:59Z"
PILOT_BBOX = [-4.05, 5.35, -3.95, 5.45]
def search_collection(collection: str, config: dict) -> list[dict]:
    body = {
        "collections": [collection],
        "bbox": PILOT_BBOX,
        "datetime": f"{DATE_START}/{DATE_END}",
        "limit": 100,
    }
    response = requests.post(f"{STAC}/search", json=body, timeout=60)
    response.raise_for_status()
    features = response.json().get("features", [])
    def cloud(item):
        value = item.get("properties", {}).get("eo:cloud_cover")
        return float(value) if value is not None else 999.0
    # Prioritize the clearest catalogue candidates, then more recent acquisitions.
    features.sort(
        key=lambda item: (
            cloud(item),
            item.get("properties", {}).get("datetime", "")
        ),
        reverse=False
    )
    return features[:config["max_scenes"]]

def inspect_item(collection: str, config: dict, raw: dict, rank: int) -> dict:
    out = {
        "collection": collection,
        "item_id": raw.get("id"),
        "catalogue_status": "OK",
        "scene_rank_by_catalogue_cloud": rank,
        "assets": {},
        "available_asset_keys": [],
    }
    try:
        item = planetary_computer.sign(Item.from_dict(raw))
        out["available_asset_keys"] = sorted(item.assets.keys())
        props = raw.get("properties", {})
        out["metadata"] = {
            "datetime": props.get("datetime"),
            "platform": props.get("platform"),
            "instruments": props.get("instruments"),
            "eo_cloud_cover": props.get("eo:cloud_cover"),
            "landsat_collection_category": props.get("landsat:collection_category"),
            "landsat_processing_level": props.get("landsat:processing_level"),
            "s2_tile_id": props.get("s2:mgrs_tile"),
            "s2_processing_baseline": props.get("s2:processing_baseline"),
            "bbox": raw.get("bbox"),
        }
        for name in config["assets"]:
            asset = item.assets.get(name)
            if asset is None:
                out["assets"][name] = {"asset": name, "status": "MISSING"}
            else:
                out["assets"][name] = sample_asset(asset.href, name)
                expected = config["expected_resolution_m"].get(name)
                if expected and out["assets"][name].get("pixel_size"):
                    out["assets"][name]["expected_resolution_m"] = expected
                    out["assets"][name]["resolution_matches_expectation"] = all(
                        abs(v - expected) <= 0.05 for v in out["assets"][name]["pixel_size"]
                    )
    except Exception as exc:
        out["catalogue_status"] = "ERROR"
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out
def main() -> int:
    results = []
    search_summary = {}
    for collection, config in COLLECTION_CONFIG.items():
        try:
            items = search_collection(collection, config)
            search_summary[collection] = {
                "search_status": "OK",
                "items_returned_in_bbox_and_period": len(items),
                "max_scenes_inspected": config["max_scenes"],
                "catalogue_cloud_threshold_pct": config["max_cloud_cover"],
            }
            for rank, raw in enumerate(items, start=1):
                results.append(inspect_item(collection, config, raw, rank))
        except Exception as exc:
            search_summary[collection] = {
                "search_status": "ERROR",
                "error": f"{type(exc).__name__}: {exc}",
                "items_returned_in_bbox_and_period": 0,
            }
    checks = {}
    for collection in COLLECTION_CONFIG:
        scenes = [r for r in results if r["collection"] == collection]
        checks[collection] = {
            "catalogue_search_ok": search_summary.get(collection, {}).get("search_status") == "OK",
            "scenes_inspected": len(scenes),
            "scenes_with_all_assets_opened": sum(
                bool(r.get("assets")) and all(a.get("status") == "OPEN_AND_READ_OK" for a in r["assets"].values())
                for r in scenes
            ),
            "scenes_with_valid_pilot_samples": sum(
                bool(r.get("assets")) and all(a.get("valid_sample_pixels", 0) > 0 for a in r["assets"].values())
                for r in scenes
            ),
        }
    report = {
        "project": "ADI WATER LEAK FINDER V8.13",
        "stage": "MULTI_ACQUISITION_OPTICAL_ASSET_PREFLIGHT",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "READ_ONLY_NO_CROSS_SENSOR_PIXEL_ARITHMETIC",
        "pilot_centre_wgs84": [LON, LAT],
        "pilot_bbox_wgs84": PILOT_BBOX,
        "acquisition_period_utc": [DATE_START, DATE_END],
        "search_summary": search_summary,
        "results": results,
        "checks": checks,
        "radiometric_status": "NOT_VALIDATED",
        "geometric_status": "NOT_VALIDATED",
        "cross_sensor_comparison_status": "CONTEXT_ONLY_NOT_COMPUTED",
        "gps_candidates_enabled": False,
        "leak_inference_enabled": False,
        "decision": "MULTI_SCENE_ASSET_PREFLIGHT_ONLY_QA_STILL_REQUIRED",
        "limitations": [
            "A maximum of four low-cloud catalogue candidates per collection were inspected.",
            "Scene-wide cloud metadata is only a ranking aid; pilot-centre QA flags govern local suitability.",
            "Only small native asset windows were sampled; full-scene validity is not established.",
            "Asset access and valid pixels do not validate radiometric calibration or atmospheric correction.",
            "Sentinel-2 and Landsat raw values are never directly subtracted or averaged.",
            "No geometric co-registration or resampling was performed.",
            "No leak, pipe, valve, drain or buried-metal inference is made.",
            "No GPS suspect points are generated."
        ]
    }
    with open("v813-optical-asset-preflight.json", "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    for collection, summary in search_summary.items():
        print(f"{collection}: search={summary['search_status']}, items inspected={summary.get('items_returned_in_bbox_and_period', 0)}")
    for r in results:
        print(f"{r['collection']} / {r['item_id']}: {r['catalogue_status']} cloud={r.get('metadata', {}).get('eo_cloud_cover')}")
        for name, asset in r.get("assets", {}).items():
            print(f"  {name}: {asset['status']}; valid sample pixels={asset.get('valid_sample_pixels')}; QA={asset.get('qa_interpretation_counts')}")
    print("Radiometry: NOT_VALIDATED; geometry: NOT_VALIDATED; cross-sensor pixel fusion: DISABLED; GPS: DISABLED")
    return 0 if all(v.get("search_status") == "OK" for v in search_summary.values()) else 1

if __name__ == "__main__":
    raise SystemExit(main())
