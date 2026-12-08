#!/usr/bin/env python3
"""V8.13.8 acquisition-level applicability audit for OPERA RTC-S1 validation.
Re-runs the existing read-only V8.13.4 raster metadata audit, then checks
whether the eight selected products have the minimum traceable identifiers
and finite provider QA fields. JPL's public validation summary is recorded
as product-family evidence only; no individual granule is assumed validated.
No raster edits, resampling, GPS candidates, or leak diagnosis.
"""
import importlib.util
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path

BASE = Path("tests/water-leak-v8134-radiometric-geometric-audit.py")
OUT = Path("v8138-acquisition-validation-applicability.json")

JPL_EVIDENCE = {
    "source": "https://www.jpl.nasa.gov/go/opera/products/rtc-product/",
    "source_type": "official JPL product-family validation summary",
    "published_criteria": {
        "absolute_geolocation_accuracy": {
            "requirement": "less than 6 m for 80% of validation data considered",
            "reported_result": "100% of validation data met requirement"
        },
        "relative_geolocation_accuracy": {
            "requirement": "less than 6 m for 80% of validation data considered",
            "reported_result": "100% of validation data met requirement"
        },
        "terrain_flattening_performance": {
            "requirement": "less than 1 dB difference between foreslope and backslope for 80% of validation data considered",
            "reported_result": "100% of validation data met requirement"
        }
    },
    "calval_database": "https://cumulus.asf.alaska.edu/PUBLIC/DATA/OPERA/OPERA_RTC_CalvalDatabase.zip",
    "scope_warning": "These are aggregate RTC-S1 product-family validation results. This audit does not establish that any of the eight selected granules appears in the validation database or inherits a scene-specific accuracy result."
}

QA_KEYS = (
    "QA_GEOMETRIC_ACCURACY_BIAS_X",
    "QA_GEOMETRIC_ACCURACY_BIAS_Y",
    "QA_GEOMETRIC_ACCURACY_STDDEV_X",
    "QA_GEOMETRIC_ACCURACY_STDDEV_Y",
)
EXPECTED_DATES = {"2026-11-11", "2026-11-23"}
EXPECTED_BURSTS = {"T037-078371-IW2", "T037-078370-IW2"}
EXPECTED_POLS = {"VV", "VH"}

