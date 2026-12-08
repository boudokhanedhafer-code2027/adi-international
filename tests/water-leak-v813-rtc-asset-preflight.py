#!/usr/bin/env python3
"""Read-only Sentinel-1 RTC asset-access and native-grid preflight.

This checks catalogue item availability, signed VV/VH asset access, raster
metadata, and exact native-grid compatibility. It does not calibrate, resample,
co-register, infer leaks, or create GPS candidates.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone

import planetary_computer
import rasterio
import requests
from pystac import Item
from rasterio.windows import Window

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1"
COLLECTION = "sentinel-1-rtc"
SCENES = {
    "A": "S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A_rtc",
    "B": "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_rtc",
}
POLARIZATIONS = ("vv", "vh")


def item_metadata(properties: dict) -> dict:
    return {
        "datetime": properties.get("datetime"),
        "platform": properties.get("platform"),
        "orbit_state": properties.get("sat:orbit_state"),
        "relative_orbit": properties.get("sat:relative_orbit"),
        "polarizations": properties.get("sar:polarizations"),
        "instrument_mode": properties.get("sar:instrument_mode"),
        "product_type": properties.get("sar:product_type"),
    }


def inspect_scene(label: str, scene_id: str) -> dict:
    url = f"{STAC}/collections/{COLLECTION}/items/{scene_id}"
    result = {
        "label": label,
        "id": scene_id,
        "catalogue_status": "NOT_CHECKED",
        "assets": {},
        "scene_metadata": {},
    }
    try:
        response = requests.get(url, timeout=45)
        response.raise_for_status()
        raw = response.json()
        result["catalogue_status"] = "OK"
        result["scene_metadata"] = item_metadata(raw.get("properties", {}))
        item = Item.from_dict(raw)
        signed_item = planetary_computer.sign(item)
    except Exception as exc:
        result["catalogue_status"] = "ERROR"
        result["error"] = f"{type(exc).__name__}: {exc}"
        return result

    for pol in POLARIZATIONS:
        asset = signed_item.assets.get(pol)
        check = {"href_present": asset is not None, "status": "MISSING"}
        if asset is None:
            result["assets"][pol] = check
            continue
        check["media_type"] = asset.media_type
        try:
            with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
                with rasterio.open(asset.href) as ds:
                    width, height = ds.width, ds.height
                    sample_width, sample_height = min(64, width), min(64, height)
                    # Read a small native window to prove that raster bytes are accessible.
                    sample = ds.read(
                        1,
                        window=Window(0, 0, sample_width, sample_height),
                        masked=True,
                    )
                    check.update({
                        "status": "OPEN_AND_READ_OK",
                        "driver": ds.driver,
                        "crs": str(ds.crs) if ds.crs else None,
                        "width": width,
                        "height": height,
                        "count": ds.count,
                        "dtype": ds.dtypes[0] if ds.count else None,
                        "nodata": ds.nodata,
                        "transform": list(ds.transform)[:6],
                        "bounds": [ds.bounds.left, ds.bounds.bottom,
                                   ds.bounds.right, ds.bounds.top],
                        "sample_window": [sample_width, sample_height],
                        "sample_valid_pixels": int(sample.count()),
                    })
            check["grid_signature"] = {
                "crs": check["crs"],
                "width": check["width"],
                "height": check["height"],
                "transform": check["transform"],
            }
        except Exception as exc:
            check["status"] = "OPEN_FAILED"
            check["error"] = f"{type(exc).__name__}: {exc}"
        result["assets"][pol] = check
    return result


def same_grid(a: dict, b: dict) -> bool:
    ga = a.get("grid_signature")
    gb = b.get("grid_signature")
    return bool(ga and gb and ga == gb)


def main() -> int:
    scenes = [inspect_scene(label, scene_id) for label, scene_id in SCENES.items()]
    a, b = scenes
    orbit_fields = ("platform", "orbit_state", "relative_orbit", "instrument_mode")
    orbit_match = all(
        a["scene_metadata"].get(key) is not None
        and a["scene_metadata"].get(key) == b["scene_metadata"].get(key)
        for key in orbit_fields
    )
    pol_results = {
        pol: {
            "A_status": a["assets"].get(pol, {}).get("status"),
            "B_status": b["assets"].get(pol, {}).get("status"),
            "exact_native_grid_match": same_grid(
                a["assets"].get(pol, {}), b["assets"].get(pol, {})
            ),
        }
        for pol in POLARIZATIONS
    }
    all_assets_read = all(
        scenes[i]["assets"].get(pol, {}).get("status") == "OPEN_AND_READ_OK"
        for i in range(2) for pol in POLARIZATIONS
    )
    exact_grids = all(x["exact_native_grid_match"] for x in pol_results.values())
    report = {
        "project": "ADI WATER LEAK FINDER V8.13",
        "stage": "SENTINEL_1_RTC_ASSET_ACCESS_AND_NATIVE_GRID_PREFLIGHT",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "READ_ONLY_NO_RESAMPLING",
        "collection": COLLECTION,
        "scenes": scenes,
        "checks": {
            "catalogue_items_found": all(s["catalogue_status"] == "OK" for s in scenes),
            "matching_platform_orbit_and_mode": orbit_match,
            "all_vv_vh_assets_opened_and_sampled": all_assets_read,
            "polarization_grid_checks": pol_results,
            "all_polarization_grids_exactly_match": exact_grids,
        },
        "radiometric_status": "NOT_VALIDATED",
        "geometric_status": "NOT_VALIDATED",
        "common_grid_status": "VALIDATED" if exact_grids else "NOT_VALIDATED",
        "gps_candidates_enabled": False,
        "leak_inference_enabled": False,
        "decision": (
            "NATIVE_GRID_PREFLIGHT_PASSED_QA_STILL_REQUIRED"
            if all_assets_read and orbit_match and exact_grids
            else "RTC_ASSET_ACCESS_OR_GRID_PREFLIGHT_BLOCKED"
        ),
        "limitations": [
            "A small raster window read proves asset access only, not full-scene integrity.",
            "Matching native grids do not prove radiometric calibration or co-registration.",
            "This preflight does not perform calibration, terrain correction, resampling or pixel differencing.",
            "No cross-sensor raw-pixel arithmetic is performed.",
            "No leak, pipe, valve, drain or buried-metal inference is made.",
            "No GPS suspect points are generated.",
        ],
    }
    with open("v813-rtc-asset-preflight.json", "w", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
    for scene in scenes:
        print(f"{scene['label']} {scene['id']}: {scene['catalogue_status']}")
        for pol, check in scene["assets"].items():
            print(f"  {pol.upper()}: {check['status']}")
    print(f"Matching platform/orbit/mode: {orbit_match}")
    print(f"Exact VV/VH native grids: {exact_grids}")
    print("Radiometry: NOT_VALIDATED; geometry: NOT_VALIDATED; GPS: DISABLED")
    return 0 if all_assets_read and orbit_match and exact_grids else 1


if __name__ == "__main__":
    sys.exit(main())
