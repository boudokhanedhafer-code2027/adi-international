#!/usr/bin/env python3
"""V8.25 read-only calibration provenance and geolocation metadata discovery."""
import hashlib, json
from datetime import datetime, timezone
from pathlib import Path
import planetary_computer, rasterio, requests

STAC="https://planetarycomputer.microsoft.com/api/stac/v1"
BBOX=[-4.10,5.37,-3.95,5.50]
TARGETS=[
 {"label":"A","date":"2026-11-11","identity":"S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E"},
 {"label":"B","date":"2026-11-23","identity":"S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A"}]
OUT=Path("v825-calibration-provenance-geolocation-audit.json")
H={"User-Agent":"ADI-Water-Leak-Finder-V8.25-read-only-audit/1.0"}
CAL=("calibration","radiometric","normalization","backscatter","gamma","sigma","beta","processing","algorithm","dem","orbit","baseline","noise")
GEO=("geocod","geolocation","projection","proj:","epsg","transform","geometry","incidence","layover","shadow","mask","gcp","control","accuracy","uncertainty")
AUX=("incidence","mask","layover","shadow","dem","anf","number_of_looks","metadata","xml","hdf5")
DOCS={
 "OPERA_RTC_spec":"https://asf.alaska.edu/wp-content/uploads/2023/11/OPERA-RTC-S1-STATIC-ProductSpec-v1.0.2-D-108764-Initial-2023-11-06-URS321268.pdf",
 "ASF_HyP3_RTC_guide":"https://hyp3-docs.asf.alaska.edu/guides/rtc_product_guide/",
 "Microsoft_STAC_overview":"https://learn.microsoft.com/en-us/azure/planetary-computer/stac-overview"}

def matching(obj, terms):
 out=[]
 if isinstance(obj,dict):
  for k,v in obj.items():
   if any(t in str(k).lower() for t in terms): out.append({"key":str(k),"value":v})
   if isinstance(v,(dict,list)): out.extend(matching(v,terms))
 elif isinstance(obj,list):
  for v in obj:
   if isinstance(v,(dict,list)): out.extend(matching(v,terms))
 return out

