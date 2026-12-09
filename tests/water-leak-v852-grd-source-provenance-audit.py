#!/usr/bin/env python3
"""V8.52: trace exact Sentinel-1 RTC items to their upstream GRD products."""
import json,re
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request,urlopen

STAC="https://planetarycomputer.microsoft.com/api/stac/v1"
SOURCE=Path("v843-abobo-circular-radiometry-report.json")
CANDIDATES=Path("v845-abobo-exploratory-change-report.json")
OUT=Path("v852-grd-source-provenance-audit.json")

def get_json(url,body=None):
    data=None if body is None else json.dumps(body).encode()
    headers={"Accept":"application/geo+json, application/json","User-Agent":"ADI-WLF-V8.52"}
    if data is not None: headers["Content-Type"]="application/json"
    with urlopen(Request(url,data=data,headers=headers),timeout=90) as r:
        return json.loads(r.read().decode("utf-8"))

def flatten(x,p=""):
    out={}
    if isinstance(x,dict):
        for k,v in x.items():
            q=f"{p}.{k}" if p else str(k)
            if isinstance(v,(dict,list)):out.update(flatten(v,q))
            elif v is not None:out[q]=v
    elif isinstance(x,list):
        for i,v in enumerate(x):out.update(flatten(v,f"{p}[{i}]"))
    return out

def host(u):
    try:return urlparse(u).netloc
    except Exception:return None

def main():
    if not SOURCE.exists() or not CANDIDATES.exists():
        raise RuntimeError("V8.43 source and V8.45 candidate reports are required")
    source=json.loads(SOURCE.read_text())
    cand=json.loads(CANDIDATES.read_text())
    scenes=[source["pair"]["scene_a"],source["pair"]["scene_b"]]
    ids=[x["id"] for x in scenes]
    found=get_json(STAC+"/search",{"collections":["sentinel-1-rtc"],"ids":ids,"limit":10})
    rtc={x.get("id"):x for x in found.get("features",[])}
    if set(rtc)!=set(ids):raise RuntimeError("Could not resolve both exact RTC scene IDs")
    collections=get_json(STAC+"/collections").get("collections",[])
    grd_collections=[x.get("id") for x in collections if re.search(r"sentinel.?1.*grd|grd.*sentinel.?1",x.get("id","")+" "+x.get("title",""),re.I)]
    results=[]
    for scene in scenes:
        item=rtc[scene["id"]]
        props=item.get("properties",{})
        links=item.get("links",[])
        assets=item.get("assets",{})
        flat=flatten({"properties":props,"assets":{k:{z:v for z,v in a.items() if z!="href"} for k,a in assets.items()}})
        source_refs=[]
        for k,v in flat.items():
            if re.search(r"derived|source|parent|product_identifier|granule|product_uri",k,re.I):
                source_refs.append({"field":k,"value":v})
        relevant_links=[]
        for l in links:
            rel=l.get("rel","")
            if re.search(r"derived|source|parent|via|related|item",rel,re.I):
                relevant_links.append({"rel":rel,"title":l.get("title"),"type":l.get("type"),
                    "href":l.get("href"),"href_host":host(l.get("href",""))})
        source_asset_inventory=[{"key":k,"title":v.get("title"),"type":v.get("type"),
            "roles":v.get("roles"),"description":v.get("description"),"href_host":host(v.get("href",""))}
            for k,v in assets.items()]
        upstream_items=[]
        for l in relevant_links:
            href=l.get("href","")
            if l.get("rel") in ("derived_from","source","parent") and href.startswith("https://"):
                try:
                    obj=get_json(href)
                    if obj.get("type")=="Feature" and obj.get("id"):
                        upstream_items.append({"id":obj.get("id"),"collection":obj.get("collection"),
                            "datetime":obj.get("properties",{}).get("datetime"),
                            "properties":obj.get("properties",{}),
                            "assets": [{"key":k,"title":v.get("title"),"type":v.get("type"),
                                "roles":v.get("roles"),"href_host":host(v.get("href",""))}
                                for k,v in obj.get("assets",{}).items()]})
                except Exception as e:
                    upstream_items.append({"href":href,"resolution_error":type(e).__name__+": "+str(e)[:240]})
        searched=[]
        for collection in grd_collections:
            for ref in source_refs:
                val=str(ref["value"])
                match=re.search(r"(S1[A-Z]_IW_GRDH_[A-Z0-9_]+)",val)
                if not match: continue
                sid=match.group(1)
                try:
                    q=get_json(STAC+"/search",{"collections":[collection],"ids":[sid],"limit":5})
                    for f in q.get("features",[]):
                        searched.append({"collection":collection,"id":f.get("id"),
                            "datetime":f.get("properties",{}).get("datetime"),
                            "properties":f.get("properties",{}),
                            "assets":[{"key":k,"title":v.get("title"),"type":v.get("type"),
                                "roles":v.get("roles"),"href_host":host(v.get("href",""))}
                                for k,v in f.get("assets",{}).items()]})
                except Exception as e:
                    searched.append({"collection":collection,"searched_id":sid,"error":type(e).__name__+": "+str(e)[:200]})
        results.append({"rtc_scene_id":scene["id"],"rtc_datetime":props.get("datetime"),
            "rtc_collection":item.get("collection"),"rtc_properties":props,
            "rtc_source_or_parent_fields":source_refs,"rtc_related_links":relevant_links,
            "rtc_asset_inventory":source_asset_inventory,"resolved_upstream_items":upstream_items,
            "grd_collections_discovered":grd_collections,"grd_id_search_results":searched,
            "upstream_source_identified":bool(upstream_items or searched)})
    identified=sum(x["upstream_source_identified"] for x in results)
    count=cand.get("candidate_count",len(cand.get("candidates",[])))
    report={"version":"V8.52","generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "status":"V852_UPSTREAM_GRD_TRACE_COMPLETE",
      "source_rtc_scenes":results,
      "summary":{"rtc_scenes_examined":len(results),"scenes_with_upstream_grd_reference":identified,
        "grd_collections_discovered":grd_collections,"exploratory_candidate_count":count,
        "scene_specific_rtc_calibration_certified":False},
      "decision":{"upstream_trace_only":True,"calibration_provenance_promoted":False,
        "candidate_re_ranking_performed":False,"candidate_coordinates_modified":False,
        "leaks_confirmed":0,
        "next_gate":"If GRD products resolve, audit their original SAFE/product metadata and correlate exact source product identifiers with RTC processing manifests. GRD source metadata alone does not certify RTC calibration."},
      "integrity":{"synthetic_data_used":False,"coordinates_fabricated":False,
        "main_modified":False,"commerce_modified":False,"production_deployed":False}}
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps({"status":report["status"],"rtc_scenes_examined":len(results),
      "scenes_with_upstream_grd_reference":identified,"grd_collections_discovered":grd_collections,
      "candidate_count":count,"calibration_certified":False,"leaks_confirmed":0},indent=2))

if __name__=="__main__":main()

# Trigger V8.52 after workflow registration.
