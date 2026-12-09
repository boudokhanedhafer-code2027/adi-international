#!/usr/bin/env python3
"""V8.55: inspect upstream Sentinel-1 GRD SAFE, calibration and noise metadata."""
import json,re,hashlib
from datetime import datetime,timezone
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.parse import urlsplit,urlunsplit,parse_qsl,urlencode
from xml.etree import ElementTree as ET

SOURCE=Path("v852-grd-source-provenance-audit.json")
OUT=Path("v855-direct-signed-metadata-fetch.json")
MAX_BYTES=25*1024*1024
PAT=re.compile(r"(manifest|calibration|noise|product|annotation|orbit|processing|schema)",re.I)
TAG_PAT=re.compile(r"(processing|software|facility|calibration|noise|orbit|dem|terrain|range|azimuth|radiometric|thermal|border|version|start|stop|mission|product|instrument|polarisation|polarization|absolute|relative)",re.I)

def signed_asset_url(url,collection):
    # Use the documented direct-sign endpoint; it returns a complete signed HREF.
    from urllib.parse import urlencode
    sign_url="https://planetarycomputer.microsoft.com/api/sas/v1/sign?"+urlencode({"href":url})
    req=Request(sign_url,headers={"User-Agent":"ADI-WLF-V8.55","Accept":"application/json"})
    with urlopen(req,timeout=45) as r:
        payload=json.loads(r.read().decode("utf-8"))
    signed=payload.get("href")
    if not signed: raise RuntimeError("SAS sign endpoint returned no signed href")
    return signed

def fetch(url,collection):
    signed=signed_asset_url(url,collection)
    last_error=None
    for attempt in range(3):
        try:
            req=Request(signed,headers={"User-Agent":"ADI-WLF-V8.55","Accept":"application/xml, text/xml, application/json, */*"})
            with urlopen(req,timeout=90) as r:
                data=r.read(MAX_BYTES+1)
                if len(data)>MAX_BYTES: raise ValueError("metadata file exceeds 25 MiB safety limit")
                return data,r.headers.get("Content-Type","")
        except Exception as e:
            last_error=e
            if attempt<2:
                import time
                time.sleep(2*(attempt+1))
    if hasattr(last_error,"read"):
        try: detail=last_error.read(600).decode("utf-8","replace")
        except Exception: detail=""
    else: detail=""
    raise RuntimeError(f"metadata download failed after retries: {type(last_error).__name__}: {last_error}; {detail[:400]}")

def xml_facts(data):
    root=ET.fromstring(data)
    facts=[]
    for el in root.iter():
        if not isinstance(el.tag,str): continue
        tag=el.tag.split("}")[-1]
        val=(el.text or "").strip()
        if val and TAG_PAT.search(tag):
            facts.append({"tag":tag,"value":val[:500]})
    return facts[:250]

