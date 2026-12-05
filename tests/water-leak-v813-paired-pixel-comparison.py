#!/usr/bin/env python3
"""V8.13 paired-pixel Sentinel-1 RTC comparison on A's geospatial grid.
No source files are modified. No GPS candidates or leak labels are produced."""
import json, math, requests, numpy as np, rasterio
from rasterio.warp import transform_bounds, reproject, Resampling
from rasterio.windows import from_bounds, Window

API="https://planetarycomputer.microsoft.com/api/stac/v1"
SIGN="https://planetarycomputer.microsoft.com/api/sas/v1/sign"
BBOX=[-4.10,5.37,-3.95,5.50]
PAIR=[
 "S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A_rtc",
 "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_rtc"]
out={"version":"V8.13-paired-pixel-comparison","pair_ids":PAIR,
 "status":"BLOCKED","method":"B bilinearly sampled onto A geospatial grid; common valid positive pixels only",
 "independent_subpixel_coregistration_certified":False,
 "gps_candidates_enabled":False,"leak_diagnosis_enabled":False,"polarizations":{}}

def get(url,params=None):
 r=requests.get(url,params=params,timeout=90); r.raise_for_status(); return r.json()
def signed(href):
 d=get(SIGN,{"href":href})
 if not d.get("href"): raise RuntimeError("SAS signer returned no href")
 return d["href"]
def stats(a,b):
 d=b-a
 q=[1,5,25,50,75,95,99]
 corr=float(np.corrcoef(a,b)[0,1])
 med=float(np.median(d)); mad=float(np.median(np.abs(d-med)))
 # symmetric percentage difference avoids unstable B/A ratios near zero
 denom=(np.abs(a)+np.abs(b))/2
 spd=100*(b-a)/np.maximum(denom,1e-12)
 return {
  "paired_pixel_count":int(a.size),
  "A_quantiles_p01_p05_p25_p50_p75_p95_p99":[float(x) for x in np.percentile(a,q)],
  "B_quantiles_p01_p05_p25_p50_p75_p95_p99":[float(x) for x in np.percentile(b,q)],
  "B_minus_A_quantiles_p01_p05_p25_p50_p75_p95_p99":[float(x) for x in np.percentile(d,q)],
  "difference_mean":float(np.mean(d)),"difference_median":med,
  "difference_mad":mad,"difference_std":float(np.std(d)),
  "pearson_correlation":corr,
  "symmetric_percent_difference_median":float(np.median(spd)),
  "symmetric_percent_difference_p05_p95":[float(x) for x in np.percentile(spd,[5,95])],
  "interpretation":"Descriptive paired-pixel differences only; not a leak indicator."
 }
def main():
 items=[get(API+"/collections/sentinel-1-rtc/items/"+i) for i in PAIR]
 props=[]
 for item in items:
  p=item.get("properties",{})
  props.append({"id":item["id"],"datetime":p.get("datetime"),"platform":p.get("platform"),
   "orbit_state":p.get("sat:orbit_state"),"relative_orbit":p.get("sat:relative_orbit"),
   "instrument_mode":p.get("sar:instrument_mode"),"polarizations":p.get("sar:polarizations")})
 out["scene_metadata"]=props
 if props[0]["platform"]!=props[1]["platform"] or props[0]["relative_orbit"]!=props[1]["relative_orbit"]:
  raise RuntimeError("Selected scenes differ in platform or relative orbit")
 for pol in ("vv","vh"):
  href_a=signed(items[0]["assets"][pol]["href"])
  href_b=signed(items[1]["assets"][pol]["href"])
  with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",GDAL_HTTP_MAX_RETRY="3"):
   with rasterio.open(href_a) as a, rasterio.open(href_b) as b:
    if a.crs!=b.crs: raise RuntimeError(pol+": CRS mismatch")
    bounds=transform_bounds("EPSG:4326",a.crs,*BBOX,densify_pts=21)
    left=max(a.bounds.left,b.bounds.left,bounds[0]); bottom=max(a.bounds.bottom,b.bounds.bottom,bounds[1])
    right=min(a.bounds.right,b.bounds.right,bounds[2]); top=min(a.bounds.top,b.bounds.top,bounds[3])
    win=from_bounds(left,bottom,right,top,transform=a.transform).round_offsets().round_lengths()
    c=max(0,int(win.col_off)); r=max(0,int(win.row_off))
    w=min(a.width-c,int(win.width)); h=min(a.height-r,int(win.height))
    if w<64 or h<64: raise RuntimeError(pol+": common area too small")
    win=Window(c,r,w,h); tr=rasterio.windows.transform(win,a.transform)
    aa=a.read(1,window=win,masked=True).filled(np.nan).astype("float32")
    bb=np.full((h,w),np.nan,dtype="float32")
    reproject(source=rasterio.band(b,1),destination=bb,src_transform=b.transform,src_crs=b.crs,
     src_nodata=b.nodata,dst_transform=tr,dst_crs=a.crs,dst_nodata=np.nan,
     resampling=Resampling.bilinear,init_dest_nodata=True)
    valid=np.isfinite(aa)&np.isfinite(bb)&(aa>0)&(bb>0)
    n=int(valid.sum())
    if n<5000: raise RuntimeError(pol+": fewer than 5000 common positive pixels")
    av=aa[valid].astype("float64"); bv=bb[valid].astype("float64")
    out["polarizations"][pol]={
     "crs":str(a.crs),"pixel_size":list(a.res),"window_shape":[h,w],
     "valid_positive_A_and_B":n,"valid_fraction":float(n/(h*w)),
     "A_nodata":a.nodata,"B_nodata":b.nodata,
     "A_scale":list(a.scales),"B_scale":list(b.scales),
     "A_units":list(a.units) if a.units else None,"B_units":list(b.units) if b.units else None,
     "comparison":stats(av,bv)}
 out["status"]="PAIRED_PIXEL_COMPARISON_COMPLETED_REVIEW_REQUIRED"
 out["limitations"]=(
  "This compares the same map-grid locations after resampling B onto A's grid. It does not independently "
  "prove sub-pixel co-registration: prior ORB/RANSAC diagnostics are not surveyed ground control, and their "
  "95th-percentile residuals require review. No radiometric normalization between dates is applied. "
  "Differences can reflect surface moisture, vegetation, roughness, incidence geometry or other scene effects. "
  "No leak diagnosis, suspect point, or GPS candidate is produced.")
 with open("v813-paired-pixel-comparison-report.json","w") as f: json.dump(out,f,indent=2)
 print(json.dumps(out,indent=2))
if __name__=="__main__":
 try: main()
 except Exception as e:
  out["blocker"]=str(e)
  with open("v813-paired-pixel-comparison-report.json","w") as f: json.dump(out,f,indent=2)
  raise
