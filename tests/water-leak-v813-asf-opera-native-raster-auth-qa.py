#!/usr/bin/env python3
"""Read-only ASF OPERA RTC-S1 native-grid and raster metadata QA for Abobo.

Raster statistics are descriptive only; the separate OPERA quality mask is not yet applied.

Inspects two repeat-burst acquisition pairs and VV/VH GeoTIFFs. It does not
calibrate imagery, resample pixels, diagnose leaks, or generate GPS candidates.
"""
import json, math, os
from datetime import datetime, timezone
from pathlib import Path
import requests
import numpy as np
import rasterio
from affine import Affine
from rasterio.warp import transform_bounds
from rasterio.windows import Window, from_bounds

API = "https://api.daac.asf.alaska.edu/services/search/param"
AOI = [-4.10, 5.37, -3.95, 5.50]
WKT = "polygon((-4.10 5.37, -3.95 5.37, -3.95 5.50, -4.10 5.50, -4.10 5.37))"
START, END = "2026-11-11T00:00:00Z", "2026-11-24T23:59:59Z"
BURSTS = ("T037_078371_IW2", "T037_078370_IW2")
OUT = Path("v813-asf-opera-native-raster-qa.json")
session = requests.Session()
session.headers.update({"User-Agent":"ADI-Water-Leak-Finder-V8.13-OPERA-raster-QA/1.0"})
report = {
 "version":"V8.13-ASF-OPERA-RTC-native-raster-QA-1.0",
 "created_utc":datetime.now(timezone.utc).isoformat(),
 "provider":"Alaska Satellite Facility / NASA OPERA RTC-S1",
 "aoi_bbox_wgs84":AOI,"date_window_utc":{"start":START,"end":END},
 "scope":"remote GeoTIFF metadata, native-grid alignment and valid-pixel coverage only",
 "imagery_downloaded_as_full_files":False,"resampling":"NONE",
 "radiometric_calibration":"NOT_INDEPENDENTLY_VALIDATED",
 "absolute_geolocation":"NOT_VALIDATED",
 "gps_candidates_enabled":False,"leak_diagnosis_enabled":False,
 "burst_pairs":[],"decision":"NOT_STARTED"
}

def fetch_catalogue():
 params={"dataset":"OPERA-S1","processingLevel":"RTC","intersectsWith":WKT,
         "start":START,"end":END,"output":"json","maxResults":2000}
 r=session.get(API,params=params,timeout=120); r.raise_for_status()
 data=r.json()
 if isinstance(data,dict):
  rows=data.get("features")
  if rows is None: rows=data.get("results",data.get("data",[]))
 elif isinstance(data,list):
  rows=[]
  for batch in data: rows.extend(batch if isinstance(batch,list) else [batch])
 else: raise ValueError("Unexpected ASF catalogue response")
 if not isinstance(rows,list): raise ValueError("ASF result list missing")
 return rows

def props(row):
 return row.get("properties",row) if isinstance(row,dict) else {}

def compact(row):
 p=props(row); opera=p.get("opera",{})
 extras=opera.get("additionalUrls",[]) or []
 def get_asset(pol):
  suffix="_"+pol.upper()+".tif"
  return next((str(u) for u in extras if str(u).lower().endswith(suffix.lower())),None)
 start=p.get("startTime") or p.get("start_time") or p.get("acquisitionDate") or ""
 return {"name":p.get("fileName") or p.get("fileID") or p.get("name"),
  "start_time":start,"platform":p.get("platform") or p.get("missionName"),
  "direction":p.get("flightDirection") or p.get("flight_direction"),
  "relative_orbit":p.get("relativeOrbit") or p.get("relative_orbit"),
  "polarization":p.get("polarization"),"burst_id":opera.get("operaBurstID"),
  "vv_url":get_asset("vv"),"vh_url":get_asset("vh")}

def integer_grid_offset(ta,tb):
 m=(~ta)*tb
 if any(abs(x-y)>1e-7 for x,y in zip((m.a,m.b,m.d,m.e),(1,0,0,1))):
  return None, "pixel basis/resolution/orientation differs"
 if abs(m.c-round(m.c))>1e-6 or abs(m.f-round(m.f))>1e-6:
  return None, "fractional pixel-grid offset"
 return (int(round(m.c)),int(round(m.f))), None

