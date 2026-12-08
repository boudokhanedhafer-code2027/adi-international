#!/usr/bin/env python3
"""Read-only discovery of OPERA RTC-S1 quality-mask assets and metadata.

This stage inventories only catalogue-referenced assets. It does not claim a
mask is valid/applied, does not modify rasters, and never creates GPS candidates.
"""
import importlib.util, json, re
from datetime import datetime, timezone
from pathlib import Path

BASE = Path("tests/water-leak-v813-asf-opera-native-raster-auth-qa.py")
OUT = Path("v813-opera-quality-mask-discovery.json")
spec = importlib.util.spec_from_file_location("base_qa", BASE)
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)

MASK_TERMS = ("mask", "layover", "shadow", "static", "rfi", "noise", "valid", "quality", "water", "land")
report = {
    "version": "V8.13-OPERA-quality-mask-discovery-1.0",
    "generated_at_utc": None,
    "source": "ASF catalogue / NASA OPERA RTC-S1",
    "mode": "READ_ONLY_CATALOGUE_ASSET_INVENTORY",
    "gps_candidates_enabled": False,
    "leak_diagnosis_enabled": False,
    "mask_application_performed": False,
    "products": [],
    "decision": "NOT_STARTED",
}

def props(row):
    return row.get("properties", row) if isinstance(row, dict) else {}

def basename(value):
    s = str(value).split("?", 1)[0].rstrip("/")
    return s.rsplit("/", 1)[-1][:240]

def collect_assets(p):
    found = []
    opera = p.get("opera") or {}
    for key in ("additionalUrls", "additional_urls", "assets", "links"):
        val = opera.get(key) if isinstance(opera, dict) else None
        if val is None:
            val = p.get(key)
        if isinstance(val, list):
            for item in val:
                if isinstance(item, str):
                    found.append({"source_field": key, "name": basename(item), "url_present": True})
                elif isinstance(item, dict):
                    href = item.get("href") or item.get("url") or item.get("URL")
                    name = item.get("title") or item.get("name") or (basename(href) if href else None)
                    found.append({"source_field": key, "name": str(name)[:240] if name else None,
                                  "url_present": bool(href), "roles": item.get("roles"),
                                  "type": item.get("type") or item.get("mediaType")})
        elif isinstance(val, dict):
            for name, item in val.items():
                href = item.get("href") or item.get("url") if isinstance(item, dict) else item if isinstance(item, str) else None
                found.append({"source_field": key, "name": str(name)[:240],
                              "url_present": bool(href),
                              "type": item.get("type") if isinstance(item, dict) else None})
    return found

def main():
    rows = base.fetch_catalogue()
    report["catalogue_result_count"] = len(rows)
    compact = [base.compact(row) for row in rows]
    target_dates = {"2026-11-11", "2026-11-23"}
    for burst in base.BURSTS:
        matches = []
        for raw, item in zip(rows, compact):
            if (item.get("burst_id") == burst and item.get("platform") == "Sentinel-1C"
                and str(item.get("direction", "")).upper() == "DESCENDING"
                and str(item.get("relative_orbit")) == "37"
                and str(item.get("start_time", ""))[:10] in target_dates):
                p = props(raw)
                assets = collect_assets(p)
                names = [a.get("name") or "" for a in assets]
                mask_assets = [a for a in assets if any(term in (a.get("name") or "").lower() for term in MASK_TERMS)]
                matches.append({
                    "product_name": item.get("name"),
                    "acquisition_time": item.get("start_time"),
                    "burst_id": burst,
                    "platform": item.get("platform"),
                    "direction": item.get("direction"),
                    "relative_orbit": item.get("relative_orbit"),
                    "polarization": item.get("polarization"),
                    "catalogue_property_keys": sorted(str(k) for k in p.keys()),
                    "opera_metadata_keys": sorted(str(k) for k in (p.get("opera") or {}).keys()) if isinstance(p.get("opera"), dict) else [],
                    "asset_count_discovered": len(assets),
                    "asset_names": names,
                    "mask_related_asset_candidates": mask_assets,
                    "mask_candidate_count": len(mask_assets),
                })
        report["products"].append({"burst_id": burst, "matching_product_count": len(matches), "acquisitions": matches})
    all_products = [x for b in report["products"] for x in b["acquisitions"]]
    mask_count = sum(p["mask_candidate_count"] for p in all_products)
    expected = len(base.BURSTS) * 2
    if len(all_products) == expected and mask_count:
        report["decision"] = "MASK_RELATED_ASSETS_DISCOVERED_REQUIRES_SCHEMA_AND_PIXEL_VALIDATION"
    elif len(all_products) == expected:
        report["decision"] = "NO_MASK_ASSETS_IDENTIFIED_IN_CATALOGUE_FIELDS_REQUIRES_PRODUCT_SPEC_REVIEW"
    else:
        report["decision"] = "INCOMPLETE_ACQUISITION_OR_ASSET_DISCOVERY"
    report["summary"] = {
        "expected_products": expected,
        "products_found": len(all_products),
        "mask_related_asset_candidates": mask_count,
        "mask_application_performed": False,
    }
    report["limitations"] = [
        "Filename keyword matches are discovery hints, not proof of mask semantics.",
        "No mask raster was downloaded, decoded, or applied in this stage.",
        "Catalogue fields may omit ancillary assets; absence here does not prove absence from the product specification.",
        "Mask bit definitions, valid classes, georeferencing, and alignment require authoritative product documentation and pixel-level QA.",
        "No independent radiometric calibration or absolute geolocation certification is performed.",
        "No leak diagnosis and no GPS candidate coordinates are produced.",
    ]
    return 0

if __name__ == "__main__":
    code = 2
    try:
        code = main()
    except Exception as exc:
        report["decision"] = "DISCOVERY_FAILED"
        report["error"] = {"type": type(exc).__name__, "message": str(exc)[:1500]}
    finally:
        report["generated_at_utc"] = datetime.now(timezone.utc).isoformat()
        OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(json.dumps(report, indent=2, ensure_ascii=False))
    raise SystemExit(code)
