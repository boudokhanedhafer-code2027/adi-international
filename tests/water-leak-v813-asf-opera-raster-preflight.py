#!/usr/bin/env python3
"""Read-only HTTP and COG preflight for the strict Abobo OPERA RTC A/B pair.

First diagnoses the HTTP response (including redirects/content type/range support),
then opens only TIFF-like responses with Rasterio. No resampling, calibration
claims, mask-bit interpretation, sub-pixel registration, or GPS candidates.
"""
import json, os, sys
from datetime import datetime, timezone

import numpy as np
import requests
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
    ASSETS[label] = {"vv": root + "_VV.tif", "vh": root + "_VH.tif", "mask": root + "_mask.tif"}

OUT = "v813-asf-opera-raster-abobo-raster-preflight.json"
TOKEN = os.environ.get("EARTHDATA_TOKEN", "").strip()
HEADERS = {"User-Agent": "ADI-Water-Leak-Finder-V8.13-readonly-preflight/1.1"}
if TOKEN:
    HEADERS["Authorization"] = f"Bearer {TOKEN}"

report = {
    "version": "V8.13-ASF-OPERA-RTC-http-raster-preflight-1.1",
    "created_utc": datetime.now(timezone.utc).isoformat(),
    "aoi_center_wgs84": {"longitude": -4.020, "latitude": 5.416},
    "pair": {"A": PRODUCTS["A_20261111"], "B": PRODUCTS["B_20261123"]},
    "authentication_token_present": bool(TOKEN),
    "http_checks": {}, "assets": {}, "asset_errors": {},
    "grid_comparison": {}, "pixel_read_tests": {}, "mask_raw_value_counts": {},
    "raster_opened": False, "all_six_assets_opened": False, "same_grid_exact": False,
    "mask_semantics_decoded": False, "radiometric_calibration_revalidated": False,
    "subpixel_coregistration_performed": False, "gps_candidates_enabled": False,
    "decision": "NOT_COMPLETED"
}

def http_probe(url):
    """Use a tiny byte-range request; never download the complete COG."""
    try:
        r = requests.get(url, headers={**HEADERS, "Range": "bytes=0-31"},
                         allow_redirects=True, timeout=(15, 35), stream=True)
        try:
            prefix = next(r.iter_content(32), b"")
            result = {
                "status_code": r.status_code,
                "final_host": requests.utils.urlparse(r.url).netloc,
                "redirect_count": len(r.history),
                "content_type": r.headers.get("Content-Type"),
                "content_length": r.headers.get("Content-Length"),
                "content_range": r.headers.get("Content-Range"),
                "accept_ranges": r.headers.get("Accept-Ranges"),
                "range_request": "bytes=0-31",
                "prefix_hex": prefix[:16].hex(),
                "tiff_magic": prefix[:4] in (b"II*\\x00", b"MM\\x00*"),
            }
            if r.status_code in (401, 403):
                result["diagnosis"] = "AUTH_REQUIRED_OR_ACCESS_DENIED"
            elif r.status_code == 404:
                result["diagnosis"] = "ASSET_NOT_FOUND_OR_URL_INCORRECT"
            elif r.status_code not in (200, 206):
                result["diagnosis"] = "HTTP_ERROR"
            elif not result["tiff_magic"]:
                result["diagnosis"] = "RESPONSE_IS_NOT_TIFF_BYTES"
            else:
                result["diagnosis"] = "TIFF_SIGNATURE_CONFIRMED"
            return result
        finally:
            r.close()
    except Exception as exc:
        return {"diagnosis": "HTTP_PROBE_EXCEPTION", "error_type": type(exc).__name__,
                "message": str(exc)[:500]}

