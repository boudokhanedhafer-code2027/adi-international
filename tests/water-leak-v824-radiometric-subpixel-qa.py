#!/usr/bin/env python3
"""V8.24 read-only radiometric provenance and sub-pixel shift diagnostic.

Continues V8.23 on the exact same two Sentinel-1 RTC acquisitions and AOI.
Reads native VV/VH COG windows only. No reprojection, resampling, raster writes,
or GPS/leak inference. Cross-correlation is a diagnostic, not proof of
geolocation accuracy; temporal scene change and SAR speckle can bias it.
"""
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import planetary_computer
import rasterio
import requests
from rasterio.warp import transform_bounds
from rasterio.windows import from_bounds
from scipy.ndimage import gaussian_filter

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
COLLECTION = "sentinel-1-rtc"
BBOX = [-4.10, 5.37, -3.95, 5.50]
TARGETS = [
    {"label": "A", "date": "2026-11-11",
     "identity": "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E"},
    {"label": "B", "date": "2026-11-23",
     "identity": "S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A"},
]
OUT = Path("v824-radiometric-subpixel-qa.json")
HEADERS = {"User-Agent": "ADI-Water-Leak-Finder-V8.24-radiometric-subpixel-QA/1.0"}
REQUIRED_PROVENANCE_TERMS = ("gamma0", "gamma_0", "sigma0", "sigma_0", "beta0", "beta_0")
ANCILLARY_TERMS = ("anf", "incidence", "look", "layover", "shadow", "mask", "angle")


def stac_item(target):
    body = {
        "collections": [COLLECTION], "bbox": BBOX,
        "datetime": f"{target['date']}T00:00:00Z/{target['date']}T23:59:59Z",
        "limit": 100,
    }
    response = requests.post(STAC, json=body, headers=HEADERS, timeout=(20, 120))
    response.raise_for_status()
    features = response.json().get("features") or []
    hits = [x for x in features if (x.get("id") or "").startswith(target["identity"])]
    if len(hits) != 1:
        raise RuntimeError(f"{target['label']}: expected one RTC identity match, got {len(hits)}")
    return hits[0]


def compact_metadata(item, datasets):
    props = item.get("properties") or {}
    assets = item.get("assets") or {}
    searchable = json.dumps({"properties": props, "assets": {
        k: {x: v for x, v in a.items() if x != "href"} for k, a in assets.items()
    }}, ensure_ascii=False).lower()
    asset_keys = sorted(assets)
    ancillary_keys = [k for k in asset_keys if any(t in k.lower() for t in ANCILLARY_TERMS)]
    coefficient_terms = [t for t in REQUIRED_PROVENANCE_TERMS if t in searchable]
    return {
        "item_id": item.get("id"),
        "datetime": props.get("datetime"),
        "platform": props.get("platform"),
        "orbit_state": props.get("sat:orbit_state"),
        "relative_orbit": props.get("sat:relative_orbit"),
        "product_type": props.get("sar:product_type"),
        "polarizations": props.get("sar:polarizations"),
        "processing_software": props.get("processing:software"),
        "processing_version": props.get("processing:version"),
        "asset_keys": asset_keys,
        "ancillary_asset_keys_matching_geometry_or_calibration_terms": ancillary_keys,
        "explicit_backscatter_coefficient_terms_found": coefficient_terms,
        "stac_properties": {k: props[k] for k in sorted(props)
                            if any(t in k.lower() for t in
                                   ("calib", "radiom", "rtc", "noise", "dem", "incidence",
                                    "processing", "pixel_spacing", "proj:epsg"))},
        "cog_metadata": {},
    }


def metadata_for(src):
    return {
        "driver": src.driver, "crs": str(src.crs),
        "width": src.width, "height": src.height,
        "resolution": list(src.res), "dtype": list(src.dtypes),
        "nodata": src.nodata, "scales": list(src.scales),
        "offsets": list(src.offsets), "units": list(src.units),
        "dataset_tags": src.tags(),
        "band1_tags": src.tags(1),
        "image_structure": src.tags(ns="IMAGE_STRUCTURE"),
    }


