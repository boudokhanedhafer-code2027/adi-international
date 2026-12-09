#!/usr/bin/env python3
"""V8.76 fail-closed scientific proof gate. Never manufactures missing evidence."""
import json
from pathlib import Path
from datetime import datetime, timezone

RTC = Path("v860-rtc-cog-tag-provenance-audit.json")
RADAR = Path("v864-temporal-radiometric-comparability-audit.json")
OUT = Path("v876-scientific-proof-gate.json")

def read(path):
    if not path.exists():
        raise SystemExit(f"Required upstream report missing: {path}")
    return json.loads(path.read_text(encoding="utf-8"))

def main():
    rtc, radar = read(RTC), read(RADAR)
    rtc_summary = rtc.get("summary", {})
    radar_decision = radar.get("decision", {})
    radar_env = radar.get("environmental_confounders", {})
    checks = [
        {
            "id": "exact_rtc_scene_processing_provenance",
            "passed": rtc_summary.get("rtc_processing_provenance_certified") is True,
            "missing_proof": "Authoritative processor-generated processing manifest or provider statement tied to each exact RTC item ID, including processor/version, DEM, orbit, noise removal, calibration quantity, terrain flattening/correction and processing parameters."
        },
        {
            "id": "scene_specific_rtc_calibration_auxiliary_evidence",
            "passed": radar_decision.get("scene_specific_rtc_calibration_provenance_certified") is True
                     and radar_env.get("scene_specific_calibration_auxiliary_layers") == "VERIFIED",
            "missing_proof": "Per-scene calibration auxiliary layers and parameter values, their source/provenance, and evidence that the reported RTC product used them."
        },
        {
            "id": "incidence_angle_normalization",
            "passed": radar_env.get("incidence_angle_per_pixel_normalization") == "VERIFIED",
            "missing_proof": "Per-pixel incidence-angle normalization method and source layer, or authoritative confirmation that the supplied RTC values are already normalized for the intended comparison."
        },
        {
            "id": "independent_geometric_control",
            "passed": radar_env.get("independent_ground_control_for_absolute_geolocation") == "VERIFIED",
            "missing_proof": "Independent, accurately surveyed ground-control/check points in a declared CRS, matching-point residuals, RMSE and acceptance threshold for the exact scene pair. Matching raster grids alone are not independent geometric validation."
        },
    ]
    passed = all(x["passed"] for x in checks)
    report = {
        "version": "V8.76",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "V876_SCIENTIFIC_PROOF_GATE_PASSED" if passed else "V876_SCIENTIFIC_PROOF_GATE_BLOCKED",
        "scientific_validation_authorized": passed,
        "checks_passed": sum(x["passed"] for x in checks),
        "checks_total": len(checks),
        "checks": checks,
        "candidate_policy": {
            "existing_exploratory_candidates_preserved": True,
            "gps_candidates_certified": False,
            "leaks_confirmed": 0,
            "cause_assessments": "NOT_ASSESSED",
            "numeric_confidence": None,
            "field_verification_required": True
        },
        "interpretation": "A successful workflow run means this gate audit completed. It does not mean the scientific gate passed. Missing evidence is listed explicitly and is not replaced by assumptions or synthetic values.",
        "integrity": {
            "synthetic_evidence_created": False,
            "candidate_coordinates_changed": False,
            "candidate_ranking_changed": False,
            "main_modified": False,
            "commerce_modified": False,
            "production_deployed": False
        }
    }
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
if __name__ == "__main__":
    main()
