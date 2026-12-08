#!/usr/bin/env python3
"""V8.13.9 read-only exact-scene membership check against the official OPERA RTC-S1 CalVal ZIP.

This audit first regenerates the V8.13.8 acquisition inventory, then downloads the
public JPL/ASF CalVal archive and searches its archive members for exact product
identifiers. It never infers a scene-level certification from aggregate statistics.
No raster edits, resampling, GPS candidates, leak diagnosis, or deployment.
"""
import hashlib
import importlib.util
import json
import re
import sys
import time
import zipfile
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

import requests

BASE_SCRIPT = Path("tests/water-leak-v8138-acquisition-validation-applicability.py")
OUT = Path("v8139-official-calval-database-audit.json")
CALVAL_URL = "https://cumulus.asf.alaska.edu/PUBLIC/DATA/OPERA/OPERA_RTC_CalvalDatabase.zip"
MAX_MEMBER_BYTES = 250 * 1024 * 1024

def load_and_run_base():
    spec = importlib.util.spec_from_file_location("v8138_base", BASE_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    code = module.main()
    report_path = Path("v8138-acquisition-validation-applicability.json")
    if not report_path.exists():
        raise RuntimeError("V8.13.8 did not produce its acquisition inventory")
    return code, json.loads(report_path.read_text(encoding="utf-8"))

def download_archive():
    headers = {"User-Agent": "ADI-Water-Leak-Finder-read-only-validation-audit/8.13.9"}
    last_error = None
    for attempt in range(3):
        try:
            response = requests.get(CALVAL_URL, headers=headers, timeout=(30, 180))
            response.raise_for_status()
            payload = response.content
            if not payload.startswith(b"PK\\x03\\x04"):
                raise ValueError("Downloaded response is not a ZIP archive")
            return payload, None, response.status_code
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt < 2:
                time.sleep(3 * (attempt + 1))
    return None, last_error, None

def main():
    base_code, base = load_and_run_base()
    products = base.get("acquisition_level_checks", [])
    archive_bytes, download_error, http_status = download_archive()
    archive_inventory = []
    exact_matches = []
    partial_evidence = []
    archive_sha256 = None
    archive_size = None

    if archive_bytes is not None:
        archive_size = len(archive_bytes)
        archive_sha256 = hashlib.sha256(archive_bytes).hexdigest()
        with zipfile.ZipFile(BytesIO(archive_bytes)) as zf:
            members = [x for x in zf.infolist() if not x.is_dir()]
            archive_inventory = [
                {"path": x.filename, "uncompressed_bytes": x.file_size,
                 "compressed_bytes": x.compress_size}
                for x in members
            ]
            for product in products:
                full_name = str(product.get("product_name") or "")
                burst = str(product.get("burst_id") or "")
                date = str(product.get("acquisition_date") or "")
                candidates = []
                for info in members:
                    if info.file_size > MAX_MEMBER_BYTES:
                        continue
                    try:
                        raw = zf.read(info)
                    except Exception:
                        continue
                    # Search raw bytes so text tables and embedded ASCII metadata are both covered.
                    full_bytes = full_name.encode("utf-8")
                    if full_name and full_bytes.lower() in raw.lower():
                        candidates.append({"archive_member": info.filename,
                                           "match_type": "EXACT_FULL_PRODUCT_IDENTIFIER"})
                    # Partial context is reported separately and never counts as an exact match.
                    if burst and burst.encode("utf-8").lower() in raw.lower() and date.encode("ascii") in raw:
                        partial_evidence.append({
                            "product_name": full_name,
                            "archive_member": info.filename,
                            "burst_and_date_co_occurrence": True,
                            "counts_as_exact_product_match": False
                        })
                exact_matches.append({
                    "product_name": full_name,
                    "exact_match_found": bool(candidates),
                    "matches": candidates
                })

    exact_count = sum(1 for x in exact_matches if x["exact_match_found"])
    archive_retrieved = archive_bytes is not None
    all_exact = len(products) == 8 and exact_count == 8
    report = {
        "version": "V8.13.9-official-calval-database-audit-1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "READ_ONLY_OFFICIAL_CALVAL_ARCHIVE_MEMBERSHIP_AUDIT",
        "calval_source": CALVAL_URL,
        "archive_retrieved": archive_retrieved,
        "http_status": http_status,
        "download_error": download_error,
        "archive_size_bytes": archive_size,
        "archive_sha256": archive_sha256,
        "archive_members": archive_inventory,
        "acquisition_inventory_source_decision": base.get("decision"),
        "products_checked": len(products),
        "exact_product_identifier_matches": exact_matches,
        "partial_burst_date_cooccurrence_evidence": partial_evidence,
        "summary": {
            "official_archive_downloaded": archive_retrieved,
            "archive_members_inspected": len(archive_inventory),
            "products_with_exact_full_identifier_match": exact_count,
            "all_eight_exact_products_found": all_exact,
            "aggregate_JPL_validation_is_not_scene_specific": True,
            "scene_specific_accuracy_certified_by_this_audit": False
        },
        "decision": (
            "ALL_EIGHT_EXACT_PRODUCT_IDENTIFIERS_FOUND_REVIEW_REQUIRED"
            if all_exact else
            "CALVAL_ARCHIVE_RETRIEVED_EXACT_SCENE_MATCHES_NOT_ESTABLISHED"
            if archive_retrieved else
            "CALVAL_ARCHIVE_DOWNLOAD_FAILED_MEMBERSHIP_NOT_CHECKED"
        ),
        "interpretation": [
            "Only an exact full product identifier match is counted as an exact membership hit.",
            "A burst/date co-occurrence is contextual evidence only; it is not a granule-level validation certificate.",
            "Absence of an exact string match does not prove the acquisition is unvalidated; the database may use a different identifier or schema.",
            "The aggregate JPL RTC-S1 product-family statistics cannot be transferred to these eight acquisitions as individual certificates.",
            "This audit does not establish radiometric calibration, QA field units, or absolute geolocation accuracy for the Abobo acquisitions."
        ],
        "safety_gates": {
            "source_rasters_modified": False,
            "resampling": "NONE",
            "gps_candidates_enabled": False,
            "leak_diagnosis_enabled": False,
            "production_deployment": False,
            "main_branch_modified": False,
            "adi_international_commerce_modified": False
        }
    }
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    # A successful workflow means the audit/report ran; evidence decision remains explicit.
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