def native_window(src, bounds):
    w = from_bounds(*bounds, transform=src.transform).round_offsets().round_lengths()
    if w.width <= 0 or w.height <= 0:
        raise RuntimeError("Empty native raster window")
    return w


def read_window(src, window):
    masked = src.read(1, window=window, masked=True)
    values = np.asarray(masked.data, dtype=np.float64)
    valid = (~np.ma.getmaskarray(masked)) & np.isfinite(values) & (values > 0)
    return values, valid


def subpixel_phase_shift(reference, moving, valid):
    """Estimate moving-image translation relative to reference, in pixels."""
    if valid.mean() < 0.95:
        return None
    a = np.log1p(np.maximum(reference, 0))
    b = np.log1p(np.maximum(moving, 0))
    # High-pass removes broad radiometric offsets; no image is shifted/resampled.
    a = a - gaussian_filter(a, sigma=3.0)
    b = b - gaussian_filter(b, sigma=3.0)
    a = np.where(valid, a, 0.0)
    b = np.where(valid, b, 0.0)
    a_std, b_std = a[valid].std(), b[valid].std()
    if a_std < 1e-8 or b_std < 1e-8:
        return None
    a = a / a_std
    b = b / b_std
    wy = np.hanning(a.shape[0])
    wx = np.hanning(a.shape[1])
    taper = wy[:, None] * wx[None, :]
    fa = np.fft.fft2(a * taper)
    fb = np.fft.fft2(b * taper)
    cross = fa * np.conj(fb)
    magnitude = np.abs(cross)
    cross /= np.maximum(magnitude, 1e-12)
    corr = np.abs(np.fft.ifft2(cross))
    py, px = np.unravel_index(np.argmax(corr), corr.shape)

    def parabola(left, center, right):
        denom = left - 2.0 * center + right
        if abs(denom) < 1e-12:
            return 0.0
        return float(0.5 * (left - right) / denom)

    dy_sub = parabola(corr[(py - 1) % corr.shape[0], px], corr[py, px],
                      corr[(py + 1) % corr.shape[0], px])
    dx_sub = parabola(corr[py, (px - 1) % corr.shape[1]], corr[py, px],
                      corr[py, (px + 1) % corr.shape[1]])
    dy = float(py if py <= corr.shape[0] // 2 else py - corr.shape[0]) + dy_sub
    dx = float(px if px <= corr.shape[1] // 2 else px - corr.shape[1]) + dx_sub
    peak = float(corr[py, px])
    sidelobes = corr.copy()
    for oy in range(-2, 3):
        for ox in range(-2, 3):
            sidelobes[(py + oy) % corr.shape[0], (px + ox) % corr.shape[1]] = 0
    background = float(np.mean(sidelobes))
    peak_ratio = peak / max(background, 1e-12)
    return {"dy_pixels": dy, "dx_pixels": dx, "peak_to_sidelobe_ratio": peak_ratio,
            "valid_fraction": float(valid.mean())}


def tile_diagnostics(a, b, va, vb, tile_size=240):
    common = va & vb
    results = []
    h, w = common.shape
    index = 0
    for y in range(0, h - tile_size + 1, tile_size):
        for x in range(0, w - tile_size + 1, tile_size):
            index += 1
            sl = np.s_[y:y + tile_size, x:x + tile_size]
            mask = common[sl]
            if mask.mean() < 0.98:
                continue
            result = subpixel_phase_shift(a[sl], b[sl], mask)
            if result is None:
                continue
            result.update({"tile": index, "row_off": y, "col_off": x})
            results.append(result)
    return results


def summarize_shifts(rows):
    if not rows:
        return {"usable_tiles": 0, "diagnostic_status": "NO_USABLE_TILES"}
    dx = np.array([r["dx_pixels"] for r in rows], dtype=float)
    dy = np.array([r["dy_pixels"] for r in rows], dtype=float)
    ratios = np.array([r["peak_to_sidelobe_ratio"] for r in rows], dtype=float)
    # The robust summaries are descriptive only; no registration correction is applied.
    medx, medy = float(np.median(dx)), float(np.median(dy))
    madx = float(np.median(np.abs(dx - medx)))
    mady = float(np.median(np.abs(dy - medy)))
    strong = int(np.sum(ratios >= 1.5))
    return {
        "usable_tiles": len(rows), "tiles_peak_ratio_at_least_1_5": strong,
        "median_dx_pixels": medx, "median_dy_pixels": medy,
        "median_abs_deviation_dx_pixels": madx,
        "median_abs_deviation_dy_pixels": mady,
        "median_peak_to_sidelobe_ratio": float(np.median(ratios)),
        "diagnostic_status": "CONSISTENT_LOW_SHIFT_INDICATOR" if
            len(rows) >= 6 and strong >= 6 and max(abs(medx), abs(medy), madx, mady) <= 0.20
            else "SHIFT_ESTIMATE_AMBIGUOUS_OR_INCONSISTENT",
        "interpretation_limit": "Phase-correlation estimates can be biased by temporal change, speckle, texture, and residual radiometry; this is not independent geolocation validation."
    }


def main():
    report = {
        "version": "V8.24-radiometric-subpixel-qa-1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "READ_ONLY_NATIVE_RASTER_METADATA_AND_PHASE_CORRELATION_DIAGNOSTIC",
        "provider": "Microsoft Planetary Computer STAC",
        "collection": COLLECTION, "aoi_bbox_epsg4326": BBOX,
        "targets": {}, "subpixel_diagnostics": {},
        "source_rasters_modified": False, "raster_resampling": False,
        "reprojection": False, "gps_candidates_created": False,
        "leak_diagnosis": False, "production_deployment": False,
        "main_branch_modified": False, "adi_commerce_modified": False,
        "radiometric_calibration_fully_validated": False,
        "subpixel_geometric_accuracy_fully_validated": False,
        "decision": "V824_AUDIT_INCOMPLETE_REVIEW_REQUIRED",
        "limitations": [
            "The catalog collection name and linear-intensity tags do not alone establish physical backscatter calibration provenance.",
            "No external calibration reference target or independent geolocation control points are used.",
            "Phase correlation is a diagnostic only and may respond to temporal scene changes or SAR speckle.",
            "No resampling, reprojection, raster write, GPS point generation, or leak classification is performed."
        ]
    }
    datasets, items = {}, {}
    try:
        for target in TARGETS:
            item = stac_item(target)
            items[target["label"]] = item
            report["targets"][target["label"]] = compact_metadata(item, {})
            for pol in ("vv", "vh"):
                asset = (item.get("assets") or {}).get(pol)
                if not asset or not asset.get("href"):
                    raise RuntimeError(f"{target['label']} missing {pol.upper()} COG")
                src = rasterio.open(planetary_computer.sign_url(asset["href"]))
                datasets[(target["label"], pol)] = src
                report["targets"][target["label"]]["cog_metadata"][pol.upper()] = metadata_for(src)

        crs_values = {str(src.crs) for src in datasets.values()}
        if len(crs_values) != 1:
            raise RuntimeError(f"CRS mismatch: {sorted(crs_values)}")
        crs = next(iter(datasets.values())).crs
        bounds = transform_bounds("EPSG:4326", crs, *BBOX, densify_pts=21)
        left = max(bounds[0], *(s.bounds.left for s in datasets.values()))
        bottom = max(bounds[1], *(s.bounds.bottom for s in datasets.values()))
        right = min(bounds[2], *(s.bounds.right for s in datasets.values()))
        top = min(bounds[3], *(s.bounds.top for s in datasets.values()))
        common_bounds = [left, bottom, right, top]
        windows = {k: native_window(s, common_bounds) for k, s in datasets.items()}
        transforms = {k: tuple(s.window_transform(windows[k])) for k, s in datasets.items()}
        shapes = {k: (int(windows[k].height), int(windows[k].width)) for k in datasets}
        aligned = (len({tuple(round(float(v), 8) for v in t) for t in transforms.values()}) == 1
                   and len(set(shapes.values())) == 1)
        report["native_window"] = {
            "crs": str(crs), "bounds_projected": common_bounds,
            "same_native_transform": aligned, "shapes": {str(k): list(v) for k, v in shapes.items()},
            "resampling_applied": False
        }
        if not aligned:
            report["decision"] = "NATIVE_GRID_ALIGNMENT_NOT_CONFIRMED_REVIEW_REQUIRED"
        else:
            for pol in ("vv", "vh"):
                a, va = read_window(datasets[("A", pol)], windows[("A", pol)])
                b, vb = read_window(datasets[("B", pol)], windows[("B", pol)])
                valid = va & vb
                tiles = tile_diagnostics(a, b, va, vb)
                report["subpixel_diagnostics"][pol.upper()] = {
                    "common_valid_pixels": int(valid.sum()),
                    "common_valid_fraction": float(valid.mean()),
                    "tile_estimates": tiles,
                    "summary": summarize_shifts(tiles)
                }

        # Explicit provenance check. Do not infer physical units from a collection label.
        coefficient_evidence = []
        ancillary_evidence = []
        for label, item in items.items():
            props = item.get("properties") or {}
            assets = item.get("assets") or {}
            text_blob = json.dumps({"properties": props, "assets": {
                k: {x: v for x, v in a.items() if x != "href"} for k, a in assets.items()
            }}, ensure_ascii=False).lower()
            coefficient_evidence.append(any(t in text_blob for t in REQUIRED_PROVENANCE_TERMS))
            ancillary_evidence.append(any(any(term in key.lower() for term in ANCILLARY_TERMS)
                                          for key in assets))
        report["radiometric_provenance_assessment"] = {
            "coefficient_or_radiometric_terms_found_by_target": {
                "A": coefficient_evidence[0], "B": coefficient_evidence[1]},
            "ancillary_geometry_or_calibration_assets_found_by_target": {
                "A": ancillary_evidence[0], "B": ancillary_evidence[1]},
            "explicit_calibration_provenance_complete": False,
            "reason": "The audited STAC/COG evidence is not independently sufficient to trace and certify the calibrated physical backscatter quantity and all processing lineage for these exact acquisitions."
        }
        summaries = [x["summary"] for x in report["subpixel_diagnostics"].values()]
        if aligned and len(summaries) == 2:
            report["decision"] = "SUBPIXEL_DIAGNOSTIC_COMPLETED_RADIOMETRIC_PROVENANCE_AND_INDEPENDENT_GEOLOCATION_VALIDATION_REQUIRED"
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {str(exc)[:2000]}"
        report["decision"] = "V824_AUDIT_INCOMPLETE_REVIEW_REQUIRED"
    finally:
        for src in datasets.values():
            try:
                src.close()
            except Exception:
                pass

    canonical = json.dumps(report, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    report["report_sha256_before_hash_field"] = hashlib.sha256(canonical).hexdigest()
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    print(json.dumps({
        "decision": report["decision"], "error": report.get("error"),
        "native_window": report.get("native_window"),
        "radiometric_provenance_assessment": report.get("radiometric_provenance_assessment"),
        "subpixel_summaries": {k: v.get("summary") for k, v in report.get("subpixel_diagnostics", {}).items()},
        "report_sha256_before_hash_field": report["report_sha256_before_hash_field"]
    }, indent=2, ensure_ascii=False, default=str))
    return 0 if report["decision"] == "SUBPIXEL_DIAGNOSTIC_COMPLETED_RADIOMETRIC_PROVENANCE_AND_INDEPENDENT_GEOLOCATION_VALIDATION_REQUIRED" else 2


if __name__ == "__main__":
    raise SystemExit(main())
