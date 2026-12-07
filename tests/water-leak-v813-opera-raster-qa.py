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
BURST_ID = "T037_078371_IW2"
DATES = ("20261111", "20261123")
SEARCH_START = "2026-11-11T00:00:00Z"
SEARCH_END = "2026-11-24T23:59:59Z"
ROLES = {"VV": "_VV.tif", "VH": "_VH.tif", "MASK": "_mask.tif"}
HEADERS = {"User-Agent": "ADI-Water-Leak-Finder-V8.13-OPERA-raster-QA/2.0"}
report = {
    "version": "V8.13-OPERA-RTC-raster-access-native-grid-QA-2.0",
    "created_utc": datetime.now(timezone.utc).isoformat(),
    "provider": "ASF DAAC / NASA Earthdata Cloud",
    "burst_id": BURST_ID,
    "dates": list(DATES),
    "download_full_files": False,
    "asset_url_source": "ASF live OPERA RTC burst search additionalUrls",
    "earthdata_auth_configured": bool(os.path.exists(os.path.expanduser("~/.netrc"))),
    "resampling_performed": False,
    "gdal_version": rasterio.__gdal_version__,
    "rasterio_version": rasterio.__version__,
    "rasters": [],
    "catalog_products": [],
    "pair_checks": [],
    "radiometric_calibration_validated": False,
    "gps_candidates_enabled": False,
    "decision": "NOT_COMPLETED"
}

def catalog_assets():
    """Search OPERA RTC by burst identifier and resolve URLs from live ASF metadata."""
    results = asf.search(
        dataset=asf.DATASET.OPERA_S1,
        processingLevel=asf.PRODUCT_TYPE.RTC,
        operaBurstID=BURST_ID,
        start=SEARCH_START,
        end=SEARCH_END,
        maxResults=100
    )
    products = []
    for product in results:
        props = getattr(product, "properties", {}) or {}
        urls = props.get("additionalUrls") or []
        if isinstance(urls, str):
            urls = [urls]
        urls = [u for u in urls if isinstance(u, str) and u.startswith("https://")]
        start_time = str(props.get("startTime") or props.get("start_date") or "")
        identifiers = [str(props.get(k) or "") for k in
                       ("fileID", "sceneName", "granuleName", "productName")]
        date_text = " ".join(identifiers + [start_time] + urls)
        date_hits = [day for day in DATES if day in date_text]
        burst_value = str(props.get("operaBurstID") or props.get("burstID") or "")
        if burst_value and burst_value != BURST_ID:
            continue
        products.append({"urls": urls, "dates": date_hits})
        report["catalog_products"].append({
            "file_id": props.get("fileID"),
            "scene_name": props.get("sceneName"),
            "granule_name": props.get("granuleName"),
            "product_name": props.get("productName"),
            "opera_burst_id": burst_value or None,
            "start_time": start_time or None,
            "additional_url_count": len(urls),
            "additional_url_filenames": [unquote(urlparse(u).path).split("/")[-1] for u in urls]
        })

    resolved = {day: {} for day in DATES}
    for day in DATES:
        day_products = [p for p in products if day in p["dates"]]
        for role, suffix in ROLES.items():
            matches = []
            for product in day_products:
                matches.extend(u for u in product["urls"]
                               if unquote(urlparse(u).path).lower().endswith(suffix.lower()))
            matches = sorted(set(matches))
            resolved[day][role] = matches[0] if len(matches) == 1 else None
            if len(matches) != 1:
                report["rasters"].append({
                    "date": day, "role": role,
                    "access": "NOT_RESOLVED_FROM_CATALOG",
                    "catalog_product_count": len(day_products),
                    "catalog_match_count": len(matches),
                    "error": "ASF burst search did not return exactly one matching asset URL"
                })
    return resolved