def resolve_asset_url(url):
 if not url: raise ValueError("ASF catalogue item has no VV/VH GeoTIFF URL")
 token=os.environ.get("EARTHDATA_TOKEN","").strip()
 original_host=requests.utils.urlparse(url).netloc
 current=url
 # Follow redirects manually. Never forward the bearer token to another host.
 for _ in range(6):
  headers={"Range":"bytes=0-16383"}
  # ASF's datapool redirect can route through Earthdata Login (URS).
  # Requests correctly strips Authorization on cross-host redirects; re-send
  # the bearer token only to the original ASF host or NASA's trusted URS host.
  # Never forward Earthdata credentials to arbitrary CDN or third-party hosts.
  current_host=requests.utils.urlparse(current).netloc.lower()
  trusted_auth_hosts={original_host.lower(),"urs.earthdata.nasa.gov"}
  if token and current_host in trusted_auth_hosts:
   headers["Authorization"]="Bearer "+token
  response=session.get(current,headers=headers,stream=True,
                       allow_redirects=False,timeout=60)
  status=response.status_code
  if status in (301,302,303,307,308):
   location=response.headers.get("Location")
   response.close()
   if not location: raise RuntimeError("ASF redirect did not include a Location header")
   current=requests.compat.urljoin(current,location)
   continue
  content_type=response.headers.get("Content-Type","")
  final_host=requests.utils.urlparse(current).netloc
  content_range=response.headers.get("Content-Range")
  first=response.raw.read(16)
  tiff_magic=first[:4] in (bytes((73,73,42,0)),bytes((77,77,0,42)))
  response.close()
  if status not in (200,206) or not tiff_magic:
   raise RuntimeError("ASF asset HTTP probe failed: status={} content_type={} final_host={} content_range={} tiff_magic={} token_configured={}".format(
    status,content_type,final_host,content_range,tiff_magic,bool(token)))
  if token and final_host==original_host:
   raise RuntimeError("Bearer-authenticated endpoint responded without issuing a separate signed raster URL; GDAL reads withheld to avoid forwarding the token to redirected hosts")
  return current
 raise RuntimeError("Too many ASF asset redirects")

def inspect_asset(url):
 read_url=resolve_asset_url(url)
 # GDAL receives only a signed URL, never the Earthdata bearer token.
 with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                   GDAL_HTTP_MULTIRANGE="YES",GDAL_HTTP_MAX_RETRY="3",
                   GDAL_HTTP_RETRY_DELAY="1"):
  with rasterio.open(read_url) as ds:
   bounds=transform_bounds("EPSG:4326",ds.crs,*AOI,densify_pts=21)
   win=from_bounds(*bounds,transform=ds.transform)
   c0=max(0,math.floor(win.col_off)); r0=max(0,math.floor(win.row_off))
   c1=min(ds.width,math.ceil(win.col_off+win.width)); r1=min(ds.height,math.ceil(win.row_off+win.height))
   if c1<=c0 or r1<=r0: raise ValueError("AOI does not intersect raster")
   window=Window(c0,r0,c1-c0,r1-r0)
   arr=ds.read(1,window=window,masked=True)
   vals=np.asarray(arr.compressed(),dtype=np.float64)
   vals=vals[np.isfinite(vals)]
   if vals.size:
    stats={"valid_pixels":int(vals.size),"min":float(np.min(vals)),
      "p02":float(np.percentile(vals,2)),"median":float(np.median(vals)),
      "mean":float(np.mean(vals)),"p98":float(np.percentile(vals,98)),
      "max":float(np.max(vals))}
   else: stats={"valid_pixels":0}
   return {"crs":str(ds.crs),"width":ds.width,"height":ds.height,
    "transform":list(ds.transform)[:6],"bounds":[ds.bounds.left,ds.bounds.bottom,ds.bounds.right,ds.bounds.top],
    "resolution":list(ds.res),"dtype":ds.dtypes[0],"nodata":ds.nodata,
    "scales":list(ds.scales),"offsets":list(ds.offsets),
    "units":list(ds.units) if ds.units else None,
    "band_tags":ds.tags(1),"dataset_tags":ds.tags(),
    "aoi_window":[c0,r0,c1-c0,r1-r0],"aoi_valid_stats":stats,
    "data_access":"remote range/window read via signed URL; no full-file download"}

