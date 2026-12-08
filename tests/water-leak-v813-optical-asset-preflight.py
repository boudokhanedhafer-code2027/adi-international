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
WINDOW_SIZE = 64
def sample_asset(href: str, name: str) -> dict:
    result = {"asset": name, "status": "NOT_CHECKED"}
    try:
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
            with rasterio.open(href) as ds:
                xx, yy = transform_coords("EPSG:4326", ds.crs, [LON], [LAT])
                row, col = ds.index(xx[0], yy[0])
                if not (0 <= row < ds.height and 0 <= col < ds.width):
                    return {**result, "status": "PILOT_CENTRE_OUTSIDE_ASSET"}
                width, height = min(WINDOW_SIZE, ds.width), min(WINDOW_SIZE, ds.height)
                c0 = max(0, min(col - width // 2, ds.width - width))
                r0 = max(0, min(row - height // 2, ds.height - height))
                arr = ds.read(1, window=Window(c0, r0, width, height), masked=True)
                values = np.asarray(arr.compressed())
                unique_values, unique_counts = np.unique(values, return_counts=True)
                value_histogram = {str(int(v)): int(c) for v, c in zip(unique_values, unique_counts)}
                qa_interpretation = None
                if name == "SCL":
                    scl_names = {
                        0: "no_data", 1: "saturated_or_defective", 2: "dark_area_pixels",
                        3: "cloud_shadows", 4: "vegetation", 5: "bare_soils",
                        6: "water", 7: "cloud_low_probability_or_unclassified",
                        8: "cloud_medium_probability", 9: "cloud_high_probability",
                        10: "thin_cirrus", 11: "snow_or_ice"
                    }
                    qa_interpretation = {
                        scl_names.get(int(v), f"class_{int(v)}"): int(c)
                        for v, c in zip(unique_values, unique_counts)
                    }
                elif name == "qa_pixel":
                    bit_names = {
                        "dilated_cloud": 1, "cirrus": 2, "cloud": 3,
                        "cloud_shadow": 4, "snow": 5, "clear": 6, "water": 7
                    }
                    qa_interpretation = {
                        flag: int(np.count_nonzero((values.astype(np.uint16) & (1 << bit)) != 0))
                        for flag, bit in bit_names.items()
                    }
                elif name == "qa_radsat":
                    qa_interpretation = {"nonzero_saturated_pixels": int(np.count_nonzero(values != 0))}
                result.update({
                    "status": "OPEN_AND_READ_OK",
                    "driver": ds.driver,
                    "crs": str(ds.crs) if ds.crs else None,
                    "width": ds.width, "height": ds.height,
                    "dtype": ds.dtypes[0] if ds.count else None,
                    "nodata": ds.nodata,
                    "transform": list(ds.transform)[:6],
                    "pixel_size": [abs(ds.transform.a), abs(ds.transform.e)],
                    "pilot_pixel": {"row": row, "col": col},
                    "sample_shape": [height, width],
                    "valid_sample_pixels": int(values.size),
                    "sample_unique_values": [int(v) for v in unique_values[:32]] if name == "SCL" or name.startswith("qa_") else None,
                    "sample_value_histogram": value_histogram if name == "SCL" or name.startswith("qa_") else None,
                    "qa_interpretation_counts": qa_interpretation,
                    "sample_min": float(values.min()) if values.size else None,
                    "sample_max": float(values.max()) if values.size else None,
                    "scale": ds.scales[0] if ds.scales else None,
                    "offset": ds.offsets[0] if ds.offsets else None,
                })
    except Exception as exc:
        result.update({"status": "OPEN_FAILED", "error": f"{type(exc).__name__}: {exc}"})
    return result

def inspect_product_metadata(item, collection: str) -> dict:
    asset_name = "product-metadata" if collection == "sentinel-2-l2a" else "mtl.json"
    asset = item.assets.get(asset_name)
    if asset is None:
        return {"status": "METADATA_ASSET_MISSING", "asset": asset_name}
    try:
        response = requests.get(asset.href, timeout=60)
        response.raise_for_status()
        if collection == "landsat-c2-l2":
            payload = response.json()
            found = {}
            wanted = (
                "REFLECTANCE_MULT", "REFLECTANCE_ADD",
                "TEMPERATURE_MULT", "TEMPERATURE_ADD",
                "K1_CONSTANT", "K2_CONSTANT",
                "SUN_ELEVATION", "DATE_ACQUIRED",
                "PROCESSING_LEVEL", "COLLECTION_NUMBER",
                "LANDSAT_PRODUCT_ID", "SPACECRAFT_ID"
            )
            def walk(obj, prefix=""):
                if isinstance(obj, dict):
                    for key, value in obj.items():
                        key_text = str(key)
                        path = f"{prefix}.{key_text}" if prefix else key_text
                        if any(term in key_text.upper() for term in wanted):
                            found[path] = value
                        walk(value, path)
                elif isinstance(obj, list):
                    for i, value in enumerate(obj):
                        walk(value, f"{prefix}[{i}]")
            walk(payload)
            return {"status": "READ_OK", "asset": asset_name, "selected_metadata": found}
        import xml.etree.ElementTree as ET
        root = ET.fromstring(response.content)
        selected = {}
        boa_offsets = []
        for node in root.iter():
            tag = node.tag.rsplit("}", 1)[-1]
            if tag == "BOA_ADD_OFFSET":
                boa_offsets.append({
                    "band_id": node.attrib.get("band_id"),
                    "value": (node.text or "").strip()
                })
            elif any(term in tag.upper() for term in ("QUANTIFICATION_VALUE", "RADIO_ADD_OFFSET", "PROCESSING_BASELINE", "PRODUCT_START_TIME")):
                selected[tag] = (node.text or "").strip()
        selected["BOA_ADD_OFFSET_ENTRIES"] = boa_offsets
        return {"status": "READ_OK", "asset": asset_name, "selected_metadata": selected}
    except Exception as exc:
        return {"status": "READ_FAILED", "asset": asset_name, "error": f"{type(exc).__name__}: {exc}"}

def evaluate_radiometry_metadata(collection: str, metadata_result: dict) -> dict:
    if metadata_result.get("status") != "READ_OK":
        return {"status": "NOT_AVAILABLE", "validated": False}
    values = metadata_result.get("selected_metadata", {})
    if collection == "sentinel-2-l2a":
        try:
            quant = float(values.get("BOA_QUANTIFICATION_VALUE"))
            offsets = values.get("BOA_ADD_OFFSET_ENTRIES", [])
            offset_values = [float(x["value"]) for x in offsets if x.get("value") not in (None, "")]
            ok = (
                abs(quant - 10000.0) < 1e-9
                and len(offset_values) >= 1
                and all(abs(x + 1000.0) < 1e-9 for x in offset_values)
                and values.get("PROCESSING_BASELINE") == "05.13"
            )
            return {
                "status": "EXPECTED_METADATA_PARAMETERS_PRESENT" if ok else "METADATA_PARAMETERS_REQUIRE_REVIEW",
                "validated": False,
                "metadata_consistent_with_expected_baseline": ok,
                "processing_baseline": values.get("PROCESSING_BASELINE"),
                "boa_quantification_value": quant,
                "boa_add_offset_values_found": offset_values,
                "note": "Metadata parameter presence/consistency only; no independent radiometric validation performed."
            }
        except Exception as exc:
            return {"status": "METADATA_PARSE_INCOMPLETE", "validated": False, "error": str(exc)}
    try:
        selected = values
        reflectance_mult = [
            float(v) for k, v in selected.items()
            if "LEVEL2_SURFACE_REFLECTANCE_PARAMETERS.REFLECTANCE_MULT_BAND_" in k
        ]
        reflectance_add = [
            float(v) for k, v in selected.items()
            if "LEVEL2_SURFACE_REFLECTANCE_PARAMETERS.REFLECTANCE_ADD_BAND_" in k
        ]
        thermal_mult = [
            float(v) for k, v in selected.items()
            if "LEVEL2_SURFACE_TEMPERATURE_PARAMETERS.TEMPERATURE_MULT_BAND_ST_B10" in k
        ]
        thermal_add = [
            float(v) for k, v in selected.items()
            if "LEVEL2_SURFACE_TEMPERATURE_PARAMETERS.TEMPERATURE_ADD_BAND_ST_B10" in k
        ]
        ok = (
            len(reflectance_mult) == 7 and all(abs(x - 0.0000275) < 1e-12 for x in reflectance_mult)
            and len(reflectance_add) == 7 and all(abs(x + 0.2) < 1e-12 for x in reflectance_add)
            and thermal_mult == [0.00341802] and thermal_add == [149.0]
        )
        return {
            "status": "EXPECTED_METADATA_PARAMETERS_PRESENT" if ok else "METADATA_PARAMETERS_REQUIRE_REVIEW",
            "validated": False,
            "metadata_consistent_with_expected_c2_l2_values": ok,
            "surface_reflectance_multipliers": reflectance_mult,
            "surface_reflectance_additive_offsets": reflectance_add,
            "surface_temperature_multiplier": thermal_mult,
            "surface_temperature_additive_offset_kelvin": thermal_add,
            "note": "Metadata parameter presence/consistency only; no independent radiometric validation performed."
        }
    except Exception as exc:
        return {"status": "METADATA_PARSE_INCOMPLETE", "validated": False, "error": str(exc)}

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
        out["product_radiometry_metadata"] = inspect_product_metadata(item, collection)
        out["radiometry_metadata_gate"] = evaluate_radiometry_metadata(
            collection, out["product_radiometry_metadata"]
        )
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
