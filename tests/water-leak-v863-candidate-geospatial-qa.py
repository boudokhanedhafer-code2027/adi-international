#!/usr/bin/env python3
"""V8.63: independent geospatial QA of provisional V8.45 candidate points.
Checks coordinate transforms, raster bounds, AOI membership, IDs and output counts.
Never edits candidate coordinates, ranking, or leak status.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

import rasterio
from rasterio.transform import xy
from pyproj import Transformer

RASTER = Path("v843-abobo-sentinel1-circular-stack.tif")
REPORT = Path("v845-abobo-exploratory-change-report.json")
GEOJSON = Path("v845-abobo-exploratory-anomalies.geojson")
OUT = Path("v863-candidate-geospatial-qa.json")
CENTER_LON, CENTER_LAT = -4.020, 5.416
AOI_RADIUS_M = 1500.0
COORD_TOL_DEG = 1e-7

def main():
    for p in (RASTER, REPORT, GEOJSON):
        if not p.exists():
            raise RuntimeError(f"Required V8.45 input missing: {p}")
    source_report = json.loads(REPORT.read_text(encoding="utf-8"))
    fc = json.loads(GEOJSON.read_text(encoding="utf-8"))
    features = fc.get("features", [])
    expected = source_report.get("candidate_count")
    errors, checks, rows = [], [], []

    with rasterio.open(RASTER) as ds:
        if ds.crs is None:
            raise RuntimeError("Source raster has no CRS")
        if ds.crs.to_string() != "EPSG:32630":
            raise RuntimeError(f"Unexpected source CRS: {ds.crs}")
        to_wgs = Transformer.from_crs(ds.crs, "EPSG:4326", always_xy=True)
        to_utm = Transformer.from_crs("EPSG:4326", ds.crs, always_xy=True)
        cx, cy = to_utm.transform(CENTER_LON, CENTER_LAT)
        ids = []
        for index, feature in enumerate(features, 1):
            props = feature.get("properties") or {}
            geom = feature.get("geometry") or {}
            cid = props.get("id")
            ids.append(cid)
            if geom.get("type") != "Point":
                errors.append(f"feature {index}: geometry is not Point")
                continue
            coords = geom.get("coordinates") or []
            if len(coords) < 2:
                errors.append(f"feature {index}: missing lon/lat")
                continue
            lon, lat = float(coords[0]), float(coords[1])
            if not (-180 <= lon <= 180 and -90 <= lat <= 90):
                errors.append(f"{cid}: coordinate outside WGS84 ranges")
                continue
            if not isinstance(props.get("centroid_row"), (int, float)) or not isinstance(props.get("centroid_col"), (int, float)):
                errors.append(f"{cid}: missing raster centroid row/column")
                continue
            row, col = float(props["centroid_row"]), float(props["centroid_col"])
            if not (0 <= row < ds.height and 0 <= col < ds.width):
                errors.append(f"{cid}: centroid pixel outside source raster")
                continue
            x, y = xy(ds.transform, row, col, offset="center")
            expected_lon, expected_lat = to_wgs.transform(x, y)
            dlon, dlat = abs(lon - expected_lon), abs(lat - expected_lat)
            if dlon > COORD_TOL_DEG or dlat > COORD_TOL_DEG:
                errors.append(f"{cid}: GeoJSON coordinate differs from raster affine transform")
            px, py = to_utm.transform(lon, lat)
            distance = ((px-cx)**2 + (py-cy)**2)**0.5
            if distance > AOI_RADIUS_M + 1.0:
                errors.append(f"{cid}: point outside configured 1500 m AOI")
            if props.get("coordinate_status") != "PROVISIONAL_RASTER_DERIVED_NOT_SURVEYED":
                errors.append(f"{cid}: coordinate status is not provisional")
            if props.get("leak_confirmed") is not False:
                errors.append(f"{cid}: leak_confirmed must remain false")
            if props.get("field_verification_required") is not True:
                errors.append(f"{cid}: field verification flag missing")
            rows.append({
                "id": cid, "raster_row": row, "raster_col": col,
                "geojson_lon": lon, "geojson_lat": lat,
                "affine_lon": float(expected_lon), "affine_lat": float(expected_lat),
                "absolute_coordinate_difference_deg": [dlon, dlat],
                "distance_from_aoi_center_m": round(distance, 3),
                "coordinate_matches_raster_affine": dlon <= COORD_TOL_DEG and dlat <= COORD_TOL_DEG,
                "inside_aoi": distance <= AOI_RADIUS_M + 1.0
            })
        if len(ids) != len(set(ids)):
            errors.append("duplicate candidate IDs")
        if any(not isinstance(x, str) or not x.startswith("ADI-SUS-") for x in ids):
            errors.append("candidate ID format invalid")
        if expected != len(features):
            errors.append(f"candidate count mismatch: report={expected}, GeoJSON={len(features)}")
        checks = [
            {"check":"source_crs_epsg32630","passed":ds.crs.to_string()=="EPSG:32630"},
            {"check":"geojson_feature_count_matches_report","passed":expected==len(features)},
            {"check":"candidate_ids_unique","passed":len(ids)==len(set(ids))},
            {"check":"all_candidate_points_match_raster_affine","passed":all(r["coordinate_matches_raster_affine"] for r in rows) and len(rows)==len(features)},
            {"check":"all_candidate_points_inside_1500m_aoi","passed":all(r["inside_aoi"] for r in rows) and len(rows)==len(features)},
            {"check":"all_candidates_remain_unconfirmed_and_field_check_required","passed":not errors or all((f.get("properties") or {}).get("leak_confirmed") is False and (f.get("properties") or {}).get("field_verification_required") is True for f in features)}
        ]
        raster_info = {"crs":ds.crs.to_string(),"width":ds.width,"height":ds.height,
                       "transform":list(ds.transform)[:6],"bounds":list(ds.bounds)}
    passed = not errors and all(c["passed"] for c in checks)
    result = {
        "version":"V8.63",
        "generated_at_utc":datetime.now(timezone.utc).isoformat(),
        "status":"V863_GEOPATIAL_QA_PASS" if passed else "V863_GEOPATIAL_QA_BLOCKED",
        "source_report":str(REPORT),"source_geojson":str(GEOJSON),
        "source_raster":str(RASTER),"raster":raster_info,
        "aoi":{"center_lon":CENTER_LON,"center_lat":CENTER_LAT,"radius_m":AOI_RADIUS_M},
        "summary":{"candidate_count_report":expected,"geojson_feature_count":len(features),
                   "points_checked":len(rows),"checks_passed":sum(c["passed"] for c in checks),
                   "checks_total":len(checks),"error_count":len(errors)},
        "checks":checks,"candidate_checks":rows,"errors":errors,
        "decision":{"coordinates_modified":False,"ranking_modified":False,
                    "candidate_status_promoted":False,"leaks_confirmed":0,
                    "gps_accuracy_certified":False,
                    "field_verification_required":True,
                    "interpretation":"Geospatial consistency only. A passing result does not certify absolute GPS accuracy, RTC processing provenance, or the presence of a water leak."},
        "integrity":{"synthetic_data_used":False,"coordinates_fabricated":False,
                    "main_modified":False,"commerce_modified":False,
                    "production_deployed":False}
    }
    OUT.write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps({"status":result["status"],"summary":result["summary"],
                      "checks":checks,"errors":errors,
                      "coordinates_modified":False,"ranking_modified":False,
                      "leaks_confirmed":0},indent=2,ensure_ascii=False))
    if not passed:
        raise SystemExit(2)

if __name__ == "__main__":
    main()
