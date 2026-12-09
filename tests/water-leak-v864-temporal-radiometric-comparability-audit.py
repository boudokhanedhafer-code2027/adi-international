#!/usr/bin/env python3
"""V8.64 temporal, radiometric and geometric comparability audit.
Read-only audit of V8.43/V8.45 outputs. Does not alter candidates or coordinates.
"""
import json, math
from datetime import datetime
from pathlib import Path
import numpy as np
import rasterio

RASTER=Path("v843-abobo-sentinel1-circular-stack.tif")
RPT=Path("v843-abobo-circular-radiometry-report.json")
CAND=Path("v845-abobo-exploratory-change-report.json")
GEO=Path("v845-abobo-exploratory-anomalies.geojson")
OUT=Path("v864-temporal-radiometric-comparability-audit.json")
EXPECTED=["VV_A_linear","VV_A_dB","VH_A_linear","VH_A_dB",
          "VV_B_linear","VV_B_dB","VH_B_linear","VH_B_dB"]

def parse_dt(s):
    return datetime.fromisoformat(s.replace("Z","+00:00"))

def main():
    for p in (RASTER,RPT,CAND,GEO):
        if not p.exists(): raise RuntimeError(f"Required input missing: {p}")
    rpt=json.loads(RPT.read_text())
    cand=json.loads(CAND.read_text())
    geo=json.loads(GEO.read_text())
    pair=rpt.get("pair",{})
    a,b=pair.get("scene_a",{}),pair.get("scene_b",{})
    errors=[]; checks=[]; metrics={}
    try:
        da,db=parse_dt(a["datetime"]),parse_dt(b["datetime"])
        interval=abs((db-da).total_seconds())/86400.0
    except Exception as e:
        raise RuntimeError(f"Cannot parse acquisition timestamps: {e}")
    metrics["acquisition_interval_days"]=round(interval,6)
    metrics["scene_a_datetime"]=a.get("datetime")
    metrics["scene_b_datetime"]=b.get("datetime")
    metrics["platform"]=pair.get("platform")
    metrics["orbit_state"]=pair.get("orbit_state")
    metrics["relative_orbit"]=pair.get("relative_orbit")

    same_identity=all(pair.get(k) is not None for k in ("platform","orbit_state","relative_orbit"))
    interval_reasonable=0 < interval <= 45
    radiometry=rpt.get("radiometry",{})
    scales=radiometry.get("asset_scale_tags",[])
    linear_tags=(len(scales)==4 and all(str(x).strip().lower()=="linear" for x in scales)
                 and radiometry.get("linear_scale_tags_verified") is True)
    no_resampling=(rpt.get("native_grid",{}).get("resampling_used") is False)
    grid_offset=rpt.get("native_grid",{}).get("offset_scene_b_vs_a",{})
    metrics["native_grid_offset_scene_b_vs_a"]=grid_offset
    metrics["resampling_used"]=rpt.get("native_grid",{}).get("resampling_used")
    metrics["asset_scale_tags"]=scales
    metrics["scene_specific_calibration_auxiliary_layers_verified"]=radiometry.get("scene_specific_calibration_auxiliary_layers_verified")
    metrics["rtc_scene_processing_provenance_certified"]=False

    with rasterio.open(RASTER) as ds:
        names=list(ds.descriptions)
        structure=(ds.count==8 and names==EXPECTED and ds.crs is not None
                   and ds.crs.to_string()=="EPSG:32630")
        transform=ds.transform
        pixel_size=(abs(transform.a),abs(transform.e))
        metrics["raster"]={"crs":ds.crs.to_string() if ds.crs else None,
            "width":ds.width,"height":ds.height,"pixel_size_m":pixel_size,
            "band_descriptions":names,"nodata":ds.nodata}
        arrays=[ds.read(i,masked=True).filled(np.nan).astype("float64") for i in range(1,9)]
        valid_masks=[np.isfinite(x) for x in arrays]
        common=np.logical_and.reduce(valid_masks)
        common_count=int(common.sum())
        metrics["common_valid_pixels_all_eight_bands"]=common_count
        metrics["valid_pixel_count_by_band"]={names[i]:int(m.sum()) for i,m in enumerate(valid_masks)}
        mask_equal=all(np.array_equal(valid_masks[0],m) for m in valid_masks[1:])
        metrics["all_eight_band_valid_masks_identical"]=bool(mask_equal)
        db_errors={}
        for lin_idx,db_idx,label in ((0,1,"VV_A"),(2,3,"VH_A"),(4,5,"VV_B"),(6,7,"VH_B")):
            good=np.isfinite(arrays[lin_idx])&np.isfinite(arrays[db_idx])&(arrays[lin_idx]>0)
            if good.any():
                expected=10.0*np.log10(arrays[lin_idx][good])
                db_errors[label]=float(np.max(np.abs(expected-arrays[db_idx][good])))
            else: db_errors[label]=None
        metrics["max_abs_db_conversion_error_by_band"]=db_errors
        conversion_ok=all(v is not None and v<=2e-4 for v in db_errors.values())
        mask_count_ok=common_count>0
        if common_count:
            # Detect constant/all-zero or corrupt arrays without treating natural variability as proof.
            metrics["per_band_common_pixel_stddev"]={names[i]:float(np.std(arrays[i][common])) for i in range(8)}
        else:
            metrics["per_band_common_pixel_stddev"]={}
        if ds.crs is None: errors.append("raster CRS missing")
        if ds.count!=8: errors.append("expected eight source bands")
        if names!=EXPECTED: errors.append("band descriptions/order differ from V8.43 contract")
        if not mask_count_ok: errors.append("no common valid pixels across all eight bands")
        if not conversion_ok: errors.append("linear-to-dB conversion consistency failed")
        if not mask_equal: errors.append("valid-data masks differ between paired bands")
    # Candidate lineage: this stage only reads and counts candidate outputs.
    features=geo.get("features",[])
    ids=[(f.get("properties") or {}).get("id") for f in features]
    candidate_count=cand.get("candidate_count")
    lineage_ok=(candidate_count==len(features) and len(ids)==len(set(ids))
                and all(isinstance(x,str) and x.startswith("ADI-SUS-") for x in ids))
    metrics["candidate_count_report"]=candidate_count
    metrics["candidate_geojson_count"]=len(features)
    metrics["candidate_ids"]=ids
    checks=[
      {"check":"same_platform_orbit_and_relative_orbit_declared","passed":same_identity},
      {"check":"acquisition_interval_between_0_and_45_days","passed":interval_reasonable},
      {"check":"explicit_linear_scale_tags_for_four_assets","passed":linear_tags},
      {"check":"native_grid_no_resampling_declared","passed":no_resampling},
      {"check":"eight_band_raster_structure_and_epsg32630","passed":structure},
      {"check":"common_valid_pixels_exist","passed":mask_count_ok},
      {"check":"paired_band_valid_masks_identical","passed":mask_equal},
      {"check":"linear_to_db_conversion_reproduces_stored_values","passed":conversion_ok},
      {"check":"candidate_report_geojson_lineage_consistent","passed":lineage_ok}
    ]
    for c in checks:
        if not c["passed"]: errors.append(c["check"])
    # Environmental confounders are explicitly tracked as missing, not silently assumed absent.
    env={
      "rainfall_at_acquisition_and_between_dates":"NOT_CHECKED",
      "soil_moisture_independent_product":"NOT_CHECKED",
      "vegetation_change_independent_product":"NOT_CHECKED",
      "construction_or_surface_disturbance_records":"NOT_CHECKED",
      "incidence_angle_per_pixel_normalization":"NOT_VERIFIED",
      "scene_specific_calibration_auxiliary_layers":"NOT_VERIFIED",
      "independent_ground_control_for_absolute_geolocation":"NOT_AVAILABLE_IN_THIS_AUDIT"
    }
    result={
      "version":"V8.64",
      "generated_at_utc":datetime.utcnow().isoformat(timespec="seconds")+"Z",
      "status":"V864_COMPARABILITY_QA_PASS" if not errors else "V864_COMPARABILITY_QA_BLOCKED",
      "summary":{"checks_passed":sum(c["passed"] for c in checks),"checks_total":len(checks),
        "error_count":len(errors),"acquisition_interval_days":round(interval,6),
        "candidate_count":len(features),"common_valid_pixels_all_eight_bands":metrics["common_valid_pixels_all_eight_bands"]},
      "metrics":metrics,"checks":checks,"errors":errors,
      "environmental_confounders":env,
      "decision":{
        "temporal_pairing_screen_passed":bool(same_identity and interval_reasonable),
        "radiometric_encoding_consistency_passed":bool(linear_tags and conversion_ok),
        "native_grid_comparability_passed":bool(no_resampling and structure and mask_equal),
        "scene_specific_rtc_calibration_provenance_certified":False,
        "environmental_confounders_ruled_out":False,
        "candidate_ranking_modified":False,"candidate_coordinates_modified":False,
        "candidate_count_modified":False,"leaks_confirmed":0,
        "field_verification_required":True,
        "interpretation":"A pass establishes internal pair/raster comparability checks only. It does not certify scene-specific RTC calibration, eliminate environmental causes, establish survey-grade GPS accuracy, or diagnose a leak."
      },
      "integrity":{"synthetic_data_used":False,"coordinates_fabricated":False,
        "main_modified":False,"commerce_modified":False,"production_deployed":False}
    }
    OUT.write_text(json.dumps(result,indent=2,ensure_ascii=False))
    print(json.dumps({"status":result["status"],"summary":result["summary"],
      "checks":checks,"errors":errors,"environmental_confounders":env,
      "candidate_ranking_modified":False,"candidate_coordinates_modified":False,
      "leaks_confirmed":0},indent=2,ensure_ascii=False))
    if errors: raise SystemExit(2)

if __name__=="__main__": main()