def main():
 report={"version":"V8.25","generated_at_utc":datetime.now(timezone.utc).isoformat(),
 "mode":"READ_ONLY_STAC_AND_COG_METADATA_DISCOVERY","provider":"Microsoft Planetary Computer",
 "collection":"sentinel-1-rtc","reference_docs":DOCS,"targets":{},
 "source_rasters_modified":False,"pixels_modified":False,"resampling":False,
 "reprojection":False,"gps_candidates_created":False,"leak_diagnosis":False,
 "main_branch_modified":False,"adi_commerce_modified":False,"production_deployment":False}
 try:
  cr=requests.get(STAC+"/collections/sentinel-1-rtc",headers=H,timeout=(20,60)); cr.raise_for_status()
  c=cr.json()
  report["collection_metadata"]={k:c.get(k) for k in ("id","title","description","license","providers","summaries")}
  for t in TARGETS:
   q={"collections":["sentinel-1-rtc"],"bbox":BBOX,"datetime":t["date"]+"T00:00:00Z/"+t["date"]+"T23:59:59Z","limit":100}
   r=requests.post(STAC+"/search",json=q,headers=H,timeout=(20,120)); r.raise_for_status()
   hits=[x for x in r.json().get("features",[]) if (x.get("id") or "").startswith(t["identity"])]
   if len(hits)!=1: raise RuntimeError(t["label"]+" expected one scene, found "+str(len(hits)))
   item=hits[0]; props=item.get("properties") or {}; assets=item.get("assets") or {}
   rec={"item_id":item.get("id"),"datetime":props.get("datetime"),"platform":props.get("platform"),
    "orbit_state":props.get("sat:orbit_state"),"relative_orbit":props.get("sat:relative_orbit"),
    "product_type":props.get("sar:product_type"),"polarizations":props.get("sar:polarizations"),
    "stac_extensions":item.get("stac_extensions"),
    "calibration_processing_property_hits":matching(props,CAL),
    "geolocation_property_hits":matching(props,GEO),
    "assets":{},"auxiliary_asset_candidates":[],"vv_vh_cog_metadata":{}}
   for name,a in assets.items():
    rec["assets"][name]={k:a.get(k) for k in ("type","roles","title","description","file:size","raster:bands","proj:shape","proj:transform","proj:epsg")}
    if any(term in (name+" "+str(a.get("title",""))).lower() for term in AUX): rec["auxiliary_asset_candidates"].append(name)
   for pol in ("vv","vh"):
    if pol in assets and assets[pol].get("href"):
     with rasterio.open(planetary_computer.sign_url(assets[pol]["href"])) as ds:
      rec["vv_vh_cog_metadata"][pol.upper()]={"crs":str(ds.crs),"shape":[ds.height,ds.width],
       "transform":list(ds.transform)[:6],"bounds":list(ds.bounds),"resolution":list(ds.res),
       "scales":list(ds.scales),"offsets":list(ds.offsets),"units":list(ds.units),
       "tags":{k:v for k,v in ds.tags().items() if not any(x in k.lower() for x in ("url","href","sig","token"))}}
   report["targets"][t["label"]]=rec
  all_assets=set()
  for rec in report["targets"].values(): all_assets.update(x.lower() for x in rec["assets"])
  required=("incidence","local_incidence","mask","dem","anf","number_of_looks")
  report["assessment"]={
   "both_target_scenes_retrieved":len(report["targets"])==2,
   "asset_names_found":sorted(all_assets),
   "auxiliary_asset_name_presence":{term:any(term in a for a in all_assets) for term in required},
   "full_radiometric_calibration_provenance_certified":False,
   "independent_ground_control_points_found":False,
   "independent_geolocation_validation_performed":False,
   "native_grid_metadata_is_not_independent_geolocation":True,
   "opera_docs_are_reference_only_not_proof_these_scenes_are_opera":True,
   "decision":"PROVENANCE_DISCOVERY_COMPLETED_INDEPENDENT_CALIBRATION_AND_GEOLOCATION_EVIDENCE_REQUIRED",
   "limitations":[
    "STAC properties and COG tags are not a complete processing log.",
    "OPERA RTC documentation is a reference checklist only; these items belong to the Microsoft Planetary Computer sentinel-1-rtc collection.",
    "Independent geolocation validation requires traceable ground control or a separately validated reference with quantified uncertainty.",
    "Missing auxiliary asset names do not prove upstream processing was omitted.",
    "No pixel comparison, calibration conversion, resampling, reprojection, candidate generation, or leak classification was performed."]}
  canonical=json.dumps(report,sort_keys=True,ensure_ascii=False,default=str).encode()
  report["report_sha256_before_hash_field"]=hashlib.sha256(canonical).hexdigest()
  OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False,default=str),encoding="utf-8")
  print(json.dumps({"decision":report["assessment"]["decision"],"targets":{k:{"id":v["item_id"],"assets":sorted(v["assets"]),"auxiliary":v["auxiliary_asset_candidates"],"cog_metadata":sorted(v["vv_vh_cog_metadata"])} for k,v in report["targets"].items()},"assessment":report["assessment"],"sha256":report["report_sha256_before_hash_field"]},indent=2,ensure_ascii=False,default=str))
  return 0
 except Exception as e:
  report["error"]=type(e).__name__+": "+str(e)[:1500]
  report["assessment"]={"decision":"PROVENANCE_DISCOVERY_INCOMPLETE_REVIEW_REQUIRED","full_radiometric_calibration_provenance_certified":False,"independent_geolocation_validation_performed":False}
  OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
  print(json.dumps({"error":report["error"],"decision":report["assessment"]["decision"]},indent=2))
  return 2
if __name__=="__main__": raise SystemExit(main())
