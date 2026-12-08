#!/usr/bin/env python3
"""Read-only preliminary OPERA RTC-S1 native-pixel A/B comparison QA.

This computes descriptive differences only on finite, unmasked common native
pixels. It does not apply OPERA static/layover/shadow/RFI quality masks,
independently certify calibration/geolocation, diagnose leaks, or emit GPS.
"""
import importlib.util, json, math
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import rasterio
from affine import Affine
from rasterio.windows import Window

BASE = Path("tests/water-leak-v813-asf-opera-native-raster-auth-qa.py")
OUT = Path("v813-asf-pixel-ab-comparison-qa.json")
spec = importlib.util.spec_from_file_location("base_qa", BASE)
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)

report = {
 "version":"V8.13-OPERA-native-pixel-AB-QA-0.1",
 "generated_at_utc":None,
 "source":"ASF / NASA OPERA RTC-S1",
 "method":"same-burst, same-platform, same-relative-orbit, same-pass, same-polarization; exact native-grid overlap; no resampling",
 "quality_mask_applied":False,
 "independent_radiometric_calibration":False,
 "absolute_geolocation_validated":False,
 "gps_candidates_enabled":False,
 "leak_diagnosis_enabled":False,
 "pairs":[],
 "decision":"NOT_STARTED"
}

def open_asset(url):
 signed = base.resolve_asset_url(url)
 return rasterio.open(signed)

def stats(a, b):
 ma=np.ma.getmaskarray(a); mb=np.ma.getmaskarray(b)
 av=np.asarray(a.data,dtype=np.float64); bv=np.asarray(b.data,dtype=np.float64)
 valid=(~ma)&(~mb)&np.isfinite(av)&np.isfinite(bv)
 n=int(valid.sum())
 if n==0:
  return {"common_valid_pixels":0,"status":"NO_COMMON_VALID_PIXELS"}
 x=av[valid]; y=bv[valid]; d=y-x
 return {
  "common_valid_pixels":n,
  "A_valid_pixels_in_window":int((~ma & np.isfinite(av)).sum()),
  "B_valid_pixels_in_window":int((~mb & np.isfinite(bv)).sum()),
  "A_mean_gamma0":float(np.mean(x)),
  "B_mean_gamma0":float(np.mean(y)),
  "difference_B_minus_A_mean":float(np.mean(d)),
  "difference_median":float(np.median(d)),
  "difference_stddev":float(np.std(d)),
  "difference_p02":float(np.percentile(d,2)),
  "difference_p98":float(np.percentile(d,98)),
  "mean_absolute_difference":float(np.mean(np.abs(d))),
  "relative_mean_change_percent":float(100*(np.mean(y)-np.mean(x))/np.mean(x)) if np.mean(x)!=0 else None,
  "status":"PRELIMINARY_DESCRIPTIVE_DIFFERENCE_ONLY"
 }

