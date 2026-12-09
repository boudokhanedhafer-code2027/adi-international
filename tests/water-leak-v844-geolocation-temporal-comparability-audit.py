#!/usr/bin/env python3
"""V8.44: independent georeferencing metadata and temporal comparability preflight.
This is a QA gate only: it does not rank anomalies or create GPS candidates.
"""
import json, math
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

import numpy as np
import rasterio
from pyproj import Transformer

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
BBOX = [-4.04, 5.395, -4.00, 5.437]
CENTER_LAT, CENTER_LON, RADIUS_M = 5.416, -4.020, 1500.0
RASTER = "v843-abobo-sentinel1-circular-stack.tif"
REPORT = "v843-abobo-circular-radiometry-report.json"

def get_json(url, body):
    req = Request(url, data=json.dumps(body).encode(),
                  headers={"Content-Type":"application/json",
                           "Accept":"application/geo+json, application/json",
                           "User-Agent":"ADI-WLF-V8.44"})
    with urlopen(req, timeout=90) as response:
        return json.loads(response.read().decode("utf-8"))

def percentile(values, q):
    return float(np.percentile(values, q)) if values.size else None

def main():
    base = json.loads(Path(REPORT).read_text(encoding="utf-8"))
    pair = base["pair"]
    catalog = get_json(STAC, {"collections":["sentinel-1-rtc"], "bbox":BBOX,
                              "datetime":"2026-09-01T00:00:00Z/2026-12-10T00:00:00Z",
                              "limit":100})
    by_id = {f.get("id"):f for f in catalog.get("features", [])}
    scenes = [by_id.get(pair["scene_a"]["id"]), by_id.get(pair["scene_b"]["id"])]
    if any(s is None for s in scenes):
        raise RuntimeError("Selected scene IDs were not found in fresh STAC response")

    stac_audit = []
    for scene in scenes:
        p = scene.get("properties", {})
        stac_audit.append({
            "id":scene["id"],
            "datetime":p.get("datetime"),
            "platform":p.get("platform"),
            "orbit_state":p.get("sat:orbit_state"),
            "relative_orbit":p.get("sat:relative_orbit"),
            "proj_epsg":p.get("proj:epsg"),
            "proj_shape":p.get("proj:shape"),
            "proj_transform":p.get("proj:transform"),
            "assets":sorted(scene.get("assets", {}).keys()),
            "rtc_related_properties":{k:v for k,v in p.items()
                if any(term in k.lower() for term in ("rtc","calib","geocod","terrain","dem","processing"))}
        })

    with rasterio.open(RASTER) as ds:
        if ds.crs is None:
            raise RuntimeError("Output raster has no CRS")
        crs = ds.crs.to_string()
        if crs != "EPSG:32630":
            raise RuntimeError(f"Unexpected CRS: {crs}")
        if ds.width != 300 or ds.height != 300 or ds.count != 8:
            raise RuntimeError("Unexpected raster dimensions or band count")
        if not math.isclose(abs(ds.transform.a),10.0,abs_tol=1e-8) or not math.isclose(abs(ds.transform.e),10.0,abs_tol=1e-8):
            raise RuntimeError("Unexpected native pixel size")
        to_utm = Transformer.from_crs("EPSG:4326", ds.crs, always_xy=True)
        to_wgs = Transformer.from_crs(ds.crs, "EPSG:4326", always_xy=True)
        cx,cy = to_utm.transform(CENTER_LON,CENTER_LAT)
        rc = ds.index(cx,cy)
        pixel_x,pixel_y = ds.xy(rc[0],rc[1],offset="center")
        center_offset_m = math.hypot(pixel_x-cx,pixel_y-cy)
        center_pixel_inside = (rc[0] >= 0 and rc[0] < ds.height and rc[1] >= 0 and rc[1] < ds.width)
        lon0,lat0 = to_wgs.transform(ds.bounds.left,ds.bounds.bottom)
        lon1,lat1 = to_wgs.transform(ds.bounds.right,ds.bounds.top)
        arrays = {name:ds.read(i,masked=True) for i,name in enumerate(ds.descriptions,1)}
        valid_masks = [~np.ma.getmaskarray(a) & np.isfinite(np.asarray(a.filled(np.nan))) for a in arrays.values()]
        common = np.logical_and.reduce(valid_masks)
        common_count = int(common.sum())
        if common_count != int(base["all_four_band_common_valid_circle_pixels"]):
            raise RuntimeError("Raster valid-pixel count differs from V8.43 report")
        # Outside-circle NoData check uses the known circle membership derived from pixel centres.
        rows,cols = np.indices((ds.height,ds.width))
        xs = ds.transform.c + (cols+0.5)*ds.transform.a
        ys = ds.transform.f + (rows+0.5)*ds.transform.e
        circle = (xs-cx)**2 + (ys-cy)**2 <= RADIUS_M**2
        outside_valid = int((common & ~circle).sum())
        inside_valid = int((common & circle).sum())

        comparisons = {}
        for pol, a_name, b_name in (("VV","VV_A_dB","VV_B_dB"),("VH","VH_A_dB","VH_B_dB")):
            a = np.asarray(arrays[a_name].filled(np.nan),dtype=np.float64)
            b = np.asarray(arrays[b_name].filled(np.nan),dtype=np.float64)
            valid = np.isfinite(a)&np.isfinite(b)&circle
            delta = b[valid]-a[valid]
            comparisons[pol] = {
                "paired_pixels":int(valid.sum()),
                "delta_db_B_minus_A":{"mean":float(np.mean(delta)),
                    "median":float(np.median(delta)),"mad":float(np.median(np.abs(delta-np.median(delta)))),
                    "p05":percentile(delta,5),"p25":percentile(delta,25),
                    "p75":percentile(delta,75),"p95":percentile(delta,95)},
                "interpretation":"descriptive temporal difference only; not anomaly score"
            }

        georef = {
            "crs":crs,"pixel_size_m":[abs(ds.transform.a),abs(ds.transform.e)],
            "dimensions":[ds.width,ds.height],"transform":list(ds.transform)[:6],
            "bounds_projected":[ds.bounds.left,ds.bounds.bottom,ds.bounds.right,ds.bounds.top],
            "bounds_lonlat_approx":[lon0,lat0,lon1,lat1],
            "reference_center_inside_raster":bool(center_pixel_inside),
            "reference_center_pixel_row_col":[int(rc[0]),int(rc[1])],
            "reference_center_to_pixel_center_m":center_offset_m,
            "raster_gcp_count":len(ds.gcps[0]) if ds.gcps else 0,
            "raster_rpc_present":bool(ds.rpcs),
            "outside_circle_valid_pixels":outside_valid,
            "inside_circle_common_valid_pixels":inside_valid,
            "common_valid_pixel_count":common_count
        }

    dt_a = datetime.fromisoformat(pair["scene_a"]["datetime"].replace("Z","+00:00"))
    dt_b = datetime.fromisoformat(pair["scene_b"]["datetime"].replace("Z","+00:00"))
    interval_days = abs((dt_a-dt_b).total_seconds())/86400.0
    same_platform = stac_audit[0]["platform"] == stac_audit[1]["platform"]
    same_orbit = (stac_audit[0]["orbit_state"] == stac_audit[1]["orbit_state"] and
                  stac_audit[0]["relative_orbit"] == stac_audit[1]["relative_orbit"])
    stac_proj_present = all(s["proj_epsg"] is not None and s["proj_transform"] is not None and s["proj_shape"] is not None for s in stac_audit)

    report = {
        "version":"V8.44",
        "generated_at_utc":datetime.now(timezone.utc).isoformat(),
        "source_report":"V8.43",
        "scenes":stac_audit,
        "geolocation_metadata_audit":georef,
        "temporal_comparability":{
            "interval_days":interval_days,"same_platform":same_platform,"same_orbit_and_relative_orbit":same_orbit,
            "stac_projection_metadata_complete_for_both":stac_proj_present,
            "descriptive_polarization_differences":comparisons,
            "scene_specific_calibration_auxiliary_layers_verified":False,
            "independent_local_ground_control_verified":False,
            "decision":"DESCRIPTIVE_COMPARISON_ONLY_CALIBRATION_AND_ABSOLUTE_GEOLOCATION_ACCURACY_NOT_CERTIFIED"
        },
        "readiness":{
            "native_grid_stack_and_circle_mask_verified":outside_valid == 0 and inside_valid == common_count,
            "stac_projection_metadata_complete":stac_proj_present,
            "absolute_geolocation_accuracy_certified":False,
            "scene_specific_rtc_calibration_audit_complete":False,
            "temporal_anomaly_scoring_performed":False,
            "gps_candidates_created":False,
            "next_gate":"Review scene-specific RTC processing/calibration provenance and independent geolocation evidence; then run a separately labelled exploratory change-detection test."
        },
        "integrity":{
            "real_satellite_data":True,"synthetic_data_used":False,"coordinates_fabricated":False,
            "leak_confirmed":False,"main_modified":False,"commerce_modified":False,
            "production_deployed":False
        }
    }
    Path("v844-geolocation-temporal-comparability-report.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps({"status":"V844_GEOLOCATION_AND_TEMPORAL_COMPARABILITY_PREFLIGHT_COMPLETE",
        "geolocation_metadata_audit":georef,"temporal_comparability":report["temporal_comparability"],
        "readiness":report["readiness"]},indent=2))

if __name__ == "__main__":
    main()
