#!/usr/bin/env python3
"""V8.13.4 read-only OPERA RTC radiometric/geometric metadata audit.
No raster modification, resampling, GPS candidates, or leak classification.
"""
import importlib.util, json, math, re
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import rasterio
from affine import Affine
from rasterio.windows import Window, from_bounds
from rasterio.warp import transform_bounds

BASE=Path("tests/water-leak-v813-asf-opera-native-raster-auth-qa.py")
OUT=Path("v8134-radiometric-geometric-audit.json")
AOI=[-4.10,5.37,-3.95,5.50]
BURSTS=("T037_078371_IW2","T037_078370_IW2")
DATES={"2026-11-11","2026-11-23"}
EXPECTED_CRS="EPSG:32630"
spec=importlib.util.spec_from_file_location("base_qa",BASE)
base=importlib.util.module_from_spec(spec); spec.loader.exec_module(base)
report={
 "version":"V8.13.4-radiometric-geometric-audit-1.0",
 "mode":"READ_ONLY_PROVIDER_METADATA_RASTER_VALUE_AND_GEOREFERENCE_AUDIT",
 "generated_at_utc":None,"aoi_bbox_wgs84":AOI,
 "source_rasters_modified":False,"full_files_downloaded":False,
 "resampling":"NONE","gps_candidates_enabled":False,"leak_diagnosis_enabled":False,
 "independent_radiometric_calibration_certified":False,
 "absolute_geolocation_accuracy_certified":False,
 "products":[],"burst_pairs":[],"decision":"NOT_STARTED"
}
KEY_TERMS=("radiometr","calibrat","gamma","sigma","beta","backscatter","unit","scale","offset",
           "processing","rtc","geocod","geoloc","orbit","incidence","noise","terrain","ellipsoid")
def safe_meta(value,depth=0):
    if depth>5: return "<depth-limited>"
    if isinstance(value,dict):
        return {str(k):safe_meta(v,depth+1) for k,v in value.items()
                if not re.search(r"url|href|token|credential|password|secret",str(k),re.I)}
    if isinstance(value,list): return [safe_meta(x,depth+1) for x in value[:100]]
    if isinstance(value,(str,int,float,bool)) or value is None: return value
    return str(value)[:500]
def relevant_metadata(obj):
    found={}
    if isinstance(obj,dict):
        for k,v in obj.items():
            if any(t in str(k).lower() for t in KEY_TERMS):
                found[str(k)]=safe_meta(v)
            if isinstance(v,dict):
                nested=relevant_metadata(v)
                if nested: found[str(k)]=nested
    return found
def stats(values):
    x=np.asarray(values,dtype=np.float64)
    x=x[np.isfinite(x)]
    if not x.size: return {"count":0}
    q02,q50,q98=np.percentile(x,[2,50,98])
    return {"count":int(x.size),"min":float(np.min(x)),"p02":float(q02),
            "median":float(q50),"mean":float(np.mean(x)),"p98":float(q98),
            "max":float(np.max(x)),"stddev":float(np.std(x))}