def compare_one(a_rec,b_rec,pol,burst):
 result={"burst_id":burst,"polarization":pol,"status":"BLOCKED"}
 ua=a_rec.get(pol+"_url"); ub=b_rec.get(pol+"_url")
 if not ua or not ub:
  result["reason"]="missing polarization asset URL"; return result
 with open_asset(ua) as da, open_asset(ub) as db:
  if str(da.crs)!=str(db.crs):
   result["reason"]="CRS mismatch"; return result
  if da.count<1 or db.count<1:
   result["reason"]="missing raster band"; return result
  off,err=base.integer_grid_offset(da.transform,db.transform)
  if err:
   result["reason"]=err; return result
  dc,dr=off
  # Transform AOI into each dataset's pixel coordinates, then intersect in A grid.
  from rasterio.warp import transform_bounds
  from rasterio.windows import from_bounds
  bounds_a=transform_bounds("EPSG:4326",da.crs,*base.AOI,densify_pts=21)
  bounds_b=transform_bounds("EPSG:4326",db.crs,*base.AOI,densify_pts=21)
  wa=from_bounds(*bounds_a,transform=da.transform)
  wb=from_bounds(*bounds_b,transform=db.transform)
  ac0=max(0,math.floor(wa.col_off)); ar0=max(0,math.floor(wa.row_off))
  ac1=min(da.width,math.ceil(wa.col_off+wa.width)); ar1=min(da.height,math.ceil(wa.row_off+wa.height))
  bc0=max(0,math.floor(wb.col_off)); br0=max(0,math.floor(wb.row_off))
  bc1=min(db.width,math.ceil(wb.col_off+wb.width)); br1=min(db.height,math.ceil(wb.row_off+wb.height))
  c0=max(ac0,bc0+dc); r0=max(ar0,br0+dr)
  c1=min(ac1,bc1+dc); r1=min(ar1,br1+dr)
  if c1<=c0 or r1<=r0:
   result["reason"]="no common native-grid AOI window"; return result
  width,height=c1-c0,r1-r0
  win_a=Window(c0,r0,width,height)
  win_b=Window(c0-dc,r0-dr,width,height)
  aa=da.read(1,window=win_a,masked=True)
  bb=db.read(1,window=win_b,masked=True)
  result.update({
   "native_grid_offset_B_in_A_pixels":[dc,dr],
   "common_window_A_pixels":[c0,r0,width,height],
   "window_shape":[height,width],
   "resolution_meters":list(da.res),
   "A_scale_offset":[float(da.scales[0]),float(da.offsets[0])],
   "B_scale_offset":[float(db.scales[0]),float(db.offsets[0])],
   "pixel_statistics":stats(aa,bb),
   "quality_mask_applied":False,
   "interpretation":"Descriptive RTC gamma0 pixel differences only; no leak inference."
  })
  if list(da.scales)!=list(db.scales) or list(da.offsets)!=list(db.offsets):
   result["status"]="BLOCKED_SCALE_OFFSET_MISMATCH"
  elif result["pixel_statistics"].get("common_valid_pixels",0)==0:
   result["status"]="BLOCKED_NO_COMMON_VALID_PIXELS"
  else:
   result["status"]="PRELIMINARY_PIXEL_COMPARISON_REQUIRES_QUALITY_REVIEW"
  return result

def main():
 rows=[base.compact(x) for x in base.fetch_catalogue()]
 report["catalogue_result_count"]=len(rows)
 for burst in base.BURSTS:
  group=[x for x in rows if x["burst_id"]==burst and x["platform"]=="Sentinel-1C"
   and str(x["direction"]).upper()=="DESCENDING" and str(x["relative_orbit"])=="37"]
  byday={}
  for x in sorted(group,key=lambda q:q["start_time"]): byday.setdefault(str(x["start_time"])[:10],x)
  if "2026-11-11" not in byday or "2026-11-23" not in byday:
   report["pairs"].append({"burst_id":burst,"status":"BLOCKED","reason":"required repeat acquisitions missing"}); continue
  a,b=byday["2026-11-11"],byday["2026-11-23"]
  pair={"burst_id":burst,"acquisitions":[a["name"],b["name"]],"polarizations":{}}
  for pol in ("vv","vh"):
   try: pair["polarizations"][pol]=compare_one(a,b,pol,burst)
   except Exception as e:
    pair["polarizations"][pol]={"status":"BLOCKED","error_type":type(e).__name__,"error":str(e)[:1200]}
  report["pairs"].append(pair)
 statuses=[p.get("status") for pair in report["pairs"] for p in pair.get("polarizations",{}).values()]
 if statuses and all(s=="PRELIMINARY_PIXEL_COMPARISON_REQUIRES_QUALITY_REVIEW" for s in statuses):
  report["decision"]="PRELIMINARY_PIXEL_DIFFERENCES_COMPUTED_QUALITY_MASK_AND_SCIENTIFIC_REVIEW_REQUIRED"
 elif statuses:
  report["decision"]="PARTIAL_PIXEL_COMPARISON_BLOCKED_OR_REVIEW_REQUIRED"
 else:
  report["decision"]="NO_PIXEL_COMPARISON_COMPLETED"
 report["limitations"]=[
  "No OPERA static/layover/shadow/RFI quality masks were applied; differences are exploratory only.",
  "No independent radiometric calibration certification or absolute geolocation validation.",
  "No resampling or synthetic GPS coordinates.",
  "RTC backscatter changes can reflect surface moisture, vegetation, roughness, construction, geometry, and other effects; they do not prove a leak or buried pipe.",
  "No leak diagnosis or GPS candidates were produced."
 ]
 return 0

if __name__=="__main__":
 code=2
 try: code=main()
 except Exception as e:
  report["decision"]="PIXEL_AB_QA_FATAL_ERROR"
  report["fatal_error"]={"type":type(e).__name__,"message":str(e)[:1500]}
 finally:
  report["generated_at_utc"]=datetime.now(timezone.utc).isoformat()
  OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
  print(json.dumps(report,indent=2,ensure_ascii=False))
 raise SystemExit(code)
