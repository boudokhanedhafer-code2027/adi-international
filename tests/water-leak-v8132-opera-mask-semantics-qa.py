#!/usr/bin/env python3
"""Read-only OPERA mask metadata semantics QA; no mask application or GPS output."""
import importlib.util, json, math, time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
import rasterio
from affine import Affine
from rasterio.windows import from_bounds, Window
from rasterio.warp import transform_bounds

BASE = Path("tests/water-leak-v813-asf-opera-native-raster-auth-qa.py")
OUT = Path("v8132b-opera-mask-retry-report-fix.json")
spec = importlib.util.spec_from_file_location("base_qa", BASE)
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)

TERMS = ("mask", "layover", "shadow", "static", "rfi", "noise", "quality", "valid")
TARGET_DATES = {"2026-11-11", "2026-11-23"}
BURSTS = ("T037_078371_IW2", "T037_078370_IW2")
report = {
 "version": "V8.13.2b-OPERA-mask-semantics-qa-1.1",
 "mode": "READ_ONLY_RASTER_METADATA_AND_PIXEL_VALUE_QA",
 "generated_at_utc": None,
 "mask_rasters_downloaded_in_full": False,
 "mask_values_decoded": False,
 "mask_semantics_validated": False,
 "mask_applied": False,
 "gps_candidates_enabled": False,
 "leak_diagnosis_enabled": False,
 "products": [],
 "decision": "NOT_STARTED"
}

def props(row):
 return row.get("properties", row) if isinstance(row, dict) else {}

def walk(value, path=""):
 out=[]
 if isinstance(value, dict):
  for k,v in value.items():
   out.extend(walk(v, path + "." + str(k)))
 elif isinstance(value, list):
  for i,v in enumerate(value):
   out.extend(walk(v, path + "[" + str(i) + "]"))
 elif isinstance(value, str) and value.lower().startswith(("http://","https://")):
  name=value.split("?",1)[0].rstrip("/").rsplit("/",1)[-1]
  if any(t in name.lower() for t in TERMS):
   out.append({"name":name[:240], "url":value, "field_path":path[:300]})
 return out

def parse_mask_semantics(dataset_tags):
 # Read the authoritative layer description from raster metadata; do not infer from filenames.
 tags={str(k).strip().upper():str(v) for k,v in (dataset_tags or {}).items()}
 description=tags.get("LAYER_DESCRIPTION","")
 normalized=" ".join(description.lower().replace(";"," ").split())
 required=(
  "0: not masked",
  "1: shadow",
  "2: layover",
  "3: layover and shadow",
  "255: invalid/fill value"
 )
 missing=[term for term in required if term not in normalized]
 return {
  "metadata_key":"LAYER_DESCRIPTION",
  "description":description,
  "documented_classes":{
   "0":"not masked",
   "1":"shadow",
   "2":"layover",
   "3":"layover and shadow",
   "255":"invalid/fill value"
  } if not missing else {},
  "validated":bool(description) and not missing,
  "missing_expected_class_descriptions":missing
 }

def grid_relation(mask, ref):
 if mask["crs"] != ref["crs"]:
  return {"aligned":False,"reason":"CRS differs"}
 a=Affine(*mask["transform"]); b=Affine(*ref["transform"])
 m=(~b)*a
 if any(abs(x-y)>1e-7 for x,y in zip((m.a,m.b,m.d,m.e),(1,0,0,1))):
  return {"aligned":False,"reason":"pixel basis/resolution/orientation differs"}
 dx,dy=m.c,m.f
 if abs(dx-round(dx))>1e-6 or abs(dy-round(dy))>1e-6:
  return {"aligned":False,"reason":"fractional pixel offset"}
 return {"aligned":True,"offset_pixels_mask_origin_in_reference":[int(round(dx)),int(round(dy))]}

