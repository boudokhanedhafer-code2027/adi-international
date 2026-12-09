#!/usr/bin/env python3
"""V8.38 discover real public STAC acquisitions intersecting the Abobo pilot AOI.

This stage inventories real scenes and asset metadata. It does not claim anomalies
or manufacture coordinates. V8.39 will only process scenes with verified assets.
"""
import json, sys
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

STAC="https://planetarycomputer.microsoft.com/api/stac/v1/search"
# Pilot reference area from project configuration; bbox is an AOI, not a leak point.
BBOX=[-4.035,5.400,-4.005,5.432]
START="2026-09-01T00:00:00Z"
END="2026-12-10T00:00:00Z"
COLLECTIONS=["sentinel-1-rtc","sentinel-2-l2a","landsat-c2-l2"]

def search(collection):
    payload={"collections":[collection],"bbox":BBOX,"datetime":f"{START}/{END}","limit":100}
    req=Request(STAC,data=json.dumps(payload).encode(),headers={"Content-Type":"application/json","Accept":"application/geo+json","User-Agent":"ADI-Water-Leak-Finder-V8.38"})
    try:
        with urlopen(req,timeout=90) as response:
            body=json.loads(response.read().decode())
        items=[]
        for item in body.get("features",[]):
            props=item.get("properties",{})
            assets={}
            for key,val in item.get("assets",{}).items():
                assets[key]={"type":val.get("type"),"roles":val.get("roles"),"title":val.get("title"),"href_present":bool(val.get("href"))}
            items.append({
                "id":item.get("id"),"collection":item.get("collection",collection),
                "datetime":props.get("datetime") or props.get("start_datetime"),
                "platform":props.get("platform"),"instruments":props.get("instruments"),
                "constellation":props.get("constellation"),"orbit_state":props.get("sat:orbit_state"),
                "relative_orbit":props.get("sat:relative_orbit"),
                "epsg":props.get("proj:epsg"),"proj_shape":props.get("proj:shape"),
                "proj_transform":props.get("proj:transform"),
                "bbox":item.get("bbox"),"geometry":item.get("geometry"),
                "asset_keys":sorted(assets),"assets":assets
            })
        return {"collection":collection,"http_ok":True,"returned":len(items),"items":items,
                "next_link_present":any(x.get("rel")=="next" for x in body.get("links",[]))}
    except Exception as exc:
        return {"collection":collection,"http_ok":False,"returned":0,"items":[],
                "error":f"{type(exc).__name__}: {exc}"}

def main():
    results=[search(c) for c in COLLECTIONS]
    all_items=[i for r in results for i in r["items"]]
    all_items.sort(key=lambda x:(x.get("datetime") or ""),reverse=True)
    report={
      "version":"V8.38","generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "source":"Microsoft Planetary Computer STAC API",
      "pilot":{"name":"Abobo pilot area","reference_center":[-4.020,5.416],"aoi_bbox_wgs84":BBOX},
      "search_window":{"start":START,"end_exclusive":END},
      "collections":results,"total_real_stac_items_returned":len(all_items),
      "scene_inventory":all_items,
      "decision":{
        "real_acquisitions_found":len(all_items)>0,
        "anomaly_analysis_performed":False,
        "gps_candidates_created":False,
        "reason":"This is acquisition discovery only. Raster assets must next be downloaded/read and validated for CRS, grid alignment, masks, radiometry and provenance before anomaly scoring."
      },
      "safety":{
        "synthetic_data_used":False,"coordinates_fabricated":False,
        "leak_confirmed":False,"main_modified":False,"adi_commerce_modified":False,
        "production_deployment":False
      }
    }
    with open("v838-abobo-stac-inventory.json","w",encoding="utf-8") as f: json.dump(report,f,indent=2,ensure_ascii=False)
    print(json.dumps({"version":"V8.38","collection_summary":[{"collection":r["collection"],"http_ok":r["http_ok"],"returned":r["returned"],"error":r.get("error")} for r in results],"total_real_stac_items_returned":len(all_items),"anomaly_analysis_performed":False,"gps_candidates_created":False},indent=2))
    if not any(r["http_ok"] for r in results):
        raise SystemExit("All STAC collection requests failed; no real acquisition inventory could be established.")

if __name__=="__main__":
    main()