def load_base():
    spec = importlib.util.spec_from_file_location("v8134_acquisition_audit", BASE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

def finite_number(value):
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False

def main():
    base = load_base()
    base_code = base.main()
    prior = getattr(base, "report", {})
    products = prior.get("products", [])
    rows = []
    for p in products:
        product_name = str(p.get("provider_product_name") or "")
        qa = p.get("provider_geometric_accuracy_metadata_evidence", {})
        qa_values = {k: qa.get(k) for k in QA_KEYS}
        qa_finite = all(finite_number(v) for v in qa_values.values())
        acq = str(p.get("acquisition_time") or "")
        date = acq[:10]
        pol = str(p.get("polarization") or "").upper()
        burst_match = re.search(r"(T\\d{3}-\\d{6}-IW\\d)", product_name)
        burst = burst_match.group(1) if burst_match else None
        rows.append({
            "product_name": product_name,
            "acquisition_time": acq,
            "acquisition_date": date,
            "platform": p.get("platform"),
            "orbit_direction": p.get("orbit_direction"),
            "relative_orbit": p.get("relative_orbit"),
            "burst_id": burst,
            "polarization": pol,
            "product_version_visible_in_name": (product_name.rsplit("_", 1)[-1] if "_" in product_name else None),
            "georeferencing_metadata_pass": bool(p.get("georeferencing_metadata_pass")),
            "provider_qa_values": qa_values,
            "provider_qa_values_all_finite": qa_finite,
            "provider_qa_units_documented": False,
            "scene_specific_calval_database_match": "NOT_CHECKED",
            "scene_specific_absolute_accuracy_certified": False
        })

    grouped = {}
    for row in rows:
        key = (row["burst_id"], row["polarization"])
        grouped.setdefault(key, []).append(row)

    pair_checks = []
    for (burst, pol), members in sorted(grouped.items(), key=lambda x: str(x[0])):
        dates = sorted(x["acquisition_date"] for x in members)
        pair_checks.append({
            "burst_id": burst,
            "polarization": pol,
            "acquisition_dates": dates,
            "exactly_two_expected_dates_present": len(members) == 2 and set(dates) == EXPECTED_DATES,
            "both_qa_records_finite": len(members) == 2 and all(x["provider_qa_values_all_finite"] for x in members),
            "both_georeferencing_metadata_pass": len(members) == 2 and all(x["georeferencing_metadata_pass"] for x in members),
            "scene_specific_calval_match": "NOT_CHECKED"
        })

    identifiers_complete = (
        len(rows) == 8
        and all(x["product_name"] and x["acquisition_date"] in EXPECTED_DATES for x in rows)
        and all(x["burst_id"] in EXPECTED_BURSTS for x in rows)
        and all(x["polarization"] in EXPECTED_POLS for x in rows)
        and all(x["platform"] == "Sentinel-1C" for x in rows)
        and all(str(x["relative_orbit"]) == "37" for x in rows)
        and all(str(x["orbit_direction"]).upper() == "DESCENDING" for x in rows)
    )
    pair_structure_complete = (
        len(pair_checks) == 4
        and all(x["exactly_two_expected_dates_present"] for x in pair_checks)
        and all(x["both_qa_records_finite"] for x in pair_checks)
        and all(x["both_georeferencing_metadata_pass"] for x in pair_checks)
    )
    complete = base_code == 0 and identifiers_complete and pair_structure_complete

    report = {
        "version": "V8.13.8-acquisition-validation-applicability-1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "READ_ONLY_ACQUISITION_TRACEABILITY_AND_PRODUCT_VALIDATION_APPLICABILITY_AUDIT",
        "source_v8134_decision": prior.get("decision"),
        "jpl_product_family_validation_evidence": JPL_EVIDENCE,
        "acquisition_level_checks": rows,
        "burst_polarization_pair_checks": pair_checks,
        "summary": {
            "rasters_audited": len(rows),
            "identifiers_complete_for_expected_eight_products": identifiers_complete,
            "expected_burst_polarization_pairs": len(pair_checks),
            "all_expected_pairs_have_both_dates": bool(pair_checks) and all(x["exactly_two_expected_dates_present"] for x in pair_checks),
            "all_provider_qa_values_finite": len(rows) == 8 and all(x["provider_qa_values_all_finite"] for x in rows),
            "all_georeferencing_metadata_checks_pass": len(rows) == 8 and all(x["georeferencing_metadata_pass"] for x in rows),
            "scene_specific_calval_database_membership_verified": False,
            "scene_specific_absolute_accuracy_certified": False,
            "provider_qa_units_documented": False,
            "independent_radiometric_calibration_certified": False
        },
        "decision": "ACQUISITION_TRACEABILITY_AUDIT_COMPLETED_REVIEW_REQUIRED" if complete else "ACQUISITION_TRACEABILITY_AUDIT_INCOMPLETE",
        "required_next_evidence": [
            "Obtain and inspect the official RTC-S1 CalVal database and determine whether each exact product/granule is represented.",
            "If no exact granule-level record exists, obtain product-specific validation evidence or independent ground-control comparison for the Abobo AOI.",
            "Resolve units and interpretation of the four QA metadata fields from authoritative product metadata before applying numeric thresholds.",
            "Keep radiometric calibration as unverified until product-specific evidence or an independent reference comparison is available."
        ],
        "safety_gates": {
            "source_rasters_modified": False,
            "resampling": "NONE",
            "gps_candidates_enabled": False,
            "leak_diagnosis_enabled": False,
            "production_deployment": False,
            "main_branch_modified": False,
            "adi_international_commerce_modified": False
        },
        "interpretation": [
            "JPL's public summary supports RTC-S1 product-family validation performance; it is not a per-granule certificate for the eight selected acquisitions.",
            "Finite provider QA values are traceable metadata, not a substitute for documented units or a scene-specific validation result.",
            "The 6 m criterion must not be applied directly to the raster QA values until their units and exact semantics are confirmed.",
            "This audit is a traceability and applicability check only; it does not locate a leak, pipe, valve, or buried metal object."
        ]
    }
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if complete else 2

if __name__ == "__main__":
    raise SystemExit(main())