def main():
 rows=[compact(x) for x in fetch_catalogue()]
 report["catalogue_result_count"]=len(rows)
 for burst in BURSTS:
  group=[x for x in rows if x["burst_id"]==burst and x["platform"]=="Sentinel-1C"
         and x["direction"]=="DESCENDING" and str(x["relative_orbit"])=="37"]
  group.sort(key=lambda x:x["start_time"])
  if len(group)<2:
   report["burst_pairs"].append({"burst_id":burst,"status":"BLOCKED",
      "reason":"two matching acquisitions not found","catalogue_matches":len(group)})
   continue
  # Keep the two distinct requested dates; reject duplicate records on the same date.
  chosen={}
  for x in group: chosen.setdefault(str(x["start_time"])[:10],x)
  if "2026-11-11" not in chosen or "2026-11-23" not in chosen:
   report["burst_pairs"].append({"burst_id":burst,"status":"BLOCKED",
      "reason":"expected 2026-11-11 and 2026-11-23 acquisitions not both present"})
   continue
  a,b=chosen["2026-11-11"],chosen["2026-11-23"]
  pair={"burst_id":burst,"acquisitions":[{k:x.get(k) for k in ("name","start_time","platform","direction","relative_orbit","polarization")} for x in (a,b)],
        "polarizations":{},"status":"INCOMPLETE"}
  for pol in ("vv","vh"):
   try:
    ma=inspect_asset(a[pol+"_url"]); mb=inspect_asset(b[pol+"_url"])
    offset,err=integer_grid_offset(Affine(*ma["transform"]),Affine(*mb["transform"]))
    if ma["crs"]!=mb["crs"]: err="CRS differs"; offset=None
    if err:
     pair["polarizations"][pol]={"status":"GRID_MISMATCH_NO_PIXEL_COMPARISON","grid_error":err,
       "A":ma,"B":mb}
    else:
     # Compare only the overlapping native-grid windows; no interpolation/resampling.
     ta,tb=Affine(*ma["transform"]),Affine(*mb["transform"])
     dc,dr=offset
     aw=ma["aoi_window"]; bw=mb["aoi_window"]
     # AOI windows are in each raster's own coordinates. Native-grid offset must be
     # applied to map B's window into A's pixel coordinate system.
     ac0,ar0,acw,arh=aw; bc0,br0,bcw,brh=bw
     c0=max(ac0,bc0+dc); r0=max(ar0,br0+dr)
     c1=min(ac0+acw,bc0+dc+bcw); r1=min(ar0+arh,br0+dr+brh)
     pair["polarizations"][pol]={"status":"NATIVE_GRID_ALIGNMENT_METADATA_PASS",
       "B_origin_offset_in_A_pixels":[dc,dr],
       "common_native_window_pixels":[max(0,c1-c0),max(0,r1-r0)],
       "pixel_arithmetic_performed":False,"A":ma,"B":mb}
   except Exception as e:
    pair["polarizations"][pol]={"status":"BLOCKED","error_type":type(e).__name__,"error":str(e)[:1000]}
  statuses=[x.get("status") for x in pair["polarizations"].values()]
  pair["status"]="METADATA_AND_NATIVE_GRID_QA_COMPLETED_REVIEW_REQUIRED" if len(statuses)==2 and all(s=="NATIVE_GRID_ALIGNMENT_METADATA_PASS" for s in statuses) else "PARTIAL_OR_BLOCKED"
  report["burst_pairs"].append(pair)
 report["decision"]="OPERA_RTC_RASTER_METADATA_READ_REQUIRES_SCIENTIFIC_REVIEW"
 report["limitations"]=[
  "This is a product metadata and native-grid inspection, not independent calibration certification.",
  "No calibrated pixel differences or change detection were computed.",
  "Earthdata bearer credentials are sent only to the original ASF host and urs.earthdata.nasa.gov; they are never forwarded to arbitrary redirect hosts.",
  "Absolute geolocation and field accuracy are not established.",
  "The OPERA RTC product and its source Sentinel-1 acquisitions are not proof of a leak or buried asset.",
  "No GPS candidates or leak diagnosis were produced."
 ]
 return 0

if __name__=="__main__":
 code=2
 try: code=main()
 except Exception as e:
  report["decision"]="ASF_OPERA_RASTER_QA_FAILED"
  report["fatal_error"]={"type":type(e).__name__,"message":str(e)[:1500]}
 finally:
  report["generated_at_utc"]=datetime.now(timezone.utc).isoformat()
  OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
  print(json.dumps(report,indent=2,ensure_ascii=False))
 raise SystemExit(code)