def inspect(url, item, pol):
    signed=base.resolve_asset_url(url)
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",GDAL_HTTP_MULTIRANGE="YES",
                      GDAL_HTTP_MAX_RETRY="3",GDAL_HTTP_RETRY_DELAY="1"):
        with rasterio.open(signed) as ds:
            if ds.count<1: raise ValueError("Raster has no bands")
            bounds=transform_bounds("EPSG:4326",ds.crs,*AOI,densify_pts=21)
            win=from_bounds(*bounds,transform=ds.transform)
            c0=max(0,math.floor(win.col_off)); r0=max(0,math.floor(win.row_off))
            c1=min(ds.width,math.ceil(win.col_off+win.width)); r1=min(ds.height,math.ceil(win.row_off+win.height))
            if c1<=c0 or r1<=r0: raise ValueError("AOI does not intersect raster")
            arr=ds.read(1,window=Window(c0,r0,c1-c0,r1-r0),masked=True)
            raw=np.asarray(arr.compressed(),dtype=np.float64)
            raw=raw[np.isfinite(raw)]
            scale=float(ds.scales[0]) if ds.scales else 1.0
            offset=float(ds.offsets[0]) if ds.offsets else 0.0
            physical=raw*scale+offset
            tags=ds.tags(); band_tags=ds.tags(1)
            all_tags={**tags,**{"BAND_"+str(k):v for k,v in band_tags.items()}}
            radiometric={k:v for k,v in all_tags.items()
                         if any(t in k.lower() for t in KEY_TERMS)}
            geometric_quality={k:v for k,v in all_tags.items()
                                if "qa_geometric_accuracy" in k.lower()}
            unit=(ds.units[0] if ds.units else None)
            finite_scale=math.isfinite(scale) and scale!=0
            finite_offset=math.isfinite(offset)
            transform=ds.transform
            bounds_native=[ds.bounds.left,ds.bounds.bottom,ds.bounds.right,ds.bounds.top]
            geo_checks={
             "crs_present":ds.crs is not None,
             "expected_epsg_32630":str(ds.crs)==EXPECTED_CRS,
             "affine_transform_finite":all(math.isfinite(float(x)) for x in list(transform)[:6]),
             "pixel_resolution_30m":abs(abs(ds.res[0])-30)<1e-6 and abs(abs(ds.res[1])-30)<1e-6,
             "bounds_finite":all(math.isfinite(float(x)) for x in bounds_native),
             "pixel_basis_north_up":abs(transform.b)<1e-10 and abs(transform.d)<1e-10 and transform.a>0 and transform.e<0
            }
            # Record robust tail counts; do not label extremes erroneous without provider thresholds.
            tail={"below_p02":int(np.count_nonzero(physical<np.percentile(physical,2))) if physical.size else 0,
                  "above_p98":int(np.count_nonzero(physical>np.percentile(physical,98))) if physical.size else 0}
            return {
             "polarization":pol.upper(),"provider_product_name":item.get("name"),
             "acquisition_time":item.get("start_time"),"platform":item.get("platform"),
             "orbit_direction":item.get("direction"),"relative_orbit":item.get("relative_orbit"),
             "raster":{"driver":ds.driver,"band_count":ds.count,"width":ds.width,"height":ds.height,
              "crs":str(ds.crs),"transform":[float(x) for x in list(transform)[:6]],
              "bounds_native":bounds_native,"resolution":[float(x) for x in ds.res],
              "dtype":ds.dtypes[0],"nodata":ds.nodata,"scale":scale,"offset":offset,
              "unit":unit,"dataset_tags":safe_meta(tags),"band_tags":safe_meta(band_tags),
              "aoi_window":[c0,r0,c1-c0,r1-r0],"raw_stored_value_stats":stats(raw),
              "scale_offset_applied_descriptive_stats":stats(physical),"tail_counts_vs_own_percentiles":tail},
             "radiometric_metadata_evidence":radiometric,
             "provider_geometric_accuracy_metadata_evidence":geometric_quality,
             "radiometric_checks":{"scale_finite_nonzero":finite_scale,"offset_finite":finite_offset,
              "unit_documented":bool(unit),"calibration_or_backscatter_convention_explicitly_documented":bool(radiometric),
              "calibration_independently_verified":False},
             "georeferencing_metadata_checks":geo_checks,
             "georeferencing_metadata_pass":all(geo_checks.values()),
             "physical_value_interpretation":"Scale/offset applied as stored in raster metadata; physical unit and calibration convention remain unverified unless explicitly documented."
            }
