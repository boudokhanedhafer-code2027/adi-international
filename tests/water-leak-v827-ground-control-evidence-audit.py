#!/usr/bin/env python3
"""V8.27.1 read-only audit of traceable surveyed geodetic control evidence.

Only explicitly supplied control-point registers are evaluated. Satellite imagery,
DEM, image tie-points, Swarm data and ordinary map features are never promoted to
surveyed ground truth. No candidate GPS points are generated.
"""
import csv, json, math
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

AOI_BBOX = (-4.10, 5.37, -3.95, 5.50)  # broad screening envelope only; not a survey boundary
SEARCH_DIRS = (
    Path("evidence/geodetic-control"),
    Path("data/geodetic-control"),
    Path("reference/geodetic-control"),
)
ALLOWED_SUFFIXES = {".csv", ".json", ".geojson"}
REQUIRED = ("point_id", "longitude", "latitude", "crs", "survey_date",
            "survey_method", "horizontal_uncertainty_m", "source_organization", "source_url")
OUT = Path("v827-ground-control-evidence-audit.json")

def valid_https(value):
    try:
        p = urlparse(str(value).strip())
        return p.scheme == "https" and bool(p.netloc)
    except Exception:
        return False

def normalize_record(record, geometry=None):
    r = {str(k).strip(): v for k, v in (record or {}).items()}
    if geometry and geometry.get("type") == "Point":
        coords = geometry.get("coordinates") or []
        if len(coords) >= 2:
            r.setdefault("longitude", coords[0])
            r.setdefault("latitude", coords[1])
    return r

def evaluate(record, source_file, index):
    r = normalize_record(record)
    errors = []
    missing = [k for k in REQUIRED if r.get(k) in (None, "")]
    if missing:
        errors.append("missing:" + ",".join(missing))
    try:
        lon, lat = float(r["longitude"]), float(r["latitude"])
        if not (math.isfinite(lon) and math.isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90):
            errors.append("invalid_coordinate_range")
        elif not (AOI_BBOX[0] <= lon <= AOI_BBOX[2] and AOI_BBOX[1] <= lat <= AOI_BBOX[3]):
            errors.append("outside_pilot_screening_bbox")
    except Exception:
        errors.append("invalid_coordinates")
        lon = lat = None
    if str(r.get("crs", "")).upper().replace(" ", "") not in ("EPSG:4326", "OGC:CRS84"):
        errors.append("crs_must_be_explicit_epsg4326_or_crs84")
    try:
        uncertainty = float(r["horizontal_uncertainty_m"])
        if not math.isfinite(uncertainty) or uncertainty <= 0:
            errors.append("invalid_horizontal_uncertainty")
    except Exception:
        errors.append("invalid_horizontal_uncertainty")
    if not valid_https(r.get("source_url", "")):
        errors.append("source_url_must_be_https")
    if not str(r.get("source_organization", "")).strip():
        errors.append("source_organization_missing")
    if not str(r.get("survey_method", "")).strip():
        errors.append("survey_method_missing")
    if not str(r.get("survey_date", "")).strip():
        errors.append("survey_date_missing")
    return {
        "record_index": index, "source_file": str(source_file),
        "point_id": str(r.get("point_id", "")),
        "longitude": lon, "latitude": lat,
        "horizontal_uncertainty_m": r.get("horizontal_uncertainty_m"),
        "accepted_as_traceable_survey_control": not errors,
        "validation_errors": errors,
    }

def read_file(path):
    if path.suffix.lower() == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    data = json.loads(path.read_text(encoding="utf-8"))
    if path.suffix.lower() == ".geojson" or data.get("type") == "FeatureCollection":
        out = []
        for feature in data.get("features", []):
            out.append(normalize_record(feature.get("properties", {}), feature.get("geometry")))
        return out
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get("points"), list):
        return data["points"]
    raise ValueError("JSON must be a list, a {points:[...]} object, or GeoJSON FeatureCollection")

def main():
    files = sorted(p for root in SEARCH_DIRS if root.exists() for p in root.rglob("*")
                   if p.is_file() and p.suffix.lower() in ALLOWED_SUFFIXES)
    report = {
        "version": "V8.27",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "READ_ONLY_EXPLICIT_SURVEY_EVIDENCE_AUDIT",
        "pilot": "Abobo, Côte d'Ivoire",
        "screening_bbox_epsg4326": list(AOI_BBOX),
        "bbox_caveat": "Broad file-screening envelope only; not a cadastral or surveyed project boundary.",
        "evidence_directories_checked": [str(p) for p in SEARCH_DIRS],
        "files_found": [], "records": [], "file_errors": [],
        "rules": {
            "required_fields": list(REQUIRED),
            "accepted_crs": ["EPSG:4326", "OGC:CRS84"],
            "uncertainty_rule": "Must be a finite positive value with stated units in metres; no unsubstantiated threshold is imposed.",
            "imagery_dem_tiepoints_and_satellite_products_are_ground_control": False,
            "unverified_map_features_are_ground_control": False
        },
        "safety_invariants": {
            "source_rasters_modified": False, "reprojection": False, "resampling": False,
            "gps_candidates_created": False, "leak_diagnosis": False,
            "main_branch_modified": False, "adi_commerce_modified": False,
            "production_deployment": False
        }
    }
    for path in files:
        report["files_found"].append(str(path))
        try:
            rows = read_file(path)
            for i, row in enumerate(rows, 1):
                report["records"].append(evaluate(row, path, i))
        except Exception as exc:
            report["file_errors"].append({"file": str(path), "error": type(exc).__name__ + ": " + str(exc)[:500]})
    accepted = [r for r in report["records"] if r["accepted_as_traceable_survey_control"]]
    report["assessment"] = {
        "evidence_files_found": len(files),
        "records_examined": len(report["records"]),
        "traceable_survey_control_records_accepted": len(accepted),
        "rejected_or_incomplete_records": len(report["records"]) - len(accepted),
        "absolute_geolocation_accuracy_calculated": False,
        "independent_geolocation_validation_completed": False,
        "decision": "TRACEABLE_GROUND_CONTROL_EVIDENCE_AVAILABLE_FOR_REVIEW" if accepted
                    else "NO_ACCEPTABLE_TRACEABLE_GROUND_CONTROL_EVIDENCE_FOUND",
        "next_requirement": "A qualified surveyor must provide a traceable control-point register with source documentation and quantified horizontal uncertainty; technical review is still required before any accuracy claim."
    }
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({
        "version": report["version"], "files_found": len(files),
        "records_examined": len(report["records"]),
        "accepted_traceable_survey_controls": len(accepted),
        "file_errors": report["file_errors"],
        "decision": report["assessment"]["decision"],
        "gps_candidates_created": False,
        "main_branch_modified": False, "adi_commerce_modified": False,
        "production_deployment": False
    }, indent=2, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
