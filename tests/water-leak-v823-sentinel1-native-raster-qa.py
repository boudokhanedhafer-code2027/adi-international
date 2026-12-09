#!/usr/bin/env python3
"""V8.23 read-only native Sentinel-1 RTC raster QA.

Reads only the native VV/VH COG windows over the common Abobo AOI.
No reprojection, resampling, raster writes, candidate points, or leak claims.
A common pixel means identical map-coordinate pixel footprint in both dates.
"""
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import planetary_computer
import rasterio
import requests
from rasterio.warp import transform_bounds
from rasterio.windows import from_bounds

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
COLLECTION = "sentinel-1-rtc"
BBOX = [-4.10, 5.37, -3.95, 5.50]
TARGETS = [
    {"label": "A", "date": "2026-11-11",
     "identity": "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E"},
    {"label": "B", "date": "2026-11-23",
     "identity": "S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A"},
]
OUT = Path("v823-sentinel1-native-raster-qa.json")
HEADERS = {"User-Agent": "ADI-Water-Leak-Finder-V8.23-native-raster-QA/1.0"}


def stac_item(target):
    body = {
        "collections": [COLLECTION], "bbox": BBOX,
        "datetime": f"{target['date']}T00:00:00Z/{target['date']}T23:59:59Z",
        "limit": 100,
    }
    r = requests.post(STAC, json=body, headers=HEADERS, timeout=(20, 120))
    r.raise_for_status()
    features = r.json().get("features") or []
    hits = [x for x in features if (x.get("id") or "").startswith(target["identity"])]
    if len(hits) != 1:
        raise RuntimeError(f"{target['label']}: expected exactly one RTC identity match, got {len(hits)}")
    return hits[0]


def raster_metadata(src):
    tags = src.tags()
    band_tags = src.tags(1) if src.count else {}
    return {
        "driver": src.driver, "width": src.width, "height": src.height,
        "count": src.count, "crs": str(src.crs),
        "transform": list(src.transform)[:6],
        "bounds": list(src.bounds), "res": list(src.res),
        "dtypes": list(src.dtypes), "nodata": src.nodata,
        "scales": list(src.scales), "offsets": list(src.offsets),
        "units": list(src.units),
        "descriptions": list(src.descriptions),
        "colorinterp": [str(x) for x in src.colorinterp],
        "mask_flags": [[str(y) for y in x] for x in src.mask_flag_enums],
        "image_structure": src.tags(ns="IMAGE_STRUCTURE"),
        "dataset_tags": {k: tags[k] for k in sorted(tags) if k.lower() not in ("href", "url")},
        "band1_tags": band_tags,
        "block_shapes": [list(x) for x in src.block_shapes],
    }


def window_for(src, bounds):
    w = from_bounds(*bounds, transform=src.transform)
    w = w.round_offsets().round_lengths()
    if w.width <= 0 or w.height <= 0:
        raise RuntimeError("Computed common AOI window is empty")
    return w


def read_native(src, window):
    a = src.read(1, window=window, masked=True)
    data = np.asarray(a.data)
    valid = (~np.ma.getmaskarray(a)) & np.isfinite(data)
    return data, valid


def stats(data, valid):
    v = data[valid]
    if v.size == 0:
        return {"valid_pixels": 0}
    q = np.percentile(v.astype("float64"), [1, 5, 50, 95, 99])
    return {
        "valid_pixels": int(v.size),
        "min_raw": float(np.min(v)), "max_raw": float(np.max(v)),
        "mean_raw": float(np.mean(v, dtype=np.float64)),
        "p01_raw": float(q[0]), "p05_raw": float(q[1]),
        "median_raw": float(q[2]), "p95_raw": float(q[3]), "p99_raw": float(q[4]),
        "finite_values": True,
    }