def main():
    rows=base.fetch_catalogue()
    compact=[base.compact(r) for r in rows]
    report["catalogue_count"]=len(rows)
    for burst in BURSTS:
        chosen={}
        raw_by_day={}
        for raw,item in zip(rows,compact):
            day=str(item.get("start_time",""))[:10]
            if item.get("burst_id")==burst and item.get("platform")=="Sentinel-1C" and \
               str(item.get("direction","")).upper()=="DESCENDING" and str(item.get("relative_orbit"))=="37" and day in DATES:
                chosen.setdefault(day,item); raw_by_day.setdefault(day,raw)
        pair={"burst_id":burst,"status":"BLOCKED","acquisitions":{},"polarizations":{}}
        if not DATES.issubset(chosen):
            pair["reason"]="Expected Sentinel-1C descending relative-orbit-37 acquisitions missing"
            report["burst_pairs"].append(pair); continue
        pair["acquisitions"]={d:chosen[d].get("start_time") for d in sorted(DATES)}
        for pol in ("vv","vh"):
            results={}
            for day in sorted(DATES):
                item=chosen[day]
                try:
                    results[day]=inspect(item.get(pol+"_url"),item,pol)
                    report["products"].append(results[day])
                except Exception as e:
                    results[day]={"status":"BLOCKED","error_type":type(e).__name__,"reason":str(e)[:800]}
            comparison={"status":"BLOCKED","acquisitions":results}
            if len(results)==2 and all("raster" in x for x in results.values()):
                a,b=results[sorted(DATES)[0]],results[sorted(DATES)[1]]
                ra,rb=a["raster"],b["raster"]
                grid_ok=(ra["crs"]==rb["crs"] and ra["resolution"]==rb["resolution"] and
                         ra["transform"]==rb["transform"])
                comparison.update({"native_grid_metadata_identical":grid_ok,
                    "A_B_scale_offset_consistent":ra["scale"]==rb["scale"] and ra["offset"]==rb["offset"],
                    "A_B_units_consistent":ra["unit"]==rb["unit"],
                    "absolute_geolocation_accuracy":"NOT_CERTIFIED_NO_INDEPENDENT_GROUND_CONTROL",
                    "status":"METADATA_AUDIT_COMPLETED_REVIEW_REQUIRED"})
            pair["polarizations"][pol]=comparison
        pair["status"]="METADATA_AUDIT_COMPLETED_REVIEW_REQUIRED" if all(
            x.get("status")=="METADATA_AUDIT_COMPLETED_REVIEW_REQUIRED" for x in pair["polarizations"].values()) else "PARTIAL_OR_BLOCKED"
        report["burst_pairs"].append(pair)
    opened=len(report["products"])
    geo_pass=sum(1 for p in report["products"] if p["georeferencing_metadata_pass"])
    report["summary"]={"raster_assets_opened":opened,"georeferencing_metadata_pass":geo_pass,
      "georeferencing_metadata_not_pass":opened-geo_pass,
      "unit_documented":sum(1 for p in report["products"] if p["radiometric_checks"]["unit_documented"]),
      "explicit_radiometric_convention_metadata_found":sum(1 for p in report["products"] if p["radiometric_checks"]["calibration_or_backscatter_convention_explicitly_documented"]),
      "calibration_independently_verified":False,"ground_control_available":False,
      "provider_geometric_accuracy_metadata_available":sum(1 for p in report["products"] if p["provider_geometric_accuracy_metadata_evidence"])}
    complete=(opened==8 and geo_pass==8)
    report["decision"]="RASTER_METADATA_AUDIT_COMPLETED_REVIEW_REQUIRED" if complete else "RASTER_METADATA_AUDIT_INCOMPLETE_OR_GEOREFERENCE_CHECK_FAILED"
    report["limitations"]=[
      "Raster scale and offset are applied only as encoded by provider raster metadata; this does not independently certify calibration.",
      "A metadata field mentioning radiometry/calibration is evidence of documentation, not independent proof of physical calibration or correct gamma0/sigma0 convention.",
      "Units are reported exactly as exposed by the raster driver; missing units remain undocumented and are not inferred.",
      "Percentile tails are descriptive diagnostics, not outlier rejection thresholds or evidence of bad data.",
      "CRS, affine transform, bounds and resolution are metadata checks; absolute positional accuracy requires independent ground control or validated geolocation evidence.",
      "No resampling, source modification, GPS candidate generation, leak classification, or field diagnosis."
    ]
    return 0 if complete else 2
if __name__=="__main__":
    code=2
    try: code=main()
    except Exception as e:
        report["fatal_error"]={"type":type(e).__name__,"message":str(e)[:1200]}
        report["decision"]="V8134_FATAL_AUDIT_ERROR"
    finally:
        report["generated_at_utc"]=datetime.now(timezone.utc).isoformat()
        OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
        print(json.dumps(report,indent=2,ensure_ascii=False))
    raise SystemExit(code)
