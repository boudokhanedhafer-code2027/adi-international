#!/usr/bin/env python3
"""V8.13 Sentinel-1 A/B pair preflight for Abobo. No leak claims or GPS output."""
import json
import math
import os
import sys
import time
from datetime import datetime, timezone

import requests
import rasterio

BBOX = [-4.10, 5.37, -3.95, 5.50]
START = os.getenv("START", "2026-09-01T00:00:00Z")
END = os.getenv("END", datetime.now(timezone.utc).strftime("%Y-%m-%dT23:59:59Z"))
STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
TOKEN = "https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel-1-rtc"

def fail(message):
    print("BLOCKED:", message)
    sys.exit(2)

def get_sas_token(max_attempts=5):
    """Retry transient Microsoft Planetary Computer token failures, then fail clearly."""
    last_error = None
    for attempt in range(1, max_attempts + 1):
        try:
            response = requests.get(TOKEN, timeout=45)
            if response.status_code in (429, 502, 503, 504):
                retry_after = response.headers.get("Retry-After")
                delay = min(30, int(retry_after)) if retry_after and retry_after.isdigit() else min(30, 2 ** attempt)
                last_error = RuntimeError(f"HTTP {response.status_code} from SAS token endpoint")
                if attempt < max_attempts:
                    print(f"SAS token transient HTTP {response.status_code}; retry {attempt}/{max_attempts-1} in {delay}s")
                    time.sleep(delay)
                    continue
            response.raise_for_status()
            token = response.json().get("token")
            if not token:
                raise RuntimeError("jeton SAS absent dans la réponse")
            print(f"SAS token obtained on attempt {attempt}/{max_attempts}")
            return token
        except (requests.RequestException, ValueError, RuntimeError) as exc:
            last_error = exc
            if attempt < max_attempts:
                delay = min(30, 2 ** attempt)
                print(f"SAS token request failed ({exc}); retry {attempt}/{max_attempts-1} in {delay}s")
                time.sleep(delay)
    raise RuntimeError(f"jeton SAS indisponible après {max_attempts} tentatives: {last_error}")

