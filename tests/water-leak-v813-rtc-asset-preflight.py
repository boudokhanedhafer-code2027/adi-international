#!/usr/bin/env python3
"""Read-only Sentinel-1 RTC asset and exact common-pixel-window preflight.

Checks signed VV/VH COG access, native grid alignment and paired valid pixels
around the Abobo pilot centre. No resampling, calibration, geocoding,
co-registration, leak inference, or GPS candidate generation is performed.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

import numpy as np
import planetary_computer
import rasterio
import requests
from pystac import Item
from rasterio.windows import Window
from rasterio.warp import transform as transform_coords

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1"
COLLECTION = "sentinel-1-rtc"
PILOT_LON, PILOT_LAT = -4.0, 5.4
SCENES = {
    "A": "S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A_rtc",
    "B": "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_rtc",
}
POLARIZATIONS = ("vv", "vh")
SAMPLE_SIZE = 64


def scene_metadata(properties: dict) -> dict:
    return {
        "datetime": properties.get("datetime"),
        "platform": properties.get("platform"),
        "orbit_state": properties.get("sat:orbit_state"),
        "relative_orbit": properties.get("sat:relative_orbit"),
        "polarizations": properties.get("sar:polarizations"),
        "instrument_mode": properties.get("sar:instrument_mode"),
        "product_type": properties.get("sar:product_type"),
    }


def centred_window(ds, x: float, y: float, size: int = SAMPLE_SIZE):
    row, col = ds.index(x, y)
    if not (0 <= row < ds.height and 0 <= col < ds.width):
        return None, row, col
    width = min(size, ds.width)
    height = min(size, ds.height)
    col0 = max(0, min(col - width // 2, ds.width - width))
    row0 = max(0, min(row - height // 2, ds.height - height))
    return Window(col0, row0, width, height), row, col


def inspect_scene(label: str, scene_id: str):
    url = f"{STAC}/collections/{COLLECTION}/items/{scene_id}"
    result = {
        "label": label,
        "id": scene_id,
        "catalogue_status": "NOT_CHECKED",
        "scene_metadata": {},
        "assets": {},
    }
    hrefs = {}
    try:
        response = requests.get(url, timeout=45)
        response.raise_for_status()
        raw = response.json()
        result["catalogue_status"] = "OK"
        result["scene_metadata"] = scene_metadata(raw.get("properties", {}))
        signed_item = planetary_computer.sign(Item.from_dict(raw))
    except Exception as exc:
        result["catalogue_status"] = "ERROR"
        result["error"] = f"{type(exc).__name__}: {exc}"
        return result, hrefs

    for pol in POLARIZATIONS:
        asset = signed_item.assets.get(pol)
        check = {"href_present": asset is not None, "status": "MISSING"}
        if asset is None:
            result["assets"][pol] = check
            continue
        hrefs[pol] = asset.href
        try:
            with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
                with rasterio.open(asset.href) as ds:
                    x, y = transform_coords("EPSG:4326", ds.crs, [PILOT_LON], [PILOT_LAT])
                    window, row, col = centred_window(ds, x[0], y[0])
                    if window is None:
                        raise ValueError("Abobo pilot centre is outside this raster")
                    sample = ds.read(1, window=window, masked=True)
                    check.update({
                        "status": "OPEN_AND_READ_OK",
                        "driver": ds.driver,
                        "crs": str(ds.crs) if ds.crs else None,
                        "width": ds.width,
                        "height": ds.height,
                        "count": ds.count,
                        "dtype": ds.dtypes[0] if ds.count else None,
                        "nodata": ds.nodata,
                        "transform": list(ds.transform)[:6],
                        "bounds": [ds.bounds.left, ds.bounds.bottom,
                                   ds.bounds.right, ds.bounds.top],
                        "pilot_centre_pixel": {"row": row, "col": col},
                        "pilot_sample_window": [int(window.width), int(window.height)],
                        "pilot_sample_valid_pixels": int(sample.count()),
                    })
                    check["grid"] = {
                        "crs": str(ds.crs) if ds.crs else None,
                        "a": ds.transform.a, "b": ds.transform.b,
                        "c": ds.transform.c, "d": ds.transform.d,
                        "e": ds.transform.e, "f": ds.transform.f,
                        "width": ds.width, "height": ds.height,
                    }
        except Exception as exc:
            check["status"] = "OPEN_FAILED"
            check["error"] = f"{type(exc).__name__}: {exc}"
        result["assets"][pol] = check
    return result, hrefs


def aligned_overlap(grid_a: dict, grid_b: dict):
    """Return overlap windows when two grids share the same pixel lattice."""
    if grid_a["crs"] != grid_b["crs"]:
        return None
    for key in ("a", "b", "d", "e"):
        if not np.isclose(grid_a[key], grid_b[key], rtol=0, atol=1e-9):
            return None
    if grid_a["a"] == 0 or grid_a["e"] == 0:
        return None
    col_delta_f = (grid_b["c"] - grid_a["c"]) / grid_a["a"]
    row_delta_f = (grid_b["f"] - grid_a["f"]) / grid_a["e"]
    col_delta, row_delta = round(col_delta_f), round(row_delta_f)
    if not (np.isclose(col_delta_f, col_delta, atol=1e-6)
            and np.isclose(row_delta_f, row_delta, atol=1e-6)):
        return None

    a_col = max(0, col_delta)
    b_col = max(0, -col_delta)
    a_row = max(0, row_delta)
    b_row = max(0, -row_delta)
    width = min(grid_a["width"] - a_col, grid_b["width"] - b_col)
    height = min(grid_a["height"] - a_row, grid_b["height"] - b_row)
    if width <= 0 or height <= 0:
        return None
    return {
        "a_window": (a_col, a_row, width, height),
        "b_window": (b_col, b_row, width, height),
        "pixel_offset_b_from_a": {"columns": col_delta, "rows": row_delta},
        "overlap_width_pixels": width,
        "overlap_height_pixels": height,
    }


def paired_pilot_sample(href_a: str, href_b: str, grid_a: dict, grid_b: dict):
    overlap = aligned_overlap(grid_a, grid_b)
    if overlap is None:
        return {"status": "GRID_LATTICE_MISMATCH"}
    x, y = transform_coords("EPSG:4326", grid_a["crs"], [PILOT_LON], [PILOT_LAT])
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
        with rasterio.open(href_a) as da, rasterio.open(href_b) as db:
            wa, ra, ca = centred_window(da, x[0], y[0])
            xb, yb = transform_coords("EPSG:4326", grid_b["crs"], [PILOT_LON], [PILOT_LAT])
            wb, rb, cb = centred_window(db, xb[0], yb[0])
            if wa is None or wb is None:
                return {"status": "PILOT_CENTRE_OUTSIDE_RASTER"}
            expected_col_delta = overlap["pixel_offset_b_from_a"]["columns"]
            expected_row_delta = overlap["pixel_offset_b_from_a"]["rows"]
            if (ca - cb != expected_col_delta or ra - rb != expected_row_delta):
                return {"status": "PILOT_PIXEL_ALIGNMENT_CHECK_FAILED"}
            width = min(int(wa.width), int(wb.width), SAMPLE_SIZE)
            height = min(int(wa.height), int(wb.height), SAMPLE_SIZE)
            col_a = max(overlap["a_window"][0], min(ca - width // 2,
                        overlap["a_window"][0] + overlap["overlap_width_pixels"] - width))
            row_a = max(overlap["a_window"][1], min(ra - height // 2,
                        overlap["a_window"][1] + overlap["overlap_height_pixels"] - height))
            col_b = col_a - expected_col_delta
            row_b = row_a - expected_row_delta
            arr_a = da.read(1, window=Window(col_a, row_a, width, height), masked=True)
            arr_b = db.read(1, window=Window(col_b, row_b, width, height), masked=True)
            valid = (~np.ma.getmaskarray(arr_a) & ~np.ma.getmaskarray(arr_b)
                     & np.isfinite(np.asarray(arr_a.filled(np.nan)))
                     & np.isfinite(np.asarray(arr_b.filled(np.nan))))
            return {
                "status": "PAIRED_SAMPLE_READ_OK",
                "sample_shape": [height, width],
                "paired_valid_pixels": int(valid.sum()),
                "pilot_centre_pixel_A": {"row": ra, "col": ca},
                "pilot_centre_pixel_B": {"row": rb, "col": cb},
                "overlap": overlap,
            }


def main() -> int:
    inspected = [inspect_scene(label, scene_id) for label, scene_id in SCENES.items()]
    scenes = [x[0] for x in inspected]
    hrefs = [x[1] for x in inspected]
    a, b = scenes
    fields = ("platform", "orbit_state", "relative_orbit", "instrument_mode")
    orbit_match = all(
        a["scene_metadata"].get(k) is not None
        and a["scene_metadata"].get(k) == b["scene_metadata"].get(k)
        for k in fields
    )
    polarizations = {}
    for pol in POLARIZATIONS:
        ca = a["assets"].get(pol, {})
        cb = b["assets"].get(pol, {})
        opened = ca.get("status") == cb.get("status") == "OPEN_AND_READ_OK"
        if opened:
            sample = paired_pilot_sample(hrefs[0][pol], hrefs[1][pol],
                                          ca["grid"], cb["grid"])
        else:
            sample = {"status": "ASSET_ACCESS_FAILED"}
        polarizations[pol] = {
            "A_status": ca.get("status"),
            "B_status": cb.get("status"),
            "A_pilot_valid_pixels": ca.get("pilot_sample_valid_pixels"),
            "B_pilot_valid_pixels": cb.get("pilot_sample_valid_pixels"),
            "paired_pilot_sample": sample,
        }
    assets_ok = all(
        scenes[i]["assets"].get(pol, {}).get("status") == "OPEN_AND_READ_OK"
        for i in range(2) for pol in POLARIZATIONS
    )
    aligned = all(polarizations[p]["paired_pilot_sample"].get("status")
                  == "PAIRED_SAMPLE_READ_OK" for p in POLARIZATIONS)
    paired_valid = all(polarizations[p]["paired_pilot_sample"].get("paired_valid_pixels", 0) > 0
                       for p in POLARIZATIONS if aligned)
    passed = assets_ok and orbit_match and aligned and paired_valid
    report = {
        "project": "ADI WATER LEAK FINDER V8.13",
        "stage": "SENTINEL_1_RTC_ASSET_AND_PAIRED_PIXEL_PREFLIGHT",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "READ_ONLY_NO_RESAMPLING",
        "collection": COLLECTION,
        "pilot_centre_wgs84": [PILOT_LON, PILOT_LAT],
        "scenes": scenes,
        "checks": {
            "catalogue_items_found": all(s["catalogue_status"] == "OK" for s in scenes),
            "matching_platform_orbit_and_mode": orbit_match,
            "all_vv_vh_assets_opened_and_sampled": assets_ok,
            "polarization_paired_pixel_checks": polarizations,
            "native_pixel_lattice_aligned": aligned,
            "paired_valid_pixels_at_pilot_centre": paired_valid,
        },
        "radiometric_status": "NOT_VALIDATED",
        "geometric_status": "NOT_VALIDATED",
        "common_grid_status": "ALIGNED_NATIVE_PIXEL_LATTICE" if aligned else "NOT_VALIDATED",
        "gps_candidates_enabled": False,
        "leak_inference_enabled": False,
        "decision": "PAIRED_NATIVE_PIXEL_PREFLIGHT_PASSED_QA_STILL_REQUIRED" if passed
                    else "RTC_ASSET_OR_PAIRED_PIXEL_PREFLIGHT_BLOCKED",
        "limitations": [
            "Only small native raster windows were read; full-scene integrity is not established.",
            "Native pixel-lattice alignment and paired valid samples do not prove radiometric calibration.",
            "This preflight does not perform terrain correction, resampling or co-registration.",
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
            print(f"  {pol.upper()}: {check['status']}; pilot valid pixels={check.get('pilot_sample_valid_pixels')}")
    print(f"Matching platform/orbit/mode: {orbit_match}")
    print(f"Native pixel lattice and paired pilot samples: aligned={aligned}, valid={paired_valid}")
    print("Radiometry: NOT_VALIDATED; geometry: NOT_VALIDATED; GPS: DISABLED")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
