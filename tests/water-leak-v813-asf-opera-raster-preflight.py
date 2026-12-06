#!/usr/bin/env python3
"""Read-only OPERA RTC COG preflight for the strict Abobo A/B burst pair.

Checks HTTP/COG readability, raster metadata, small pixel reads, exact grid
compatibility, and raw mask value distributions. It deliberately does not
interpret mask bit fields, claim sub-pixel co-registration, or emit GPS points.
"""
import json, os, sys
from datetime import datetime, timezone
from collections import Counter

import numpy as np
import rasterio
from rasterio.windows import Window

BASE = "https://cumulus.asf.earthdatacloud.nasa.gov/OPERA/OPERA_L2_RTC-S1"
PRODUCTS = {
 "A_20261111": "OPERA_L2_RTC-S1_T037-078370-IW2_20261111T060224Z_20261112T065452Z_S1C_30_v1.0",
 "B_20261123": "OPERA_L2_RTC-S1_T037-078370-IW2_20261123T060224Z_20261123T104638Z_S1C_30_v1.0",
}
ASSETS = {}
for label, product in PRODUCTS.items():
    root = f"{BASE}/{product}/{product}"
    ASSETS[label] = {
        "vv": root + "_VV.tif",
        "vh": root + "_VH.tif",
        "mask": root + "_mask.tif",
    }

OUT = "v813-asf-opera-raster-abobo-raster-preflight.json"
report = {
 "version": "V8.13-ASF-OPERA-RTC-raster-preflight",
 "created_utc": datetime.now(timezone.utc).isoformat(),
 "aoi_center_wgs84": {"longitude": -4.020, "latitude": 5.416},
 "pair": {"A": PRODUCTS["A_20261111"], "B": PRODUCTS["B_20261123"]},
 "assets": {}, "grid_comparison": {}, "pixel_read_tests": {},
 "mask_raw_value_counts": {}, "raster_opened": False,
 "all_six_assets_opened": False, "same_grid_exact": False,
 "mask_semantics_decoded": False, "radiometric_calibration_revalidated": False,
 "subpixel_coregistration_performed": False, "gps_candidates_enabled": False,
 "decision": "NOT_COMPLETED"
}

def inspect(url):
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                      CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
                      GDAL_HTTP_TIMEOUT="30",
                      GDAL_HTTP_MAX_RETRY="2"):
        with rasterio.open(url) as ds:
            meta = {
                "driver": ds.driver, "width": ds.width, "height": ds.height,
                "count": ds.count, "dtype": list(ds.dtypes),
                "crs": str(ds.crs) if ds.crs else None,
                "transform": list(ds.transform),
                "bounds": list(ds.bounds), "nodata": ds.nodata,
                "block_shapes": [list(x) for x in ds.block_shapes],
                "scales": list(ds.scales), "offsets": list(ds.offsets),
                "units": list(ds.units),
            }
            # Small deterministic read near raster centre, not a full download.
            w = min(64, ds.width); h = min(64, ds.height)
            win = Window(max(0, (ds.width-w)//2), max(0, (ds.height-h)//2), w, h)
            arr = ds.read(1, window=win, masked=True)
            raw = np.asarray(arr.compressed())
            meta["sample_window"] = [int(win.col_off), int(win.row_off), int(w), int(h)]
            meta["sample_valid_count"] = int(raw.size)
            if raw.size:
                meta["sample_min"] = float(np.min(raw))
                meta["sample_max"] = float(np.max(raw))
                meta["sample_mean"] = float(np.mean(raw))
            else:
                meta["sample_min"] = meta["sample_max"] = meta["sample_mean"] = None
            if "mask" in url:
                vals, counts = np.unique(raw, return_counts=True)
                meta["raw_value_counts"] = {str(v.item()): int(c) for v,c in zip(vals,counts)}
            return meta

def main():
    opened = {}
    errors = {}
    for label, assets in ASSETS.items():
        for kind, url in assets.items():
            key = f"{label}_{kind}"
            try:
                opened[key] = inspect(url)
                if "raw_value_counts" in opened[key]:
                    report["mask_raw_value_counts"][key] = opened[key]["raw_value_counts"]
            except Exception as exc:
                errors[key] = {"type": type(exc).__name__, "message": str(exc)[:1000]}
    report["assets"] = opened
    report["asset_errors"] = errors
    report["raster_opened"] = bool(opened)
    report["all_six_assets_opened"] = len(opened) == 6
    report["pixel_read_tests"] = {
        k: {"valid_sample_count": v["sample_valid_count"],
            "sample_window": v["sample_window"]}
        for k,v in opened.items()
    }
    a = opened.get("A_20261111_vv"); b = opened.get("B_20261123_vv")
    if a and b:
        fields = ("width","height","crs","transform","count","dtype","nodata")
        report["grid_comparison"] = {
            f: {"A": a.get(f), "B": b.get(f), "equal": a.get(f)==b.get(f)}
            for f in fields
        }
        report["same_grid_exact"] = all(a.get(f)==b.get(f) for f in fields)
    report["decision"] = (
      "RASTER_ASSETS_OPENED_GRID_MATCH_REQUIRES_MASK_AND_COREGISTRATION_REVIEW"
      if report["all_six_assets_opened"] and report["same_grid_exact"] else
      "PARTIAL_RASTER_READ_OR_GRID_MISMATCH_REQUIRES_REVIEW"
      if opened else "RASTER_ACCESS_OR_OPEN_FAILED"
    )
    return 0 if opened else 2

if __name__ == "__main__":
    code = 2
    try:
        code = main()
    except Exception as exc:
        report["fatal_error"] = {"type": type(exc).__name__, "message": str(exc)[:1000]}
    finally:
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
        print(json.dumps(report, indent=2, ensure_ascii=False))
    sys.exit(code)