def write_blocked_report(pair, reason, reports=None):
    result = {
        "version": "V8.13-common-pixel-validation",
        "area": "Abobo, Abidjan, Côte d'Ivoire",
        "period": {"start": START, "end": END},
        "pair": ([{"id": x["id"], "datetime": x["datetime"]} for x in pair] if pair else []),
        "raster_metadata": reports or {},
        "common_pixel_validation": {},
        "status": "BLOCKED",
        "blocker": str(reason),
        "quantitative_comparison_enabled": False,
        "gps_candidates_enabled": False,
        "reason": "Preflight interrompu avant validation complète; aucune preuve de fuite et aucun candidat GPS.",
    }
    with open("v813-preflight.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print("BLOCKED REPORT: v813-preflight.json")

def get_meta(item):
    p = item.get("properties", {})
    return {
        "id": item.get("id"),
        "datetime": p.get("datetime"),
        "platform": (p.get("platform") or p.get("constellation") or "").lower(),
        "orbit_state": p.get("sat:orbit_state"),
        "relative_orbit": p.get("sat:relative_orbit") or p.get("sat:relative_orbit_number"),
        "instrument_mode": p.get("sar:instrument_mode"),
        "product_type": p.get("sar:product_type"),
        "polarizations": sorted(p.get("sar:polarizations") or []),
        "incidence_angle": p.get("sar:incidence_angle"),
        "vv": item.get("assets", {}).get("vv", {}).get("href"),
        "vh": item.get("assets", {}).get("vh", {}).get("href"),
    }

def compatible(a, b):
    keys = ("platform", "orbit_state", "relative_orbit", "instrument_mode", "product_type", "polarizations")
    return all(a.get(k) not in (None, "", []) and a.get(k) == b.get(k) for k in keys)

def open_asset(href, token):
    clean = href.split("?", 1)[0]
    signed = clean + "?" + token if ".blob.core.windows.net/" in clean else href
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                      GDAL_HTTP_MAX_RETRY="2",
                      GDAL_HTTP_RETRY_DELAY="1",
                      CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.tiff"):
        with rasterio.open(signed) as ds:
            if not ds.crs:
                raise RuntimeError("CRS absent")
            if ds.width < 2 or ds.height < 2:
                raise RuntimeError("dimensions invalides")
            t = ds.transform
            meta = {
                "crs": str(ds.crs), "width": ds.width, "height": ds.height,
                "transform": [t.a, t.b, t.c, t.d, t.e, t.f],
                "resolution": [math.hypot(t.a, t.d), math.hypot(t.b, t.e)],
                "nodata": ds.nodata, "dtype": ds.dtypes[0],
                "bounds": [ds.bounds.left, ds.bounds.bottom, ds.bounds.right, ds.bounds.top],
                "sample": [float(x) for x in ds.read(1, window=((0, min(16, ds.height)), (0, min(16, ds.width)))).ravel()[:16]],
            }
    return meta

def validate_common_ab_pixels(a, b, token, reports):
    """Read the same projected Abobo footprint on the common integer pixel lattice."""
    import numpy as np
    from rasterio.warp import transform_bounds
    from rasterio.windows import Window, from_bounds

    validation = {}
    for pol in ("vv", "vh"):
        if pol not in reports or not reports[pol]["A"].get("integer_pixel_lattice_aligned"):
            validation[pol] = {"status": "BLOCKED", "reason": "common pixel lattice not established"}
            continue
        clean_a = a[pol].split("?", 1)[0]
        clean_b = b[pol].split("?", 1)[0]
        signed_a = clean_a + "?" + token if ".blob.core.windows.net/" in clean_a else a[pol]
        signed_b = clean_b + "?" + token if ".blob.core.windows.net/" in clean_b else b[pol]
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                          GDAL_HTTP_MAX_RETRY="2",
                          GDAL_HTTP_RETRY_DELAY="1",
                          CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.tiff"):
            with rasterio.open(signed_a) as da, rasterio.open(signed_b) as db:
                ma, mb = reports[pol]["A"], reports[pol]["B"]
                shift = ma["B_to_A_pixel_shift"]
                cs, rs = int(round(shift[0])), int(round(shift[1]))
                projected = transform_bounds("EPSG:4326", da.crs, *BBOX, densify_pts=21)
                w = from_bounds(*projected, transform=da.transform)
                # Intersect the Abobo window with the true A/B raster overlap.
                # cs/rs are the measured B-to-A integer pixel offsets; never use a fixed shift.
                col0 = max(0, cs, int(math.floor(w.col_off)))
                row0 = max(0, rs, int(math.floor(w.row_off)))
                col1 = min(da.width, cs + db.width, int(math.ceil(w.col_off + w.width)))
                row1 = min(da.height, rs + db.height, int(math.ceil(w.row_off + w.height)))
                width, height = col1-col0, row1-row0
                if width <= 0 or height <= 0:
                    validation[pol] = {"status": "BLOCKED", "reason": "Abobo bbox has no raster overlap"}
                    continue
                win_a = Window(col0, row0, width, height)
                win_b = Window(col0-cs, row0-rs, width, height)
                aa = da.read(1, window=win_a, masked=True)
                bb = db.read(1, window=win_b, masked=True)
                va = np.asarray(aa.data, dtype=np.float64)
                vb = np.asarray(bb.data, dtype=np.float64)
                valid = (~np.ma.getmaskarray(aa)) & (~np.ma.getmaskarray(bb)) & np.isfinite(va) & np.isfinite(vb)
                count = int(valid.sum())
                total = int(valid.size)
                if count == 0:
                    validation[pol] = {"status": "BLOCKED", "reason": "no paired valid pixels in Abobo window",
                                       "window_shape": [height, width], "valid_pixels": 0}
                    continue
                av, bv = va[valid], vb[valid]
                delta = av - bv
                # Deterministic subset only for correlation to keep memory and runtime bounded.
                step = max(1, count // 100000)
                ac, bc = av[::step], bv[::step]
                corr = float(np.corrcoef(ac, bc)[0, 1]) if len(ac) > 1 and np.std(ac) > 0 and np.std(bc) > 0 else None
                med_delta = float(np.median(delta))
                mad_delta = float(np.median(np.abs(delta-med_delta)))
                validation[pol] = {
                    "status": "MEASURED_RAW_PIXELS_NOT_LEAK_EVIDENCE",
                    "projected_crs": str(da.crs),
                    "abobo_bbox_epsg4326": BBOX,
                    "window_shape_rows_cols": [height, width],
                    "total_pixels_in_window": total,
                    "paired_valid_pixels": count,
                    "paired_valid_fraction": round(count/total, 6),
                    "A_raw_percentiles_p05_p50_p95": [float(x) for x in np.percentile(av, [5,50,95])],
                    "B_raw_percentiles_p05_p50_p95": [float(x) for x in np.percentile(bv, [5,50,95])],
                    "A_minus_B_raw_percentiles_p05_p50_p95": [float(x) for x in np.percentile(delta, [5,50,95])],
                    "A_minus_B_raw_median": med_delta,
                    "A_minus_B_raw_mad": mad_delta,
                    "sampled_raw_pixel_correlation": corr,
                    "A_band_units": list(da.units) if da.units else None,
                    "B_band_units": list(db.units) if db.units else None,
                    "A_band_tags": da.tags(1),
                    "B_band_tags": db.tags(1),
                    "interpretation": "Descriptive comparison of stored raster values on the common projected grid only; no radiometric normalization, image tie-point co-registration assessment, leak classification, or GPS candidate generation."
                }
                print(pol.upper(), "ABOBO_COMMON_PIXEL_VALIDATION:", json.dumps(validation[pol], ensure_ascii=False))
    return validation

def main():
    print("V8.13 PREFLIGHT — Abobo —", START, "→", END)
    response = requests.post(STAC, json={
        "collections": ["sentinel-1-rtc"], "bbox": BBOX,
        "datetime": START + "/" + END, "limit": 100,
        "sortby": [{"field": "properties.datetime", "direction": "desc"}],
    }, timeout=90)
    response.raise_for_status()
    items = [get_meta(x) for x in response.json().get("features", [])]
    items = [x for x in items if x["datetime"] and (x["vv"] or x["vh"])]
    print("STAC scenes with VV/VH assets:", len(items))
    pairs = []
    for i, a in enumerate(items):
        for b in items[i+1:]:
            if a["datetime"] != b["datetime"] and compatible(a, b):
                # Avoid choosing two scenes only hours apart; seek at least 5 days.
                ta = datetime.fromisoformat(a["datetime"].replace("Z", "+00:00"))
                tb = datetime.fromisoformat(b["datetime"].replace("Z", "+00:00"))
                if abs((ta-tb).total_seconds()) >= 5*86400:
                    pairs.append((a, b))
    if not pairs:
        fail("aucune paire de dates distinctes compatible (plateforme, orbite, orbite relative, mode, produit, polarisations).")
    # Latest compatible pair; both acquisitions remain explicit in the report.
    pairs.sort(key=lambda pair: max(pair[0]["datetime"], pair[1]["datetime"]), reverse=True)
    a, b = pairs[0]
    print("PAIR A:", json.dumps({k:v for k,v in a.items() if k not in ("vv","vh")}, ensure_ascii=False))
    print("PAIR B:", json.dumps({k:v for k,v in b.items() if k not in ("vv","vh")}, ensure_ascii=False))
    reports = {}
    try:
        token = get_sas_token(max_attempts=5)
    except Exception as exc:
        write_blocked_report((a, b), f"Accès aux rasters impossible: {exc}", reports)
        fail(f"Accès aux rasters impossible: {exc}")
    for pol in ("vv", "vh"):
        if not a.get(pol) or not b.get(pol):
            print("POLARISATION", pol.upper(), "BLOCKED: asset absent dans A ou B")
            continue
        reports[pol] = {"A": open_asset(a[pol], token), "B": open_asset(b[pol], token)}
        ma, mb = reports[pol]["A"], reports[pol]["B"]
        ta, tb = ma["transform"], mb["transform"]
        same_lattice = ma["crs"] == mb["crs"] and all(abs(ta[i]-tb[i]) < 1e-9 for i in (0,1,3,4))
        col_shift = (tb[2]-ta[2])/ta[0] if same_lattice and ta[0] else float("nan")
        row_shift = (tb[5]-ta[5])/ta[4] if same_lattice and ta[4] else float("nan")
        integer_shift = same_lattice and abs(col_shift-round(col_shift)) < 1e-8 and abs(row_shift-round(row_shift)) < 1e-8
        if integer_shift:
            cs, rs = int(round(col_shift)), int(round(row_shift))
            c0, c1 = max(0, cs), min(ma["width"], cs+mb["width"])
            r0, r1 = max(0, rs), min(ma["height"], rs+mb["height"])
            overlap = {"columns": max(0,c1-c0), "rows": max(0,r1-r0),
                       "A_window": [c0,r0,c1-c0,r1-r0],
                       "B_window": [c0-cs,r0-rs,c1-c0,r1-r0]}
        else:
            overlap = None
        ma["B_to_A_pixel_shift"] = [round(col_shift,6), round(row_shift,6)] if same_lattice else None
        ma["integer_pixel_lattice_aligned"] = bool(integer_shift)
        ma["common_overlap_pixels"] = overlap
        print(pol.upper(), "INTEGER_PIXEL_LATTICE_ALIGNED:", bool(integer_shift))
        print(pol.upper(), "B_TO_A_PIXEL_SHIFT:", ma["B_to_A_pixel_shift"])
        print(pol.upper(), "COMMON_OVERLAP:", json.dumps(overlap))
        print(pol.upper(), "A_META:", json.dumps({k:v for k,v in ma.items() if k != "sample"}))
        print(pol.upper(), "B_META:", json.dumps({k:v for k,v in mb.items() if k != "sample"}))
    pixel_validation = validate_common_ab_pixels(a, b, token, reports)
    result = {
        "version": "V8.13-common-pixel-validation",
        "area": "Abobo, Abidjan, Côte d'Ivoire",
        "period": {"start": START, "end": END},
        "pair": [{"id": a["id"], "datetime": a["datetime"]}, {"id": b["id"], "datetime": b["datetime"]}],
        "raster_metadata": reports,
        "common_pixel_validation": pixel_validation,
        "quantitative_comparison_enabled": False,
        "gps_candidates_enabled": False,
        "reason": "Common-pixel descriptive validation only. This does not establish radiometric calibration, image tie-point co-registration accuracy, robust leak inference or independent field truth.",
    }
    with open("v813-preflight.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print("REPORT: v813-preflight.json")
    print("SAFETY: no leakage diagnosis and no GPS candidate generated.")

if __name__ == "__main__":
    main()
