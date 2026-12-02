#!/usr/bin/env python3
"""Conservative derived-index QA from the preserved V8.13 real-pixel report.
Descriptive calculations only: no leak inference, candidate GPS or map markers.
"""
import json, math, sys
from collections import Counter

SOURCE = "v813-point-raster-pixel-qa-35629417-10787255.json"
OUT = "v813-point-derived-index-qa-35629417-10787255.json"

def finite(values):
    return [float(v) for row in values for v in row
            if v is not None and math.isfinite(float(v))]

def stats(values):
    x = sorted(finite(values) if values and isinstance(values[0], list) else
               [v for v in values if v is not None and math.isfinite(float(v))])
    if not x:
        return {"valid_pixels": 0}
    n = len(x)
    return {"valid_pixels": n, "min": x[0], "median": x[n//2] if n % 2 else
            (x[n//2-1]+x[n//2])/2, "mean": sum(x)/n, "max": x[-1]}

def main():
    with open(SOURCE, encoding="utf-8") as f:
        src = json.load(f)
    report = {
      "project": "ADI WATER LEAK FINDER",
      "module": "V8.13 descriptive derived-index QA",
      "source_report": SOURCE,
      "status": "DERIVED_QA_COMPLETED",
      "guardrails": [
        "NDVI is a surface spectral index, not a water-leak detector.",
        "SCL is 20 m while B04/B08 are 10 m; SCL counts are reported separately and are not used as a pixel-perfect mask.",
        "Sentinel-1 median differences are descriptive only; acquisitions are from different platforms and cross-date radiometric consistency is not proven.",
        "No candidate GPS, leak score, valve inference, or map marker is generated."
      ],
      "sentinel2": {},
      "sentinel1": {}
    }
    s2 = next((c for c in src.get("collections", [])
               if c.get("collection") == "sentinel-2-l2a" and c.get("status") == "PIXEL_WINDOWS_READ"), None)
    if s2:
        b = s2["bands"]
        red = b["B04"]["samples"]
        nir = b["B08"]["samples"]
        ndvi = []
        for rr, nn in zip(red, nir):
            row = []
            for r, n in zip(rr, nn):
                if r is None or n is None or (n+r) == 0:
                    row.append(None)
                else:
                    row.append((n-r)/(n+r))
            ndvi.append(row)
        scl = [v for row in b["SCL"]["samples"] for v in row if v is not None]
        report["sentinel2"] = {
          "item_id": s2.get("item_id"),
          "datetime": s2.get("datetime"),
          "ndvi": {"formula": "(B08-B04)/(B08+B04)", "grid_resolution_m": 10,
                   "stats": stats(ndvi), "samples": ndvi},
          "scl_20m_class_counts": {str(k): v for k,v in sorted(Counter(int(v) for v in scl).items())},
          "scl_resolution_m": 20,
          "scl_mask_applied_to_ndvi": False
        }
    else:
        report["sentinel2"] = {"status": "NOT_AVAILABLE_IN_SOURCE_REPORT"}
    s1 = next((c for c in src.get("collections", [])
               if c.get("collection") == "sentinel-1-rtc" and c.get("status") == "PIXEL_WINDOWS_READ"), None)
    if s1 and len(s1.get("acquisitions", [])) >= 2:
        a, b = s1["acquisitions"][:2]
        desc = {"acquisition_a": {"id": a.get("item_id"), "datetime": a.get("datetime"), "platform": a.get("platform")},
                "acquisition_b": {"id": b.get("item_id"), "datetime": b.get("datetime"), "platform": b.get("platform")},
                "bands": {}}
        for pol in ("vv", "vh"):
            va = a["bands"][pol]["stats"].get("median")
            vb = b["bands"][pol]["stats"].get("median")
            if va is not None and vb is not None and va != 0:
                desc["bands"][pol] = {"median_a": va, "median_b": vb,
                    "relative_difference_percent_b_vs_a": (vb-va)/va*100}
        report["sentinel1"] = desc
    else:
        report["sentinel1"] = {"status": "TWO_READABLE_ACQUISITIONS_NOT_AVAILABLE"}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2, allow_nan=False)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    if report["sentinel2"].get("ndvi", {}).get("stats", {}).get("valid_pixels", 0) == 0:
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())