def main():
    if not SOURCE.exists(): raise RuntimeError("V8.52 upstream trace report missing")
    src=json.loads(SOURCE.read_text())
    results=[]
    for scene in src.get("source_rtc_scenes",[]):
        upstream=scene.get("resolved_upstream_items",[])
        valid=[x for x in upstream if x.get("id") and x.get("assets")]
        if not valid:
            results.append({"rtc_scene_id":scene.get("rtc_scene_id"),"status":"UPSTREAM_GRD_ITEM_UNAVAILABLE"})
            continue
        for item in valid:
            # Resolve the exact upstream GRD item again to obtain live asset URLs.
            item_url="https://planetarycomputer.microsoft.com/api/stac/v1/collections/"+item["collection"]+"/items/"+item["id"]
            req=Request(item_url,headers={"User-Agent":"ADI-WLF-V8.55","Accept":"application/geo+json"})
            with urlopen(req,timeout=90) as response:
                live_item=json.loads(response.read().decode("utf-8"))
            live_assets=live_item.get("assets",{})
            files=[]
            for key,asset in live_assets.items():
                href=asset.get("href")
                if not href or not PAT.search(key+" "+str(asset.get("title",""))+" "+str(asset.get("type",""))):
                    continue
                # Only fetch metadata-like assets, never raster/backscatter imagery.
                if not (re.search(r"xml|json|text",str(asset.get("type","")),re.I)
                        or re.search(r"\\.(xml|json)(\\?|$)",href,re.I)
                        or re.search(r"(manifest|calibration|noise|product|annotation|schema)",key,re.I)):
                    continue
                record={"asset_key":key,"title":asset.get("title"),"media_type":asset.get("type"),
                        "download_attempted":True}
                try:
                    data,ctype=fetch(href,item["collection"])
                    record.update({"download_ok":True,"content_type":ctype,"bytes":len(data),
                        "sha256":hashlib.sha256(data).hexdigest()})
                    try:
                        facts=xml_facts(data)
                        record.update({"format":"xml","selected_metadata_facts":facts,
                            "parsed_xml":True,"relevant_fact_count":len(facts)})
                    except ET.ParseError:
                        try:
                            obj=json.loads(data.decode("utf-8"))
                            record.update({"format":"json","parsed_json":True,
                                "selected_metadata_facts":obj if isinstance(obj,(dict,list)) else str(obj)[:1000]})
                        except Exception:
                            record.update({"format":"non_xml_or_json","parsed_xml":False,
                                "text_preview":data[:500].decode("utf-8","replace")})
                except Exception as e:
                    record.update({"download_ok":False,"error":type(e).__name__+": "+str(e)[:300]})
                files.append(record)
            results.append({"rtc_scene_id":scene.get("rtc_scene_id"),
                "grd_item_id":item.get("id"),"grd_collection":item.get("collection"),
                "grd_datetime":item.get("datetime"),"grd_properties":item.get("properties",{}),
                "metadata_assets_examined":files,
                "metadata_asset_count":len(files),
                "metadata_downloads_succeeded":sum(bool(x.get("download_ok")) for x in files)})
    # Evidence classes are deliberately independent; generic tags never certify applied RTC steps.
    allfacts=[f for scene in results for asset in scene.get("metadata_assets_examined",[])
              for f in asset.get("selected_metadata_facts",[]) if isinstance(f,dict)]
    categories={
      "processing_software_version":any(re.search(r"software|processor|processingFacility",x["tag"],re.I) for x in allfacts),
      "radiometric_calibration_parameters":any(re.search(r"calibration",x["tag"],re.I) for x in allfacts),
      "noise_parameters":any(re.search(r"noise",x["tag"],re.I) for x in allfacts),
      "orbit_metadata":any(re.search(r"orbit",x["tag"],re.I) for x in allfacts),
      "dem_or_terrain_correction_metadata":any(re.search(r"dem|terrain",x["tag"],re.I) for x in allfacts),
      "thermal_or_border_noise_handling":any(re.search(r"thermal|border",x["tag"],re.I) for x in allfacts)
    }
    report={"version":"V8.55","generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "status":"V855_DIRECT_SIGNED_METADATA_FETCH_COMPLETE","scene_metadata_results":results,
      "summary":{"rtc_scenes_traced":len(src.get("source_rtc_scenes",[])),
        "grd_scene_records_examined":len(results),
        "metadata_files_attempted":sum(x.get("metadata_asset_count",0) for x in results),
        "metadata_files_downloaded":sum(x.get("metadata_downloads_succeeded",0) for x in results),
        "source_metadata_categories_found":categories,
        "source_grd_metadata_is_not_rtc_processing_proof":True,
        "scene_specific_rtc_calibration_certified":False},
      "decision":{"rtc_provenance_promoted":False,"candidate_re_ranking_performed":False,
        "candidate_coordinates_modified":False,"leaks_confirmed":0,
        "next_gate":"Compare GRD source metadata with exact RTC processing manifest/logs. A source GRD calibration/noise annotation documents the input product, not which RTC calibration, noise removal, DEM and terrain-correction steps were applied to the derived RTC scene."},
      "integrity":{"only_metadata_assets_downloaded":True,"synthetic_data_used":False,
        "coordinates_fabricated":False,"main_modified":False,"commerce_modified":False,"production_deployed":False}}
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps({"status":report["status"],**report["summary"],
      "rtc_calibration_certified":False,"leaks_confirmed":0},indent=2,ensure_ascii=False))

if __name__=="__main__": main()

# Trigger V8.55 after workflow registration.

# Trigger V8.55 after workflow registration.

# Trigger V8.55 after workflow registration.
