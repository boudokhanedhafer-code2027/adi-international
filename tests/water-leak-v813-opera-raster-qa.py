#!/usr/bin/env python3
"""V8.13 OPERA RTC raster-access and native-grid QA (no resampling, no GPS output)."""
import json, math, os, sys
from datetime import datetime, timezone
import requests
import rasterio
from rasterio.windows import Window

OUT = "v813-opera-raster-qa.json"
BURST = "T037_078371_IW2"
DATES = ["20261111", "20261123"]
BASE = "https://cumulus.asf.earthdatacloud.nasa.gov/OPERA/OPERA_L2_RTC-S1"
HEADERS = {"User-Agent": "ADI-Water-Leak-Finder-V8.13-OPERA-raster-QA/1.0"}
report = {
    "version": "V8.13-OPERA-RTC-raster-access-native-grid-QA",
    "created_utc": datetime.now(timezone.utc).isoformat(),
    "provider": "ASF DAAC / NASA Earthdata Cloud",
    "burst_id": BURST,
    "dates": DATES,
    "download_full_files": False,
    "earthdata_auth_configured": bool(os.path.exists(os.path.expanduser("~/.netrc"))),
    "resampling_performed": False,
    "rasters": [],
    "pair_checks": [],
    "radiometric_calibration_validated": False,
    "gps_candidates_enabled": False,
    "decision": "NOT_COMPLETED"
}

def make_stem(day):
    # Product identifier from the ASF catalogue for the selected repeated burst.
    start = "20261111T060227Z_20261112T065452Z" if day == "20261111" else "20261123T060227Z_20261123T104638Z"
    return f"OPERA_L2_RTC-S1_{BURST}_{start}_S1C_30_v1.0"

def inspect_asset(url, role, day):
    row = {"date": day, "role": role, "url": url}
    session = requests.Session()
    session.trust_env = True
    response = session.get(url, headers={**HEADERS, "Range": "bytes=0-0"}, stream=True, timeout=90)
    row["http_status"] = response.status_code
    row["content_type"] = response.headers.get("Content-Type")
    row["content_range"] = response.headers.get("Content-Range")
    row["content_length"] = response.headers.get("Content-Length")
    response.close()
    if response.status_code not in (200, 206):
        row["access"] = "FAILED"
        row["error"] = ("Earthdata Login / ASF authorization required" if response.status_code == 401 else "HTTP response did not permit raster access")
        return row
    try:
        # GDAL performs HTTP range reads against the cloud-hosted GeoTIFF.
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                          CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
                          GDAL_HTTP_USERAGENT=HEADERS["User-Agent"]):
            with rasterio.open("/vsicurl/" + url) as ds:
                row.update({
                    "access": "OPENED",
                    "driver": ds.driver,
                    "width": ds.width,
                    "height": ds.height,
                    "count": ds.count,
                    "dtypes": list(ds.dtypes),
                    "crs": str(ds.crs) if ds.crs else None,
                    "transform": list(ds.transform)[:6],
                    "bounds": list(ds.bounds),
                    "nodata": ds.nodata,
                    "block_shapes": [list(v) for v in ds.block_shapes],
                    "descriptions": list(ds.descriptions),
                    "tags": ds.tags(),
                    "band1_tags": ds.tags(1) if ds.count else {},
                })
                if ds.width and ds.height:
                    w, h = min(256, ds.width), min(256, ds.height)
                    arr = ds.read(1, window=Window(0, 0, w, h), masked=True)
                    vals = arr.compressed()
                    row["sample_window"] = [w, h]
                    row["sample_valid_pixels"] = int(vals.size)
                    row["sample_min"] = float(vals.min()) if vals.size else None
                    row["sample_max"] = float(vals.max()) if vals.size else None
                    row["sample_mean"] = float(vals.mean()) if vals.size else None
    except Exception as exc:
        row["access"] = "OPEN_FAILED"
        row["error_type"] = type(exc).__name__
        row["error"] = str(exc)[:1200]
    return row

def same_grid(a, b, tol=1e-8):
    if not a or not b or a.get("access") != "OPENED" or b.get("access") != "OPENED":
        return False
    return (a.get("crs") == b.get("crs") and
            a.get("width") == b.get("width") and
            a.get("height") == b.get("height") and
            len(a.get("transform", [])) == len(b.get("transform", [])) and
            all(abs(x-y) <= tol for x,y in zip(a["transform"], b["transform"])))

def main():
    for day in DATES:
        stem = make_stem(day)
        for role, suffix in [("VV", "_VV.tif"), ("VH", "_VH.tif"), ("MASK", "_mask.tif")]:
            url = f"{BASE}/{stem}/{stem}{suffix}"
            report["rasters"].append(inspect_asset(url, role, day))
    for role in ("VV", "VH", "MASK"):
        a = next((x for x in report["rasters"] if x["date"] == DATES[0] and x["role"] == role), None)
        b = next((x for x in report["rasters"] if x["date"] == DATES[1] and x["role"] == role), None)
        report["pair_checks"].append({
            "role": role,
            "both_opened": bool(a and b and a.get("access") == "OPENED" and b.get("access") == "OPENED"),
            "identical_native_grid": same_grid(a, b),
            "direct_pixel_comparison_allowed": same_grid(a, b),
            "resampling_performed": False
        })
    opened = sum(x.get("access") == "OPENED" for x in report["rasters"])
    all_pairs = all(x["both_opened"] for x in report["pair_checks"])
    all_grids = all(x["identical_native_grid"] for x in report["pair_checks"])
    report["opened_raster_count"] = opened
    report["all_six_assets_opened"] = opened == 6
    report["all_three_native_grids_identical"] = all_grids
    report["decision"] = (
        "OPERA_RASTERS_OPENED_NATIVE_GRID_MATCHED_NEXT_RADIO_RADIOMETRIC_QA"
        if all_pairs and all_grids else
        "OPERA_RASTER_ACCESS_OR_GRID_MISMATCH_REQUIRES_DIAGNOSTIC_REVIEW"
    )
    if opened == 0 and any(x.get("http_status") == 401 for x in report["rasters"]):
        report["decision"] = "EARTHDATA_LOGIN_AND_ASF_APP_AUTHORIZATION_REQUIRED"
    return 0 if opened == 6 else 1

if __name__ == "__main__":
    code = 1
    try:
        code = main()
    except Exception as exc:
        report["fatal_error_type"] = type(exc).__name__
        report["fatal_error"] = str(exc)[:1200]
    finally:
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(code)