def inspect(url):
    # GDAL receives only a URL already confirmed to return TIFF bytes.
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                      CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
                      GDAL_HTTP_TIMEOUT="30", GDAL_HTTP_MAX_RETRY="2",
                      GDAL_HTTP_MULTIRANGE="YES"):
        with rasterio.open(url) as ds:
            meta = {
                "driver": ds.driver, "width": ds.width, "height": ds.height,
                "count": ds.count, "dtype": list(ds.dtypes),
                "crs": str(ds.crs) if ds.crs else None,
                "transform": list(ds.transform), "bounds": list(ds.bounds),
                "nodata": ds.nodata, "block_shapes": [list(x) for x in ds.block_shapes],
                "scales": list(ds.scales), "offsets": list(ds.offsets), "units": list(ds.units),
            }
            w, h = min(64, ds.width), min(64, ds.height)
            win = Window(max(0, (ds.width-w)//2), max(0, (ds.height-h)//2), w, h)
            raw = np.asarray(ds.read(1, window=win, masked=True).compressed())
            meta["sample_window"] = [int(win.col_off), int(win.row_off), int(w), int(h)]
            meta["sample_valid_count"] = int(raw.size)
            if raw.size:
                meta.update(sample_min=float(raw.min()), sample_max=float(raw.max()),
                            sample_mean=float(raw.mean()))
            else:
                meta.update(sample_min=None, sample_max=None, sample_mean=None)
            if url.endswith("_mask.tif"):
                vals, counts = np.unique(raw, return_counts=True)
                meta["raw_value_counts"] = {str(v.item()): int(c) for v, c in zip(vals, counts)}
            return meta

def main():
    opened = {}
    for label, assets in ASSETS.items():
        for kind, url in assets.items():
            key = f"{label}_{kind}"
            probe = http_probe(url)
            report["http_checks"][key] = probe
            if not probe.get("tiff_magic"):
                report["asset_errors"][key] = {
                    "type": "HTTPPreflightError",
                    "message": probe.get("diagnosis"),
                    "http_status": probe.get("status_code"),
                    "content_type": probe.get("content_type"),
                    "final_host": probe.get("final_host"),
                }
                continue
            try:
                opened[key] = inspect(url)
                if "raw_value_counts" in opened[key]:
                    report["mask_raw_value_counts"][key] = opened[key]["raw_value_counts"]
            except Exception as exc:
                report["asset_errors"][key] = {
                    "type": type(exc).__name__, "message": str(exc)[:800]
                }
    report["assets"] = opened
    report["raster_opened"] = bool(opened)
    report["all_six_assets_opened"] = len(opened) == 6
    report["pixel_read_tests"] = {
        k: {"valid_sample_count": v["sample_valid_count"], "sample_window": v["sample_window"]}
        for k, v in opened.items()
    }
    a, b = opened.get("A_20261111_vv"), opened.get("B_20261123_vv")
    if a and b:
        fields = ("width", "height", "crs", "transform", "count", "dtype", "nodata")
        report["grid_comparison"] = {
            field: {"A": a.get(field), "B": b.get(field), "equal": a.get(field) == b.get(field)}
            for field in fields
        }
        report["same_grid_exact"] = all(a.get(field) == b.get(field) for field in fields)
    if report["all_six_assets_opened"] and report["same_grid_exact"]:
        report["decision"] = "ALL_ASSETS_READ_GRID_MATCH_PENDING_MASK_AND_COREGISTRATION_REVIEW"
    elif report["all_six_assets_opened"]:
        report["decision"] = "ALL_ASSETS_READ_BUT_GRID_MISMATCH"
    elif any(v.get("diagnosis") == "AUTH_REQUIRED_OR_ACCESS_DENIED" for v in report["http_checks"].values()):
        report["decision"] = "ASF_AUTHENTICATION_OR_ACCESS_BLOCK"
    elif any(v.get("diagnosis") == "ASSET_NOT_FOUND_OR_URL_INCORRECT" for v in report["http_checks"].values()):
        report["decision"] = "ASF_ASSET_URL_OR_NOT_FOUND"
    elif opened:
        report["decision"] = "PARTIAL_RASTER_ACCESS_REQUIRES_REVIEW"
    else:
        report["decision"] = "HTTP_OR_TIFF_ACCESS_FAILED"
    return 0 if report["all_six_assets_opened"] else 2

if __name__ == "__main__":
    code = 2
    try:
        code = main()
    except Exception as exc:
        report["fatal_error"] = {"type": type(exc).__name__, "message": str(exc)[:800]}
    finally:
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
        print(json.dumps(report, indent=2, ensure_ascii=False))
    sys.exit(code)
