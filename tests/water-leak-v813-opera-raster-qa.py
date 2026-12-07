#!/usr/bin/env python3
"""V8.13 OPERA RTC raster-access and native-grid QA.

Asset URLs are taken from ASF's live granule metadata (additionalUrls).
No URL paths are constructed locally; no resampling or GPS output.
"""
import json, os, sys
from datetime import datetime, timezone
from urllib.parse import urlparse, unquote
import requests
import rasterio
import asf_search as asf
from rasterio.windows import Window

OUT = "v813-opera-raster-qa.json"
PRODUCTS = {
    "20261111": "OPERA_L2_RTC-S1_T037_078371_IW2_20261111T060227Z_20261112T065452Z_S1C_30_v1.0",
    "20261123": "OPERA_L2_RTC-S1_T037_078371_IW2_20261123T060227Z_20261123T104638Z_S1C_30_v1.0",
}
ROLES = {"VV": "_VV.tif", "VH": "_VH.tif", "MASK": "_mask.tif"}
HEADERS = {"User-Agent": "ADI-Water-Leak-Finder-V8.13-OPERA-raster-QA/2.0"}
report = {
    "version": "V8.13-OPERA-RTC-raster-access-native-grid-QA-2.0",
    "created_utc": datetime.now(timezone.utc).isoformat(),
    "provider": "ASF DAAC / NASA Earthdata Cloud",
    "burst_id": "T037_078371_IW2",
    "dates": list(PRODUCTS),
    "download_full_files": False,
    "asset_url_source": "ASF live granule metadata additionalUrls",
    "earthdata_auth_configured": bool(os.path.exists(os.path.expanduser("~/.netrc"))),
    "resampling_performed": False,
    "rasters": [],
    "catalog_products": [],
    "pair_checks": [],
    "radiometric_calibration_validated": False,
    "gps_candidates_enabled": False,
    "decision": "NOT_COMPLETED"
}

def catalog_assets():
    """Resolve exact downloadable COG URLs from ASF metadata, never from guessed paths."""
    ids = list(PRODUCTS.values())
    results = asf.granule_search(granule_list=ids)
    by_id = {}
    for product in results:
        props = getattr(product, "properties", {}) or {}
        file_id = props.get("fileID") or props.get("sceneName") or props.get("granuleName")
        urls = props.get("additionalUrls") or []
        if isinstance(urls, str):
            urls = [urls]
        # Keep only URLs returned by ASF metadata; do not synthesize a URL from the ID.
        by_id[file_id] = [u for u in urls if isinstance(u, str) and u.startswith("https://")]
        report["catalog_products"].append({
            "requested_product_id": file_id,
            "returned_url_count": len(by_id[file_id]),
            "metadata_keys": sorted(props.keys())
        })
    resolved = {}
    for day, product_id in PRODUCTS.items():
        urls = by_id.get(product_id, [])
        if not urls:
            # Match only an exact returned product identifier if the provider uses an alias field.
            candidates = []
            for product in results:
                props = getattr(product, "properties", {}) or {}
                identifiers = [props.get(k) for k in ("fileID", "sceneName", "granuleName", "productName")]
                if product_id in identifiers:
                    candidates = props.get("additionalUrls") or []
                    if isinstance(candidates, str):
                        candidates = [candidates]
                    break
            urls = [u for u in candidates if isinstance(u, str) and u.startswith("https://")]
        resolved[day] = {}
        for role, suffix in ROLES.items():
            matches = [u for u in urls if unquote(urlparse(u).path).lower().endswith(suffix.lower())]
            resolved[day][role] = matches[0] if len(matches) == 1 else None
            if len(matches) != 1:
                report["rasters"].append({
                    "date": day, "role": role, "access": "NOT_RESOLVED_FROM_CATALOG",
                    "catalog_match_count": len(matches),
                    "error": "ASF metadata did not return exactly one matching asset URL"
                })
    return resolved

def inspect_asset(url, role, day):
    row = {"date": day, "role": role, "url_source": "ASF additionalUrls", "url": url}
    session = requests.Session()
    session.trust_env = True
    try:
        response = session.get(url, headers={**HEADERS, "Range": "bytes=0-0"}, stream=True, timeout=90)
        row["http_status"] = response.status_code
        row["content_type"] = response.headers.get("Content-Type")
        row["content_range"] = response.headers.get("Content-Range")
        row["content_length"] = response.headers.get("Content-Length")
        response.close()
        if response.status_code not in (200, 206):
            row["access"] = "FAILED"
            row["error"] = "Provider returned HTTP " + str(response.status_code)
            return row
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                          CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
                          GDAL_HTTP_USERAGENT=HEADERS["User-Agent"]):
            with rasterio.open("/vsicurl/" + url) as ds:
                row.update({
                    "access": "OPENED", "driver": ds.driver,
                    "width": ds.width, "height": ds.height, "count": ds.count,
                    "dtypes": list(ds.dtypes), "crs": str(ds.crs) if ds.crs else None,
                    "transform": list(ds.transform)[:6], "bounds": list(ds.bounds),
                    "nodata": ds.nodata, "block_shapes": [list(v) for v in ds.block_shapes],
                    "descriptions": list(ds.descriptions), "tags": ds.tags(),
                    "band1_tags": ds.tags(1) if ds.count else {}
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
    return (a.get("crs") == b.get("crs") and a.get("width") == b.get("width")
            and a.get("height") == b.get("height")
            and len(a.get("transform", [])) == len(b.get("transform", []))
            and all(abs(x-y) <= tol for x, y in zip(a["transform"], b["transform"])))

def main():
    resolved = catalog_assets()
    for day in PRODUCTS:
        for role in ROLES:
            url = resolved[day].get(role)
            if url:
                report["rasters"].append(inspect_asset(url, role, day))
    for role in ROLES:
        a = next((x for x in report["rasters"] if x["date"] == list(PRODUCTS)[0] and x["role"] == role), None)
        b = next((x for x in report["rasters"] if x["date"] == list(PRODUCTS)[1] and x["role"] == role), None)
        matched = same_grid(a, b)
        report["pair_checks"].append({
            "role": role,
            "both_opened": bool(a and b and a.get("access") == "OPENED" and b.get("access") == "OPENED"),
            "identical_native_grid": matched,
            "direct_pixel_comparison_allowed": matched,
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
        "ASF_CATALOG_URL_RESOLUTION_OR_RASTER_ACCESS_REQUIRES_REVIEW"
    )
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
