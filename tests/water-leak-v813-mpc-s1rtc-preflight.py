#!/usr/bin/env python3
"""Read-only Planetary Computer Sentinel-1 RTC discovery and raster preflight.

This is a diagnostic only: it does not calculate leak locations, resample imagery,
or claim that SAR data proves a buried pipe, valve, or water leak.
"""
import json, sys
from datetime import datetime, timezone
from itertools import combinations

import numpy as np
import planetary_computer
import pystac_client
import rasterio
import requests
from rasterio.windows import Window

CATALOG = "https://planetarycomputer.microsoft.com/api/stac/v1"
COLLECTION = "sentinel-1-rtc"
AOI = {
    "type": "Polygon",
    "coordinates": [[
        [-4.10, 5.35], [-3.94, 5.35], [-3.94, 5.48],
        [-4.10, 5.48], [-4.10, 5.35]
    ]]
}
START = "2026-09-01T00:00:00Z"
END = "2026-12-06T23:59:59Z"
OUT = "v813-mpc-sentinel1-rtc-abobo-preflight.json"
TIMEOUT = (20, 60)

report = {
    "version": "V8.13-MPC-S1-RTC-preflight-1.0",
    "created_utc": datetime.now(timezone.utc).isoformat(),
    "source": "Microsoft Planetary Computer STAC",
    "collection": COLLECTION,
    "aoi_wgs84": AOI,
    "search_interval_utc": [START, END],
    "catalog_accessible": False,
    "items_found": 0,
    "items": [],
    "candidate_pairs": [],
    "asset_preflight": {},
    "raster_metadata": {},
    "grid_comparison": {},
    "raster_access_confirmed": False,
    "all_selected_assets_opened": False,
    "same_grid_exact": False,
    "radiometric_calibration_revalidated": False,
    "subpixel_coregistration_performed": False,
    "gps_candidates_enabled": False,
    "decision": "NOT_COMPLETED",
    "limitations": [
        "STAC discovery and file access do not establish leak presence.",
        "No radiometric recalibration or mask-bit interpretation is performed.",
        "No geometric or sub-pixel co-registration is performed.",
        "No GPS suspect points are generated."
    ]
}

def prop(item, *names):
    for name in names:
        value = item.properties.get(name)
        if value is not None:
            return value
    return None

def item_summary(item):
    p = item.properties
    return {
        "id": item.id,
        "datetime": p.get("datetime"),
        "platform": prop(item, "platform", "constellation"),
        "relative_orbit": prop(item, "sat:relative_orbit", "s1:relative_orbit"),
        "orbit_state": prop(item, "sat:orbit_state", "sat:orbit_direction", "s1:orbit_direction"),
        "polarizations": prop(item, "sar:polarizations", "s1:polarizations"),
        "instrument_mode": prop(item, "sar:instrument_mode", "s1:instrument_mode"),
        "epsg": prop(item, "proj:epsg"),
        "shape": prop(item, "proj:shape"),
        "transform": prop(item, "proj:transform"),
        "assets": sorted(item.assets.keys()),
        "geometry": item.geometry,
        "bbox": item.bbox,
    }

def compatibility(a, b):
    keys = ("platform", "relative_orbit", "orbit_state", "polarizations", "instrument_mode")
    sa, sb = item_summary(a), item_summary(b)
    checks = {k: sa.get(k) == sb.get(k) and sa.get(k) is not None for k in keys}
    # The RTC products can have different projected grids even when orbit metadata matches.
    return checks, all(checks.values())

def probe(url):
    try:
        r = requests.get(url, headers={"Range": "bytes=0-31", "User-Agent": "ADI-WLF-V8.13-MPC-preflight"},
                         allow_redirects=True, stream=True, timeout=TIMEOUT)
        try:
            prefix = next(r.iter_content(32), b"")
            magic = prefix[:4] in (b"II*\\x00", b"MM\\x00*")
            return {
                "http_status": r.status_code,
                "final_host": requests.utils.urlparse(r.url).netloc,
                "redirect_count": len(r.history),
                "content_type": r.headers.get("Content-Type"),
                "content_range": r.headers.get("Content-Range"),
                "accept_ranges": r.headers.get("Accept-Ranges"),
                "tiff_magic": magic,
                "prefix_hex": prefix[:16].hex(),
                "diagnosis": "TIFF_SIGNATURE_CONFIRMED" if r.status_code in (200, 206) and magic
                             else "HTTP_ERROR_OR_NON_TIFF"
            }
        finally:
            r.close()
    except Exception as e:
        return {"diagnosis": "REQUEST_EXCEPTION", "error_type": type(e).__name__, "message": str(e)[:400]}

