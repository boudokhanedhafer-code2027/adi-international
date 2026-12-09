#!/usr/bin/env python3
"""V8.46 structural and geospatial integrity checks for V8.45 outputs."""
import csv, json, math
from pathlib import Path
import numpy as np
import rasterio
from pyproj import Transformer

REPORT = Path("v845-abobo-exploratory-change-report.json")
GEOJSON = Path("v845-abobo-exploratory-anomalies.geojson")
CSV = Path("v845-abobo-exploratory-anomalies.csv")
CHANGE = Path("v845-abobo-exploratory-change.tif")
SOURCE = Path("v843-abobo-sentinel1-circular-stack.tif")
CENTER_LON, CENTER_LAT, RADIUS_M = -4.020, 5.416, 1500.0

def require(ok, message):
    if not ok:
        raise AssertionError(message)

def main():
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    geo = json.loads(GEOJSON.read_text(encoding="utf-8"))
    with CSV.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    candidates = report["candidates"]
    features = geo["features"]
    n = report["candidate_count"]
    require(n == len(candidates) == len(features) == len(rows), "Candidate count differs across report/GeoJSON/CSV")
    require(report["candidate_pixel_count"] == sum(c["pixel_count"] for c in candidates), "Retained component pixel counts do not sum to candidate pixels")
    require(report["threshold_pixel_count_before_min_cluster_filter"] >= report["candidate_pixel_count"], "Threshold pixel count is smaller than retained cluster pixels")
    to_utm = Transformer.from_crs("EPSG:4326", "EPSG:32630", always_xy=True)
    cx, cy = to_utm.transform(CENTER_LON, CENTER_LAT)
    ids = []
    for i, (c, feat, row) in enumerate(zip(candidates, features, rows), 1):
        expected_id = f"ADI-SUS-{i:04d}"
        require(c["id"] == expected_id, f"Non-sequential candidate ID at index {i}")
        ids.append(c["id"])
        require(feat["type"] == "Feature" and feat["geometry"]["type"] == "Point", f"{expected_id}: invalid GeoJSON geometry")
        lon, lat = feat["geometry"]["coordinates"]
        require(math.isfinite(lon) and math.isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90, f"{expected_id}: invalid WGS84 coordinates")
        require(abs(lon-c["longitude"]) < 1e-8 and abs(lat-c["latitude"]) < 1e-8, f"{expected_id}: GeoJSON/report coordinate mismatch")
        require(abs(float(row["longitude"])-lon) < 1e-8 and abs(float(row["latitude"])-lat) < 1e-8, f"{expected_id}: CSV coordinate mismatch")
        x, y = to_utm.transform(lon, lat)
        require((x-cx)**2 + (y-cy)**2 <= RADIUS_M**2 + 1.0, f"{expected_id}: centroid falls outside the 1.5 km AOI")
        require(c["coordinate_status"] == "PROVISIONAL_RASTER_DERIVED_NOT_SURVEYED", f"{expected_id}: coordinate status missing")
        require(c["gps_accuracy_m"] is None, f"{expected_id}: unsupported GPS accuracy claimed")
        require(c["leak_confirmed"] is False and c["field_verification_required"] is True, f"{expected_id}: unsafe interpretation flags")
        require(c["status"] == "EXPLORATORY_SAR_CHANGE_CANDIDATE", f"{expected_id}: unexpected status")
    require(len(set(ids)) == n, "Duplicate candidate IDs")
    require(report["integrity"]["real_satellite_data"] is True, "Real-data provenance flag missing")
    require(report["integrity"]["synthetic_data_used"] is False, "Synthetic-data flag is not false")
    require(report["integrity"]["coordinates_fabricated"] is False, "Coordinate fabrication flag is not false")
    require(report["integrity"]["main_modified"] is False and report["integrity"]["commerce_modified"] is False, "Isolation integrity flags failed")
    require(report["integrity"]["production_deployed"] is False, "Unexpected production deployment flag")
    require(report["readiness"]["gps_candidate_coordinates_are_provisional"] is True, "Provisional-coordinate caveat missing")
    require(report["readiness"]["leak_confirmed"] is False and report["readiness"]["field_verification_required"] is True, "Field-verification caveat missing")
    with rasterio.open(SOURCE) as src, rasterio.open(CHANGE) as dst:
        require(src.crs and src.crs.to_string() == "EPSG:32630", "Source CRS is not EPSG:32630")
        require(dst.crs == src.crs and dst.transform == src.transform, "Output raster grid differs from source grid")
        require(dst.width == src.width and dst.height == src.height and dst.count == 3, "Output GeoTIFF shape/band count invalid")
        require(dst.descriptions == ("VV_B_minus_A_dB", "VH_B_minus_A_dB", "candidate_cluster_mask"), "Output band descriptions invalid")
        mask = dst.read(3, masked=True).filled(0)
        pixels = int(np.count_nonzero(mask == 1))
        require(pixels == report["candidate_pixel_count"], f"GeoTIFF candidate mask has {pixels} pixels, report says {report['candidate_pixel_count']}")
    result = {
        "status": "V846_CANDIDATE_OUTPUT_INTEGRITY_VALIDATED",
        "candidate_count": n,
        "candidate_pixel_count": report["candidate_pixel_count"],
        "threshold_pixel_count_before_min_cluster_filter": report["threshold_pixel_count_before_min_cluster_filter"],
        "geojson_csv_report_consistent": True,
        "all_centroids_inside_1_5km_aoi": True,
        "coordinate_reference": "WGS84 coordinates derived from EPSG:32630 raster affine; provisional, not surveyed",
        "geotiff_grid_and_mask_validated": True,
        "gps_accuracy_certified": False,
        "leaks_confirmed": 0,
        "field_verification_required": True,
        "limitations": report["limitations"]
    }
    Path("v846-output-integrity-validation.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))

if __name__ == "__main__":
    main()
