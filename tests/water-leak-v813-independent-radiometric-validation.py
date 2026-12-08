#!/usr/bin/env python3
"""Compare independently calibrated Sentinel-1 Gamma0 rasters with MPC RTC.
No calibration is performed here: both input products must already be processed
and accompanied by explicit, auditable manifests. No resampling is permitted.
"""
import argparse, json, math
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import rasterio

REQUIRED = ("product_id", "processor", "processor_version", "dem", "calibration_applied",
            "value_encoding", "units", "lineage_complete")

def validate_manifest(m):
    missing = [k for k in REQUIRED if k not in m or m[k] in (None, "")]
    if missing:
        raise ValueError("Missing manifest fields: " + ", ".join(missing))
    if m["calibration_applied"] is not True or m["lineage_complete"] is not True:
        raise ValueError("Calibration and complete processing lineage must be explicitly documented")
    if m["value_encoding"] != "gamma0_linear":
        raise ValueError("Only explicitly declared linear Gamma0 inputs are accepted")
    if m["units"] != "dimensionless":
        raise ValueError("Units must be explicitly declared dimensionless for this comparison")
    return True

def compare_arrays(reference, candidate, reference_mask=None, candidate_mask=None):
    a = np.asarray(reference, dtype=np.float64)
    b = np.asarray(candidate, dtype=np.float64)
    if a.shape != b.shape:
        raise ValueError("Raster arrays must have identical dimensions; resampling is forbidden")
    mask = np.isfinite(a) & np.isfinite(b) & (a > 0) & (b > 0)
    if reference_mask is not None: mask &= np.asarray(reference_mask, dtype=bool)
    if candidate_mask is not None: mask &= np.asarray(candidate_mask, dtype=bool)
    if not np.any(mask):
        raise ValueError("No common positive finite pixels")
    x, y = a[mask], b[mask]
    delta = y - x
    corr = float(np.corrcoef(x, y)[0, 1]) if x.size > 1 and np.std(x) and np.std(y) else None
    return {
        "common_valid_pixels": int(x.size),
        "reference_mean": float(np.mean(x)),
        "candidate_mean": float(np.mean(y)),
        "bias_candidate_minus_reference": float(np.mean(delta)),
        "mae": float(np.mean(np.abs(delta))),
        "rmse": float(np.sqrt(np.mean(delta ** 2))),
        "correlation": corr,
        "relative_bias_percent": float(100 * np.mean(delta) / np.mean(x))
    }

def compare_files(reference_path, candidate_path):
    with rasterio.open(reference_path) as r, rasterio.open(candidate_path) as c:
        if (r.crs != c.crs or r.width != c.width or r.height != c.height or
            r.transform != c.transform):
            raise ValueError("CRS/grid mismatch; no implicit reprojection or resampling allowed")
        ra = r.read(1, masked=True)
        ca = c.read(1, masked=True)
        metrics = compare_arrays(ra.filled(np.nan), ca.filled(np.nan),
                                 ~np.ma.getmaskarray(ra), ~np.ma.getmaskarray(ca))
        metrics.update({"crs": str(r.crs), "width": r.width, "height": r.height,
                        "transform": list(r.transform)})
        return metrics

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--manifest", help="JSON containing reference/candidate manifests and raster paths")
    p.add_argument("--output", default="v813-independent-radiometric-validation.json")
    args = p.parse_args()
    report = {
        "version": "V8.13.1-independent-radiometric-validation-1.0",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "execution_status": "BLOCKED_INPUTS_NOT_PROVIDED",
        "decision": "WAITING_FOR_INDEPENDENTLY_CALIBRATED_RASTERS_AND_EVIDENCE",
        "independent_comparison_completed": False,
        "radiometric_calibration": "NOT_VALIDATED",
        "radiometric_gate_pass": False,
        "independent_reference_inputs_available": False,
        "radiometric_evidence_status": "NOT_PROVIDED_REQUIRES_AUDITABLE_REFERENCE_RASTER_AND_PROCESSING_LINEAGE",
        "gps_candidates_enabled": False,
        "metrics": None,
        "limitations": [
            "This utility compares two already-processed products; it does not run ESA SNAP or calibrate Sentinel-1 GRD.",
            "A comparison result is not, by itself, proof of leak, pipe, valve or buried metal.",
            "No resampling, invented scale factor, automatic calibration approval or GPS candidate generation is allowed."
        ]
    }
    if args.manifest:
        m = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
        validate_manifest(m["reference_manifest"])
        validate_manifest(m["candidate_manifest"])
        report["metrics"] = compare_files(m["reference_raster"], m["candidate_raster"])
        report["independent_reference_inputs_available"] = True
        report["radiometric_evidence_status"] = "COMPARISON_RECORDED_REQUIRES_SCIENTIFIC_REVIEW"
        report["execution_status"] = "COMPARISON_COMPLETED"
        report["decision"] = "COMPARISON_RECORDED_REQUIRES_SCIENTIFIC_REVIEW"
        report["independent_comparison_completed"] = True
    Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