def _inspect_once(url):
 signed=base.resolve_asset_url(url)
 with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",GDAL_HTTP_MULTIRANGE="YES",
                   GDAL_HTTP_MAX_RETRY="3",GDAL_HTTP_RETRY_DELAY="1"):
  with rasterio.open(signed) as ds:
   aoi=[-4.10, 5.37, -3.95, 5.50]
   bounds=transform_bounds("EPSG:4326", ds.crs, *aoi, densify_pts=21)
   win=from_bounds(*bounds, transform=ds.transform)
   c0=max(0, math.floor(win.col_off)); r0=max(0, math.floor(win.row_off))
   c1=min(ds.width, math.ceil(win.col_off+win.width)); r1=min(ds.height, math.ceil(win.row_off+win.height))
   if c1<=c0 or r1<=r0:
    raise ValueError("AOI does not intersect mask raster")
   arr=ds.read(1, window=Window(c0,r0,c1-c0,r1-r0), masked=True)
   vals=arr.compressed()
   # Summarize categorical values without assigning meanings.
   import numpy as np
   finite=vals[np.isfinite(vals)]
   unique,counts=np.unique(finite,return_counts=True)
   order=np.argsort(counts)[::-1][:64]
   value_counts=[{"value":float(unique[i]),"count":int(counts[i])} for i in order]
   return {
    "driver":ds.driver,"crs":str(ds.crs),"width":ds.width,"height":ds.height,
    "band_count":ds.count,"transform":list(ds.transform)[:6],
    "resolution":list(ds.res),"dtype":list(ds.dtypes),"nodata":ds.nodata,
    "scales":list(ds.scales),"offsets":list(ds.offsets),
    "band1_tags":ds.tags(1),"dataset_tags":ds.tags(),
    "aoi_window_pixels":[c0,r0,c1-c0,r1-r0],
    "pixel_count_read":int(finite.size),
    "distinct_value_count":int(unique.size),
    "value_counts_top64":value_counts,
    "value_count_truncated":bool(unique.size>64),
    "minimum":float(np.min(finite)) if finite.size else None,
    "maximum":float(np.max(finite)) if finite.size else None
   }

def inspect(url):
 # Retry transient ASF/CDN failures; each attempt resolves a fresh signed URL.
 attempts = 3
 for attempt in range(attempts):
  try:
   return _inspect_once(url)
  except Exception as exc:
   message = str(exc)
   transient = any(code in message for code in (
    'status=429', 'status=500', 'status=502', 'status=503', 'status=504',
    'HTTP response code 429', 'HTTP response code 500',
    'HTTP response code 502', 'HTTP response code 503', 'HTTP response code 504'))
   if not transient or attempt == attempts - 1:
    raise
   delay = 2 ** (attempt + 1)
   print('Transient ASF access failure; retry {}/{} after {}s ({})'.format(attempt + 2, attempts, delay, type(exc).__name__))
   time.sleep(delay)

