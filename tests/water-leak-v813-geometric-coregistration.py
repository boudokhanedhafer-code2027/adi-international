#!/usr/bin/env python3
"""V8.13 geometric grid harmonization test. No leak claims or GPS candidates."""
import json, os, sys
import numpy as np
import requests
import rasterio
from rasterio.warp import transform_bounds, reproject, Resampling
from rasterio.windows import from_bounds, Window

BASE = "https://planetarycomputer.microsoft.com/api/sas/v1"
STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
BBOX = [-4.10, 5.37, -3.95, 5.50]
PAIR_IDS = [
    "S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A_rtc",
    "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_rtc",
]
report = {
    "version": "V8.13-geometric-grid-harmonization",
    "area": "Abobo pilot bounding box",
    "pair_ids": PAIR_IDS,
    "status": "BLOCKED",
    "polarizations": {},
    "gps_candidates_enabled": False,
    "leak_diagnosis_enabled": False,
}

def sign(href):
    r = requests.get(BASE + "/sign", params={"href": href}, timeout=45)
    r.raise_for_status()
    signed = r.json().get("href")
    if not signed:
        raise RuntimeError("Microsoft direct-sign response did not include href")
    return signed

def main():
    response = requests.post(STAC, json={
        "collections": ["sentinel-1-rtc"], "bbox": BBOX,
        "datetime": "2026-09-01T00:00:00Z/2026-12-01T23:59:59Z",
        "limit": 100,
    }, timeout=90)
    response.raise_for_status()
    by_id = {x["id"]: x for x in response.json().get("features", [])}
    if any(x not in by_id for x in PAIR_IDS):
        raise RuntimeError("Previously tested A/B scene IDs are no longer returned by STAC")
    scenes = [by_id[x] for x in PAIR_IDS]
    for pol in ("vv", "vh"):
        if any(pol not in s.get("assets", {}) for s in scenes):
            raise RuntimeError(f"Missing {pol} asset in selected pair")
        href_a = sign(scenes[0]["assets"][pol]["href"])
        href_b = sign(scenes[1]["assets"][pol]["href"])
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                          GDAL_HTTP_MAX_RETRY="2", GDAL_HTTP_RETRY_DELAY="1"):
            with rasterio.open(href_a) as a, rasterio.open(href_b) as b:
                if not a.crs or not b.crs:
                    raise RuntimeError(f"{pol}: missing CRS")
                if a.crs != b.crs:
                    raise RuntimeError(f"{pol}: CRS mismatch {a.crs} vs {b.crs}")
                res_a = (abs(a.transform.a), abs(a.transform.e))
                res_b = (abs(b.transform.a), abs(b.transform.e))
                rel = max(abs(res_a[i]-res_b[i])/res_a[i] for i in (0,1))
                if rel > 0.01:
                    raise RuntimeError(f"{pol}: resolution mismatch exceeds 1% ({rel})")
                # Clip to the geographic pilot area and the true footprint intersection.
                ab = transform_bounds("EPSG:4326", a.crs, *BBOX, densify_pts=21)
                left = max(a.bounds.left, b.bounds.left, ab[0])
                bottom = max(a.bounds.bottom, b.bounds.bottom, ab[1])
                right = min(a.bounds.right, b.bounds.right, ab[2])
                top = min(a.bounds.top, b.bounds.top, ab[3])
                if right <= left or top <= bottom:
                    raise RuntimeError(f"{pol}: no shared footprint inside pilot bbox")
                win = from_bounds(left, bottom, right, top, transform=a.transform)
                win = win.round_offsets().round_lengths()
                win = Window(max(0, win.col_off), max(0, win.row_off),
                             min(a.width-max(0, win.col_off), win.width),
                             min(a.height-max(0, win.row_off), win.height))
                if win.width < 2 or win.height < 2:
                    raise RuntimeError(f"{pol}: common pilot window too small")
                arr_a = a.read(1, window=win, masked=True).astype("float32")
                dst = np.full((int(win.height), int(win.width)), np.nan, dtype="float32")
                dst_transform = rasterio.windows.transform(win, a.transform)
                reproject(
                    source=rasterio.band(b, 1), destination=dst,
                    src_transform=b.transform, src_crs=b.crs, src_nodata=b.nodata,
                    dst_transform=dst_transform, dst_crs=a.crs, dst_nodata=np.nan,
                    resampling=Resampling.bilinear, init_dest_nodata=True,
                )
                av = np.asarray(arr_a.data, dtype=np.float32)
                mask = (~np.ma.getmaskarray(arr_a)) & np.isfinite(av) & np.isfinite(dst)
                count = int(mask.sum())
                total = int(mask.size)
                if count == 0:
                    raise RuntimeError(f"{pol}: no paired valid pixels after warp")
                va, vb = av[mask], dst[mask]
                delta = va-vb
                entry = {
                    "status": "GRID_HARMONIZED_AND_COMMON_PIXELS_MEASURED",
                    "crs": str(a.crs),
                    "A_resolution": res_a, "B_resolution": res_b,
                    "relative_resolution_difference": rel,
                    "A_transform": list(a.transform)[:6],
                    "B_transform": list(b.transform)[:6],
                    "B_origin_offset_in_A_pixels": [
                        (b.transform.c-a.transform.c)/a.transform.a,
                        (b.transform.f-a.transform.f)/a.transform.e,
                    ],
                    "resampling": "bilinear B-to-A target grid, clipped to common Abobo footprint",
                    "pilot_window_rows_cols": [int(win.height), int(win.width)],
                    "paired_valid_pixels": count,
                    "paired_valid_fraction": round(count/total, 6),
                    "A_p05_p50_p95": [float(x) for x in np.percentile(va,[5,50,95])],
                    "B_warped_p05_p50_p95": [float(x) for x in np.percentile(vb,[5,50,95])],
                    "A_minus_B_p05_p50_p95": [float(x) for x in np.percentile(delta,[5,50,95])],
                    "A_minus_B_median": float(np.median(delta)),
                    "A_minus_B_MAD": float(np.median(np.abs(delta-np.median(delta)))),
                    "A_band_tags": a.tags(1), "B_band_tags": b.tags(1),
                    "A_units": list(a.units) if a.units else None,
                    "B_units": list(b.units) if b.units else None,
                }
                report["polarizations"][pol] = entry
                print(pol.upper(), json.dumps(entry, ensure_ascii=False))
    report["status"] = "GRID_HARMONIZATION_SUCCESS_NOT_FULL_IMAGE_COREGISTRATION"
    report["interpretation"] = (
        "B rasters were resampled onto A's geospatial pixel grid over the shared pilot footprint. "
        "This verifies grid harmonization and paired valid pixels only; it does not prove sub-pixel "
        "SAR image co-registration from stable tie points, radiometric calibration, or a water leak. "
        "No GPS candidates were generated."
    )
    with open("v813-geometric-grid-report.json","w",encoding="utf-8") as f:
        json.dump(report,f,ensure_ascii=False,indent=2)
    print("FINAL", json.dumps(report,ensure_ascii=False))
    print("REPORT: v813-geometric-grid-report.json")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        report["blocker"] = str(exc)
        with open("v813-geometric-grid-report.json","w",encoding="utf-8") as f:
            json.dump(report,f,ensure_ascii=False,indent=2)
        print("BLOCKED", str(exc))
        sys.exit(2)
