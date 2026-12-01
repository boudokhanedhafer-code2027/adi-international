#!/usr/bin/env python3
"""V8.13 Sentinel-1 A/B pair preflight for Abobo. No leak claims or GPS output."""
import json
import math
import os
import sys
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
    token_response = requests.get(TOKEN, timeout=45)
    token_response.raise_for_status()
    token = token_response.json().get("token")
    if not token:
        fail("jeton SAS absent")
    reports = {}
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
    result = {
        "version": "V8.13-preflight",
        "area": "Abobo, Abidjan, Côte d'Ivoire",
        "period": {"start": START, "end": END},
        "pair": [{"id": a["id"], "datetime": a["datetime"]}, {"id": b["id"], "datetime": b["datetime"]}],
        "raster_metadata": reports,
        "quantitative_comparison_enabled": False,
        "gps_candidates_enabled": False,
        "reason": "Preflight only. Integer-pixel lattice overlap may be established, but radiometric calibration, temporal co-registration accuracy, robust change validation and independent field truth are not established by this check.",
    }
    with open("v813-preflight.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print("REPORT: v813-preflight.json")
    print("SAFETY: no leakage diagnosis and no GPS candidate generated.")

if __name__ == "__main__":
    main()
