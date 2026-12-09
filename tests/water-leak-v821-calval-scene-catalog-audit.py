#!/usr/bin/env python3
"""V8.21 read-only audit of the OPERA-Cal-Val RTC Sentinel-1 scene-ID catalog.

This checks whether target acquisition dates/IDs occur in the published scene list.
It does not download or validate RTC rasters, certify calibration/geolocation, or
infer leaks. No coordinates or GPS candidates are generated.
"""
import csv, hashlib, io, json, re, sys
from datetime import datetime, timezone
from pathlib import Path
import requests

SOURCE = "https://raw.githubusercontent.com/OPERA-Cal-Val/calval-RTC/main/OPERA-RTC_CalVal_S1_Scene_IDs.csv"
OUT = Path("v821-calval-scene-catalog-audit.json")
TARGET_DATES = ("20261111", "20261123")
TARGET_TERMS = ("T037-078371-IW2", "T037-078370-IW2")
TIMEOUT = (20, 120)
MAX_BYTES = 20 * 1024 * 1024

def main():
    report = {
        "version": "V8.21-calval-scene-catalog-audit-1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "READ_ONLY_SCENE_ID_CATALOG_COMPARISON",
        "source": SOURCE,
        "source_retrieved": False,
        "http_status": None,
        "source_bytes": 0,
        "source_sha256": None,
        "csv_rows_scanned": 0,
        "scene_ids_scanned": 0,
        "target_date_hits": [],
        "target_identifier_hits": [],
        "sites_in_catalog": [],
        "decision": "CATALOG_AUDIT_INCOMPLETE",
        "safety_gates": {
            "source_rasters_modified": False,
            "resampling": "NONE",
            "gps_candidates_enabled": False,
            "leak_diagnosis_enabled": False,
            "production_deployment": False,
            "main_branch_modified": False,
            "adi_international_commerce_modified": False
        },
        "limitations": [
            "The catalog is a reference scene-ID list, not proof that a target RTC raster was acquired or processed.",
            "A date or identifier match is only a catalog cross-reference, not scene-specific calibration or geolocation validation.",
            "The catalog's listed validation sites do not establish coverage of Abobo or any other target area unless explicitly listed.",
            "No raster pixels, radiometric calibration, geometric co-registration, or common-pixel overlap are evaluated.",
            "No coordinates, leak findings, or GPS candidates are generated."
        ]
    }
    try:
        response = requests.get(SOURCE, timeout=TIMEOUT, headers={"User-Agent": "ADI-WLF-V8.21-read-only-catalog-audit"})
        report["http_status"] = response.status_code
        response.raise_for_status()
        content = response.content
        if len(content) > MAX_BYTES:
            raise ValueError("CSV exceeds configured safety size limit")
        if not content or b"\x00" in content[:4096]:
            raise ValueError("Response is empty or does not look like a text CSV")
        report["source_bytes"] = len(content)
        report["source_sha256"] = hashlib.sha256(content).hexdigest()
        text = content.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text, newline=""))
        required = {"Site", "Orbit_Direction", "Orbital_Path", "CalVal_Module", "S1_Scene_IDs"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            raise ValueError("CSV schema does not contain the expected scene-catalog columns")
        dates = {d: [] for d in TARGET_DATES}
        terms = {t: [] for t in TARGET_TERMS}
        sites = set()
        for row_num, row in enumerate(reader, start=2):
            report["csv_rows_scanned"] += 1
            site = (row.get("Site") or "").strip()
            if site:
                sites.add(site)
            scene_blob = row.get("S1_Scene_IDs") or ""
            for scene in [x.strip() for x in scene_blob.split(",") if x.strip()]:
                report["scene_ids_scanned"] += 1
                for date in TARGET_DATES:
                    if date in scene:
                        dates[date].append({"row": row_num, "site": site, "scene_id": scene})
                for term in TARGET_TERMS:
                    if term.lower() in scene.lower():
                        terms[term].append({"row": row_num, "site": site, "scene_id": scene})
        report["sites_in_catalog"] = sorted(sites)
        report["target_date_hits"] = [{"date": k, "matches": v} for k, v in dates.items()]
        report["target_identifier_hits"] = [{"identifier": k, "matches": v} for k, v in terms.items()]
        report["source_retrieved"] = True
        report["decision"] = "CATALOG_RETRIEVED_TARGET_MATCHES_FOUND_REVIEW_REQUIRED" if any(dates.values()) or any(terms.values()) else "CATALOG_RETRIEVED_NO_TARGET_MATCH_REVIEW_REQUIRED"
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
    report["summary"] = {
        "source_retrieved": report["source_retrieved"],
        "http_status": report["http_status"],
        "csv_rows_scanned": report["csv_rows_scanned"],
        "scene_ids_scanned": report["scene_ids_scanned"],
        "target_date_matches": sum(len(x["matches"]) for x in report["target_date_hits"]),
        "target_identifier_matches": sum(len(x["matches"]) for x in report["target_identifier_hits"]),
        "sites_in_catalog": report["sites_in_catalog"],
        "scene_specific_validation_certified": False
    }
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"decision": report["decision"], "summary": report["summary"], "error": report.get("error"), "source_sha256": report["source_sha256"]}, indent=2, ensure_ascii=False))
    return 0 if report["source_retrieved"] and report["csv_rows_scanned"] > 0 else 2

if __name__ == "__main__":
    raise SystemExit(main())
