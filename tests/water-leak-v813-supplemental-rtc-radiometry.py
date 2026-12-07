#!/usr/bin/env python3
"""V8.13 supplemental Sentinel-1 RTC product/radiometry audit.
Read-only diagnostics. No candidate coordinates or leak classifications."""
import json, math, requests, numpy as np, rasterio
from rasterio.warp import transform_bounds
from rasterio.windows import from_bounds, Window

API="https://planetarycomputer.microsoft.com/api/stac/v1"
SIGN="https://planetarycomputer.microsoft.com/api/sas/v1/sign"
BBOX=[-4.10,5.37,-3.95,5.50]
IDS=[
 "S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A_rtc",
 "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_rtc"
]
report={"version":"V8.13-supplemental-rtc-radiometry-audit","pair_ids":IDS,
 "scope":"metadata and value-distribution audit only","gps_candidates_enabled":False,
 "leak_diagnosis_enabled":False,"status":"BLOCKED","collection":{},"scenes":[],"bands":{}}

def get(url, **kw):
 r=requests.get(url,timeout=90,**kw); r.raise_for_status(); return r.json()

def signed(href):
 return get(SIGN,params={"href":href})["href"]

def safe_tags(ds):
 out={"dataset":ds.tags(),"band_1":ds.tags(1)}
 try: out["image_structure"]=ds.tags(ns="IMAGE_STRUCTURE")
 except Exception: pass
 try: out["rio_overview"]=ds.tags(ns="rio_overview")
 except Exception: pass
 return out

def main():
 coll=get(API+"/collections/sentinel-1-rtc")
 desc=coll.get("description","")
 assets=coll.get("item_assets",{})
 report["collection"]={
  "id":coll.get("id"),"title":coll.get("title"),"providers":coll.get("providers"),
  "description":desc,"vv_asset_definition":assets.get("vv"),
  "vh_asset_definition":assets.get("vh"),
  "declares_radiometrically_terrain_corrected":"Radiometrically Terrain Corrected" in desc,
  "declares_calibrated_intensity":"converted to calibrated intensity" in desc,
  "declares_gamma_flattening":"gamma" in desc.lower(),
  "official_collection_url":API+"/collections/sentinel-1-rtc"
 }
 if not (report["collection"]["declares_calibrated_intensity"] and report["collection"]["declares_gamma_flattening"]):
  raise RuntimeError("Collection documentation did not expose expected calibration/RTC statements")
 items={}
 for ident in IDS:
  item=get(API+"/collections/sentinel-1-rtc/items/"+ident)
  items[ident]=item
  report["scenes"].append({
   "id":ident,"datetime":item.get("properties",{}).get("datetime"),
   "platform":item.get("properties",{}).get("platform"),
   "orbit_state":item.get("properties",{}).get("sat:orbit_state"),
   "relative_orbit":item.get("properties",{}).get("sat:relative_orbit"),
   "instrument_mode":item.get("properties",{}).get("sar:instrument_mode"),
   "product_type":item.get("properties",{}).get("sar:product_type"),
   "polarizations":item.get("properties",{}).get("sar:polarizations"),
   "selected_properties":{k:v for k,v in item.get("properties",{}).items()
    if any(x in k.lower() for x in ("processing","calibration","product","orbit","platform","sar","rtc"))}
  })
 for pol in ("vv","vh"):
  rows=[]
  for ident in IDS:
   item=items[ident]
   if pol not in item.get("assets",{}): raise RuntimeError(ident+" missing "+pol)
   asset=item["assets"][pol]
   href=signed(asset["href"])
   with rasterio.open(href) as ds:
    bounds=transform_bounds("EPSG:4326",ds.crs,*BBOX,densify_pts=21)
    win=from_bounds(*bounds,transform=ds.transform).round_offsets().round_lengths()
    c=max(0,int(win.col_off)); r=max(0,int(win.row_off))
    w=max(0,min(int(win.width),ds.width-c)); h=max(0,min(int(win.height),ds.height-r))
    if w<1 or h<1: raise RuntimeError("AOI does not intersect "+ident+" "+pol)
    # Bound memory while retaining a deterministic central sample.
    maxdim=1800
    step=max(1,math.ceil(max(w,h)/maxdim))
    arr=ds.read(1,window=Window(c,r,w,h),out_shape=(math.ceil(h/step),math.ceil(w/step)),
                masked=True)
    vals=np.asarray(arr.compressed(),dtype="float64")
    vals=vals[np.isfinite(vals)]
    positive=vals[vals>0]
    if len(vals)<1000 or len(positive)<1000: raise RuntimeError("Insufficient valid positive pixels "+ident+" "+pol)
    q=np.percentile(positive,[1,5,25,50,75,95,99])
    db=10*np.log10(positive)
    rows.append({
     "id":ident,"asset_title":asset.get("title"),"asset_description":asset.get("description"),
     "stac_raster_bands":asset.get("raster:bands"),"crs":str(ds.crs),
     "resolution":list(ds.res),"shape":[ds.height,ds.width],"dtype":ds.dtypes[0],
     "nodata":ds.nodata,"scales":list(ds.scales),"offsets":list(ds.offsets),
     "units":list(ds.units) if ds.units else None,"descriptions":list(ds.descriptions),
     "tags":safe_tags(ds),"sample_step":step,"valid_sample_count":int(len(vals)),
     "positive_sample_count":int(len(positive)),"nonpositive_sample_count":int(len(vals)-len(positive)),
     "positive_linear_gamma0_quantiles_p01_p05_p25_p50_p75_p95_p99":[float(x) for x in q],
     "derived_db_quantiles_p01_p05_p25_p50_p75_p95_p99":[float(x) for x in np.percentile(db,[1,5,25,50,75,95,99])],
     "mean_linear_gamma0":float(np.mean(positive))
    })
  report["bands"][pol]=rows
  a,b=rows
  report["bands"][pol+"_comparison"]={
   "median_ratio_B_over_A":float(b["positive_linear_gamma0_quantiles_p01_p05_p25_p50_p75_p95_p99"][3]/
      a["positive_linear_gamma0_quantiles_p01_p05_p25_p50_p75_p95_p99"][3]),
   "interpretation":"Distribution comparison only; acquisition/scene differences remain possible and no leak inference is made."
  }
 report["status"]="PRODUCT_CALIBRATION_DOCUMENTED_NUMERIC_METADATA_REVIEW_REQUIRED"
 report["conclusion"]=(
  "The official Microsoft Planetary Computer collection documents calibrated intensity and gamma-based "
  "radiometric terrain correction; VV/VH assets are described as terrain-corrected gamma-nought. "
  "The GeoTIFF tags alone do not expose a complete physical-units declaration. Positive linear values "
  "can be represented in dB as 10*log10(value), but this audit does not independently validate calibration "
  "coefficients or sub-pixel co-registration. Distribution differences are not leak evidence. "
  "No GPS candidates or leak diagnosis were produced.")
 with open("v813-supplemental-rtc-radiometry-report.json","w") as f: json.dump(report,f,indent=2)
 print(json.dumps({"status":report["status"],"bands":report["bands"],"conclusion":report["conclusion"]},indent=2))

if __name__=="__main__":
 try: main()
 except Exception as e:
  report["blocker"]=str(e)
  with open("v813-supplemental-rtc-radiometry-report.json","w") as f: json.dump(report,f,indent=2)
  raise
