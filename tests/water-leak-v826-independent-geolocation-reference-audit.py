#!/usr/bin/env python3
"""V8.26 read-only audit of independent geolocation reference availability.

This workflow distinguishes image-to-image alignment, ancillary DEM/optical context,
and surveyed ground control. It does not treat DEM or optical imagery as geodetic
truth and does not create candidate coordinates.
"""
import hashlib, json
from datetime import datetime, timezone
from pathlib import Path
import requests

BASE="https://planetarycomputer.microsoft.com/api/stac/v1"
BBOX=[-4.10,5.37,-3.95,5.50]
OUT=Path("v826-independent-geolocation-reference-audit.json")
HEAD={"User-Agent":"ADI-Water-Leak-Finder-V8.26-reference-audit/1.0"}
TARGETS=[
 {"label":"A","date":"2026-11-11","prefix":"S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E"},
 {"label":"B","date":"2026-11-23","prefix":"S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A"}]
REFERENCE_COLLECTIONS=["cop-dem-glo-30","sentinel-2-l2a"]
DOCS={
 "JPL_OPERA_RTC_accuracy_and_static_layers":"https://www.jpl.nasa.gov/go/opera/products/rtc-product/",
 "ESA_Sentinel1_geocoding_guide":"https://sentinels.copernicus.eu/documents/247904/3976352/Guide-to-Sentinel-1-Geocoding.pdf",
 "Copernicus_Sentinel1_annual_performance_2024":"https://sentiwiki.copernicus.eu/__attachments/1681272/DI-MPC-APR-0715%20-%20Sentinel-1%20Annual%20Performance%20Report%202024%20-%202.1.pdf",
 "ASF_HyP3_RTC_product_guide":"https://hyp3-docs.asf.alaska.edu/guides/rtc_product_guide/"}

def stac_search(collection, dt=None):
 q={"collections":[collection],"bbox":BBOX,"limit":20}
 if dt: q["datetime"]=dt
 r=requests.post(BASE+"/search",json=q,headers=HEAD,timeout=(20,120))
 if r.status_code==404: return {"status":404,"features":[],"message":"Collection/search endpoint unavailable"}
 r.raise_for_status()
 return {"status":r.status_code,"features":r.json().get("features",[])}

def item_summary(item):
 p=item.get("properties") or {}
 assets=item.get("assets") or {}
 return {"id":item.get("id"),"collection":item.get("collection"),
  "datetime":p.get("datetime"),"platform":p.get("platform"),
  "instruments":p.get("instruments"),"epsg":p.get("proj:epsg"),
  "shape":p.get("proj:shape"),"transform":p.get("proj:transform"),
  "geometry_type":(item.get("geometry") or {}).get("type"),
  "assets":{k:{"roles":v.get("roles"),"type":v.get("type"),
    "title":v.get("title"),"description":v.get("description"),
    "proj:epsg":v.get("proj:epsg"),"proj:shape":v.get("proj:shape"),
    "proj:transform":v.get("proj:transform"),"href_present":bool(v.get("href"))}
    for k,v in assets.items()}}

def main():
 report={"version":"V8.26","generated_at_utc":datetime.now(timezone.utc).isoformat(),
  "mode":"READ_ONLY_REFERENCE_DISCOVERY","pilot_aoi_bbox_epsg4326":BBOX,
  "documentation":DOCS,"sentinel1_targets":{},"independent_reference_search":{},
  "ground_control_inventory":{"user_supplied_survey_points_available":False,
   "surveyed_corner_reflectors_in_pilot_aoi_confirmed":False,
   "independent_gnss_control_points_available":False,
   "control_point_source_or_accuracy_certificate":None},
  "safety_invariants":{"source_rasters_modified":False,"resampling":False,
   "reprojection":False,"gps_candidates_created":False,"leak_diagnosis":False,
   "main_branch_modified":False,"adi_commerce_modified":False,"production_deployment":False}}
 try:
  for t in TARGETS:
   result=stac_search("sentinel-1-rtc",t["date"]+"T00:00:00Z/"+t["date"]+"T23:59:59Z")
   hits=[x for x in result["features"] if (x.get("id") or "").startswith(t["prefix"])]
   if len(hits)!=1: raise RuntimeError(f"Target {t['label']} scene expected once, found {len(hits)}")
   report["sentinel1_targets"][t["label"]]=item_summary(hits[0])
  for collection in REFERENCE_COLLECTIONS:
   try:
    result=stac_search(collection)
    features=result["features"]
    report["independent_reference_search"][collection]={
     "http_status":result["status"],"items_found":len(features),
     "sample_items":[item_summary(x) for x in features[:5]],
     "interpretation":"Ancillary geospatial context only; not surveyed ground control and not proof of absolute geolocation accuracy."}
   except Exception as e:
    report["independent_reference_search"][collection]={"error":type(e).__name__+": "+str(e)[:1000],"items_found":0}
  report["assessment"]={
   "both_sentinel1_target_scenes_retrieved":len(report["sentinel1_targets"])==2,
   "secondary_dem_or_optical_context_discovered":any(v.get("items_found",0)>0 for v in report["independent_reference_search"].values()),
   "independent_surveyed_control_in_pilot_aoi_verified":False,
   "absolute_geolocation_accuracy_calculated":False,
   "relative_geolocation_accuracy_revalidated":False,
   "reason_no_accuracy_claim":"No traceable, surveyed ground-control points or calibrated corner-reflector coordinates for this pilot AOI were supplied or verified by this audit.",
   "reference_layer_caveat":"Copernicus DEM and Sentinel-2 are ancillary reference layers; they are not automatically independent geodetic ground truth. Image matching against them cannot establish absolute accuracy without independently surveyed controls and quantified uncertainties.",
   "decision":"REFERENCE_CATALOG_DISCOVERY_COMPLETED_GROUND_CONTROL_REQUIRED"}
  raw=json.dumps(report,sort_keys=True,ensure_ascii=False,default=str).encode()
  report["report_sha256_before_hash_field"]=hashlib.sha256(raw).hexdigest()
  OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False,default=str),encoding="utf-8")
  print(json.dumps({"decision":report["assessment"]["decision"],
   "sentinel1_targets":{k:v["id"] for k,v in report["sentinel1_targets"].items()},
   "reference_collections":{k:{"items_found":v.get("items_found"),"error":v.get("error")} for k,v in report["independent_reference_search"].items()},
   "ground_control_inventory":report["ground_control_inventory"],"assessment":report["assessment"],
   "sha256":report["report_sha256_before_hash_field"]},indent=2,ensure_ascii=False))
  return 0
 except Exception as e:
  report["error"]=type(e).__name__+": "+str(e)[:1500]
  report["assessment"]={"decision":"REFERENCE_AUDIT_INCOMPLETE_REVIEW_REQUIRED","absolute_geolocation_accuracy_calculated":False}
  OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
  print(json.dumps({"error":report["error"],"decision":report["assessment"]["decision"]},indent=2))
  return 2

if __name__=="__main__": raise SystemExit(main())