def inspect_asset(url, role, day):
    row = {"date": day, "role": role, "url_source": "ASF additionalUrls", "url": url}
    session = requests.Session()
    session.trust_env = True
    try:
        response = session.get(url, headers={**HEADERS, "Range": "bytes=0-15"}, stream=True, timeout=90)
        row["http_status"] = response.status_code
        row["content_type"] = response.headers.get("Content-Type")
        row["content_range"] = response.headers.get("Content-Range")
        row["content_length"] = response.headers.get("Content-Length")
        header_bytes = response.raw.read(16, decode_content=True)
        row["header_hex"] = header_bytes.hex()
        row["tiff_magic_valid"] = header_bytes[:4] in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")
        # requests follows ASF/Earthdata redirects. Keep any signed final URL in
        # memory only; never write its query string or credentials to the report.
        raster_access_url = response.url
        row["redirect_count"] = len(response.history)
        row["final_host"] = urlparse(raster_access_url).hostname
        response.close()
        if row["http_status"] not in (200, 206):
            row["access"] = "FAILED"
            row["error"] = "Provider returned HTTP " + str(row["http_status"])
            return row
        if not row["tiff_magic_valid"]:
            row["access"] = "FAILED"
            row["error"] = "Resolved response did not contain a valid TIFF signature"
            return row
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                          CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
                          CPL_VSIL_CURL_USE_HEAD="NO",
                          GDAL_HTTP_USERAGENT=HEADERS["User-Agent"]):
            with rasterio.open("/vsicurl/" + raster_access_url) as ds:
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
                    # The upper-left corner can be outside the burst footprint.
                    # Search a small deterministic 3x3 grid without resampling.
                    w, h = min(256, ds.width), min(256, ds.height)
                    max_col, max_row = max(0, ds.width - w), max(0, ds.height - h)
                    offsets = sorted(set(
                        (int(round(max_col * fx)), int(round(max_row * fy)))
                        for fy in (0.0, 0.5, 1.0)
                        for fx in (0.0, 0.5, 1.0)
                    ))
                    row["sample_window"] = [w, h]
                    row["sample_windows_checked"] = 0
                    row["sample_valid_pixels"] = 0
                    row["sample_min"] = None
                    row["sample_max"] = None
                    row["sample_mean"] = None
                    row["valid_window_offset"] = None
                    row["sample_nonzero_pixels"] = None
                    row["mask_value_counts"] = None
                    for col_off, row_off in offsets:
                        arr = ds.read(1, window=Window(col_off, row_off, w, h), masked=True)
                        vals = arr.compressed()
                        row["sample_windows_checked"] += 1
                        if vals.size:
                            row["valid_window_offset"] = [col_off, row_off]
                            row["sample_valid_pixels"] = int(vals.size)
                            row["sample_min"] = float(vals.min())
                            row["sample_max"] = float(vals.max())
                            row["sample_mean"] = float(vals.mean())
                            row["sample_nonzero_pixels"] = int((vals != 0).sum())
                            if role == "MASK":
                                import numpy as np
                                unique, counts = np.unique(vals, return_counts=True)
                                row["mask_value_counts"] = {
                                    str(int(v)): int(n) for v, n in zip(unique, counts)
                                }
                            break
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
    for day in DATES:
        for role in ROLES:
            url = resolved[day].get(role)
            if url:
                report["rasters"].append(inspect_asset(url, role, day))
    for role in ROLES:
        a = next((x for x in report["rasters"] if x["date"] == DATES[0] and x["role"] == role), None)
        b = next((x for x in report["rasters"] if x["date"] == DATES[1] and x["role"] == role), None)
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
    report["all_six_have_valid_sample_windows"] = (
        opened == 6 and all(x.get("sample_valid_pixels", 0) > 0 for x in report["rasters"])
    )
    report["decision"] = (
        "OPERA_RASTERS_OPENED_GRID_MATCHED_VALID_PIXELS_FOUND_NEXT_RADIO_RADIOMETRIC_QA"
        if all_pairs and all_grids and report["all_six_have_valid_sample_windows"] else
        "OPERA_RASTER_VALID_PIXEL_QA_REQUIRES_REVIEW"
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