def main():
 rows=base.fetch_catalogue()
 compact=[base.compact(r) for r in rows]
 for burst in BURSTS:
  matches=[]
  for raw,item in zip(rows,compact):
   if (item.get("burst_id")==burst and item.get("platform")=="Sentinel-1C"
       and str(item.get("direction","")).upper()=="DESCENDING"
       and str(item.get("relative_orbit"))=="37"
       and str(item.get("start_time",""))[:10] in TARGET_DATES):
    candidates=walk(props(raw))
    # De-duplicate URLs; never include signed URLs in the report.
    seen=set(); unique=[]
    for c in candidates:
     if c["url"] not in seen:
      seen.add(c["url"]); unique.append(c)
    product={"product_name":item.get("name"),"acquisition_time":item.get("start_time"),
             "burst_id":burst,"mask_candidate_count":len(unique),"mask_assets":[]}
    for c in unique:
     entry={"name":c["name"],"catalogue_field_path":c["field_path"],
            "raster_status":"NOT_TESTED"}
     try:
      meta=inspect(c["url"])
      entry["raster_status"]="OPEN_AND_READ_SUCCESS"
      entry["raster_metadata"]=meta
      entry["mask_semantics"]=parse_mask_semantics(meta.get("dataset_tags",{}))
      # Compare to matching polarization rasters from the same acquisition.
      relations={}
      for pol in ("vv","vh"):
       ref_url=item.get(pol+"_url")
       if ref_url:
        try: relations[pol]=grid_relation(meta,inspect_reference(ref_url))
        except Exception as e: relations[pol]={"checked":False,"error":type(e).__name__}
       else: relations[pol]={"checked":False,"reason":"reference polarization URL absent"}
      entry["alignment_to_polarization_rasters"]=relations
     except Exception as e:
      entry["raster_status"]="OPEN_OR_READ_FAILED"
      entry["error_type"]=type(e).__name__
      entry["error"]=str(e)[:600]
     product["mask_assets"].append(entry)
    matches.append(product)
  report["products"].append({"burst_id":burst,"matching_products":matches})
 total=sum(len(p["mask_assets"]) for b in report["products"] for p in b["matching_products"])
 opened=sum(1 for b in report["products"] for p in b["matching_products"] for a in p["mask_assets"] if a["raster_status"]=="OPEN_AND_READ_SUCCESS")
 semantics_checked=[a.get("mask_semantics",{}) for b in report["products"] for p in b["matching_products"] for a in p["mask_assets"] if a.get("raster_status")=="OPEN_AND_READ_SUCCESS"]
 semantics_validated=sum(1 for x in semantics_checked if x.get("validated"))
 report["summary"]={"catalogue_products":sum(len(b["matching_products"]) for b in report["products"]),
                    "mask_candidate_assets":total,"mask_rasters_opened_and_read":opened,
                    "mask_assets_open_failed":sum(1 for b in report["products"] for p in b["matching_products"] for a in p["mask_assets"] if a["raster_status"]=="OPEN_OR_READ_FAILED"),
                    "mask_semantics_checked":len(semantics_checked),
                    "mask_semantics_validated":semantics_validated,
                    "mask_semantics_validation_failed":sum(1 for x in semantics_checked if not x.get("validated")),
                    "mask_semantics_not_checked":total-len(semantics_checked)}
 report["mask_semantics_validated"]=bool(opened) and semantics_validated==opened and total==4
 if not opened:
  report["decision"]="NO_MASK_RASTER_SUCCESSFULLY_VALIDATED"
 elif report["mask_semantics_validated"]:
  report["decision"]="MASK_RASTERS_OPENED_AND_DOCUMENTED_SEMANTICS_VALIDATED"
 else:
  report["decision"]="MASK_RASTERS_OPENED_BUT_SEMANTICS_VALIDATION_INCOMPLETE"
 report["limitations"]=[
  "LAYER_DESCRIPTION is read from each raster dataset's metadata and checked against the five documented class descriptions.",
  "This QA validates documented class semantics only; it does not apply masks to VV/VH or recalculate A/B metrics.",
  "Alignment checks compare georeferencing metadata only; no resampling or mask application occurs.",
  "A successful raster read does not certify radiometric calibration, absolute geolocation, or leak detection.",
  "No GPS coordinates or leak diagnosis are produced."
 ]
 return 0

def inspect_reference(url):
 signed=base.resolve_asset_url(url)
 with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",GDAL_HTTP_MULTIRANGE="YES"):
  with rasterio.open(signed) as ds:
   return {"crs":str(ds.crs),"transform":list(ds.transform)[:6]}

if __name__=="__main__":
 code=2
 try: code=main()
 except Exception as e:
  report["decision"]="VALIDATION_FAILED"
  report["fatal_error"]={"type":type(e).__name__,"message":str(e)[:1200]}
 finally:
  report["generated_at_utc"]=datetime.now(timezone.utc).isoformat()
  OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
  print(json.dumps(report,indent=2,ensure_ascii=False))
 raise SystemExit(code)

# Revision: trigger isolated V8.13.2 metadata semantics validation.