def inspect(url):
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                      CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
                      GDAL_HTTP_TIMEOUT="45", GDAL_HTTP_MAX_RETRY="2"):
        with rasterio.open(url) as ds:
            w, h = min(64, ds.width), min(64, ds.height)
            win = Window(max(0, (ds.width-w)//2), max(0, (ds.height-h)//2), w, h)
            arr = np.asarray(ds.read(1, window=win, masked=True).compressed())
            out = {
                "driver": ds.driver, "width": ds.width, "height": ds.height,
                "count": ds.count, "dtype": list(ds.dtypes),
                "crs": str(ds.crs) if ds.crs else None,
                "transform": list(ds.transform), "bounds": list(ds.bounds),
                "nodata": ds.nodata, "scales": list(ds.scales), "offsets": list(ds.offsets),
                "sample_window": [int(win.col_off), int(win.row_off), int(w), int(h)],
                "sample_valid_count": int(arr.size),
                "sample_min": float(arr.min()) if arr.size else None,
                "sample_max": float(arr.max()) if arr.size else None,
            }
            if arr.size:
                out["sample_mean"] = float(arr.mean())
            return out

def main():
    client = pystac_client.Client.open(
        CATALOG, modifier=planetary_computer.sign_inplace,
        timeout=TIMEOUT[1]
    )
    search = client.search(
        collections=[COLLECTION], intersects=AOI,
        datetime=f"{START}/{END}", max_items=100
    )
    items = list(search.items())
    report["catalog_accessible"] = True
    report["items_found"] = len(items)
    report["items"] = [item_summary(x) for x in items]

    pairs = []
    for a, b in combinations(items, 2):
        checks, ok = compatibility(a, b)
        if not ok:
            continue
        da = datetime.fromisoformat(a.properties["datetime"].replace("Z", "+00:00"))
        db = datetime.fromisoformat(b.properties["datetime"].replace("Z", "+00:00"))
        days = abs((db-da).total_seconds()) / 86400
        if 6 <= days <= 24:
            pairs.append((days, a, b, checks))
    pairs.sort(key=lambda x: (abs(x[0]-12), x[0]))
    selected = pairs[:3]
    report["candidate_pairs"] = [{
        "A": item_summary(a), "B": item_summary(b),
        "interval_days": round(days, 3), "metadata_compatibility": checks
    } for days, a, b, checks in selected]

    opened = {}
    if selected:
        days, a, b, checks = selected[0]
        for label, item in (("A", a), ("B", b)):
            for asset_key in ("vv", "vh", "mask"):
                asset = item.assets.get(asset_key)
                if asset is None:
                    report["asset_preflight"][f"{label}_{asset_key}"] = {
                        "diagnosis": "ASSET_KEY_MISSING",
                        "available_assets": sorted(item.assets.keys())
                    }
                    continue
                url = asset.href
                k = f"{label}_{asset_key}"
                result = probe(url)
                report["asset_preflight"][k] = result
                if result.get("tiff_magic"):
                    try:
                        opened[k] = inspect(url)
                    except Exception as e:
                        report["asset_preflight"][k]["rasterio_error"] = {
                            "type": type(e).__name__, "message": str(e)[:500]
                        }
    report["raster_metadata"] = opened
    report["raster_access_confirmed"] = bool(opened)
    report["all_selected_assets_opened"] = len(opened) == 6

    a, b = opened.get("A_vv"), opened.get("B_vv")
    if a and b:
        fields = ("width", "height", "crs", "transform", "count", "dtype", "nodata")
        report["grid_comparison"] = {
            f: {"A": a.get(f), "B": b.get(f), "equal": a.get(f) == b.get(f)}
            for f in fields
        }
        report["same_grid_exact"] = all(a.get(f) == b.get(f) for f in fields)

    if not items:
        report["decision"] = "NO_SENTINEL1_RTC_ITEMS_FOUND_FOR_AOI_AND_DATE_RANGE"
    elif not selected:
        report["decision"] = "SCENES_FOUND_BUT_NO_METADATA_COMPATIBLE_A_B_PAIR"
    elif not report["all_selected_assets_opened"]:
        report["decision"] = "A_B_METADATA_PAIR_FOUND_BUT_ASSET_ACCESS_OR_RASTER_OPEN_INCOMPLETE"
    elif report["same_grid_exact"]:
        report["decision"] = "SIX_ASSETS_OPENED_AND_VV_GRIDS_MATCH_EXACTLY_PENDING_SCIENTIFIC_REVIEW"
    else:
        report["decision"] = "SIX_ASSETS_OPENED_BUT_VV_GRID_MISMATCH"
    return 0

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        report["fatal_error"] = {"type": type(e).__name__, "message": str(e)[:1000]}
        report["decision"] = "PREFLIGHT_EXCEPTION"
    finally:
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
        print(json.dumps(report, indent=2, ensure_ascii=False))