def main():
    report = {
        "version": "V8.23-native-sentinel1-rtc-raster-qa-1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "READ_ONLY_NATIVE_COG_WINDOW_INSPECTION",
        "provider": "Microsoft Planetary Computer STAC / Sentinel-1 RTC",
        "collection": COLLECTION, "aoi_bbox_epsg4326": BBOX,
        "targets": {}, "polarization_comparison": {},
        "source_rasters_modified": False, "raster_resampling": False,
        "reprojection": False, "gps_candidates_created": False,
        "leak_diagnosis": False, "production_deployment": False,
        "main_branch_modified": False, "adi_commerce_modified": False,
        "radiometric_calibration_fully_validated": False,
        "geometric_coregistration_fully_validated": False,
        "decision": "NATIVE_RASTER_QA_INCOMPLETE",
        "limitations": [
            "Raster metadata and raw pixel statistics do not independently certify radiometric calibration.",
            "A shared native grid and common valid-data mask do not establish sub-pixel accuracy or physical leak causation.",
            "VV/VH values are reported in stored native units; no undocumented scale or dB conversion is applied.",
            "No resampling, reprojection, raster write, GPS point generation, or leak classification is performed."
        ]
    }
    datasets = {}
    signed_urls = {}
    try:
        for t in TARGETS:
            item = stac_item(t)
            report["targets"][t["label"]] = {
                "item_id": item.get("id"),
                "datetime": (item.get("properties") or {}).get("datetime"),
                "platform": (item.get("properties") or {}).get("platform"),
                "orbit_state": (item.get("properties") or {}).get("sat:orbit_state"),
                "relative_orbit": (item.get("properties") or {}).get("sat:relative_orbit"),
                "product_type": (item.get("properties") or {}).get("sar:product_type"),
                "polarizations": (item.get("properties") or {}).get("sar:polarizations"),
                "assets": {}
            }
            for pol in ("vv", "vh"):
                asset = (item.get("assets") or {}).get(pol)
                if not asset or not asset.get("href"):
                    raise RuntimeError(f"{t['label']} missing {pol.upper()} asset href")
                signed = planetary_computer.sign_url(asset["href"])
                signed_urls[(t["label"], pol)] = signed
                src = rasterio.open(signed)
                datasets[(t["label"], pol)] = src
                report["targets"][t["label"]]["assets"][pol.upper()] = {
                    "media_type": asset.get("type"),
                    "roles": asset.get("roles"),
                    "metadata": raster_metadata(src)
                }

        # All four rasters must share a CRS and native pixel lattice.
        crs_values = {str(src.crs) for src in datasets.values()}
        if len(crs_values) != 1:
            raise RuntimeError(f"Raster CRS mismatch: {sorted(crs_values)}")
        crs = next(iter(datasets.values())).crs
        aoi_bounds = transform_bounds("EPSG:4326", crs, *BBOX, densify_pts=21)
        left = max(aoi_bounds[0], *(src.bounds.left for src in datasets.values()))
        bottom = max(aoi_bounds[1], *(src.bounds.bottom for src in datasets.values()))
        right = min(aoi_bounds[2], *(src.bounds.right for src in datasets.values()))
        top = min(aoi_bounds[3], *(src.bounds.top for src in datasets.values()))
        if left >= right or bottom >= top:
            raise RuntimeError("No shared raster footprint within the requested AOI")
        common_bounds = [left, bottom, right, top]
        windows = {key: window_for(src, common_bounds) for key, src in datasets.items()}
        transforms = {key: tuple(src.window_transform(w)) for key, (src, w) in
                      ((k, (datasets[k], windows[k])) for k in datasets)}
        shapes = {key: (int(w.height), int(w.width)) for key, w in windows.items()}
        transform_set = {tuple(round(float(v), 8) for v in tr) for tr in transforms.values()}
        shape_set = set(shapes.values())
        lattice_aligned = len(transform_set) == 1 and len(shape_set) == 1
        report["common_native_grid"] = {
            "crs": str(crs), "common_bounds_projected": common_bounds,
            "windows": {f"{k[0]}_{k[1].upper()}": {
                "row_off": int(w.row_off), "col_off": int(w.col_off),
                "height": int(w.height), "width": int(w.width),
                "window_transform": list(transforms[k])
            } for k, w in windows.items()},
            "same_shape": len(shape_set) == 1,
            "same_pixel_coordinate_transform": len(transform_set) == 1,
            "native_lattice_aligned_without_resampling": lattice_aligned
        }
        if not lattice_aligned:
            report["decision"] = "NATIVE_GRIDS_NOT_IDENTICAL_NO_PIXEL_COMPARISON"
        else:
            arrays = {}
            for pol in ("vv", "vh"):
                arrays[pol] = {}
                for label in ("A", "B"):
                    data, valid = read_native(datasets[(label, pol)], windows[(label, pol)])
                    arrays[pol][label] = (data, valid)
                    report["targets"][label]["assets"][pol.upper()]["common_aoi_raw_pixel_stats"] = stats(data, valid)
                va = arrays[pol]["A"][1]
                vb = arrays[pol]["B"][1]
                common = va & vb
                report["polarization_comparison"][pol.upper()] = {
                    "A_valid_native_pixels": int(va.sum()),
                    "B_valid_native_pixels": int(vb.sum()),
                    "common_valid_native_pixels": int(common.sum()),
                    "common_valid_fraction_of_window": float(common.mean()),
                    "common_pixel_window_shape": list(common.shape),
                    "native_grid_only_no_resampling": True,
                    "paired_raw_value_difference_computed": False
                }
            both = (arrays["vv"]["A"][1] & arrays["vv"]["B"][1] &
                    arrays["vh"]["A"][1] & arrays["vh"]["B"][1])
            report["common_native_grid"]["pixels_valid_in_both_dates_and_both_polarizations"] = int(both.sum())
            report["common_native_grid"]["four_layer_common_valid_fraction"] = float(both.mean())
            report["decision"] = "NATIVE_GRID_AND_COMMON_MASK_QA_COMPLETED_RADIOMETRIC_AND_SUBPIXEL_QA_STILL_REQUIRED"

    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {str(exc)[:2000]}"
        report["decision"] = "NATIVE_RASTER_QA_INCOMPLETE_REVIEW_REQUIRED"
    finally:
        for src in datasets.values():
            try:
                src.close()
            except Exception:
                pass

    canonical = json.dumps(report, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    report["report_sha256_before_hash_field"] = hashlib.sha256(canonical).hexdigest()
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    summary = {
        "decision": report["decision"],
        "error": report.get("error"),
        "common_native_grid": report.get("common_native_grid"),
        "polarization_comparison": report.get("polarization_comparison"),
        "report_sha256_before_hash_field": report["report_sha256_before_hash_field"]
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False, default=str))
    return 0 if report["decision"] == "NATIVE_GRID_AND_COMMON_MASK_QA_COMPLETED_RADIOMETRIC_AND_SUBPIXEL_QA_STILL_REQUIRED" else 2


if __name__ == "__main__":
    raise SystemExit(main())
