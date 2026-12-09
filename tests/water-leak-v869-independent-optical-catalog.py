#!/usr/bin/env python3
"""V8.69: real STAC catalogue discovery for independent optical scene metadata.
Catalogue matches are not pixel measurements and cannot confirm a leak.
"""
import csv, json, time
from datetime import datetime, timezone
from pathlib import Path
import requests
from shapely.geometry import shape, Point

INPUT = Path("v868-sentinel1-radar-anomalies-map.geojson")
OUT_JSON = Path("v869-optical-catalog-evidence.json")
OUT_CSV = Path("v869-optical-catalog-evidence.csv")
OUT_GEO = Path("v869-candidate-optical-catalog.geojson")
QA = Path("v869-optical-catalog-qa.json")
API = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
COLLECTIONS = ["sentinel-2-l2a", "landsat-c2-l2"]
START, END = "2025-01-01T00:00:00Z", "2026-12-10T00:00:00Z"
HEADERS = {"User-Agent":"ADI-Water-Leak-Finder-V8.69/1.0","Content-Type":"application/json"}

def fetch_catalog(bbox, collection):
    payload={"collections":[collection],"bbox":bbox,"datetime":f"{START}/{END}","limit":100}
    items=[]; pages=0
    while True:
        r=requests.post(API,json=payload,headers=HEADERS,timeout=90)
        r.raise_for_status()
        doc=r.json(); pages+=1
        items.extend(doc.get("features",[]))
        nxt=next((x for x in doc.get("links",[]) if x.get("rel")=="next"),None)
        if not nxt: break
        href=nxt.get("href")
        if not href: break
        if nxt.get("method","GET").upper()=="POST":
            r=requests.post(href,json=nxt.get("body",{}),headers=HEADERS,timeout=90)
        else:
            r=requests.get(href,headers=HEADERS,timeout=90)
        r.raise_for_status()
        doc=r.json()
        while True:
            items.extend(doc.get("features",[]))
            nxt=next((x for x in doc.get("links",[]) if x.get("rel")=="next"),None)
            if not nxt: break
            if nxt.get("method","GET").upper()=="POST":
                r=requests.post(nxt["href"],json=nxt.get("body",{}),headers=HEADERS,timeout=90)
            else: r=requests.get(nxt["href"],headers=HEADERS,timeout=90)
            r.raise_for_status(); doc=r.json(); pages+=1
        break
    return items,pages

def main():
    if not INPUT.exists(): raise RuntimeError("V8.68 candidate map missing")
    fc=json.loads(INPUT.read_text(encoding="utf-8"))
    feats=fc.get("features",[])
    if not feats: raise RuntimeError("No V8.68 candidates")
    pts=[]
    for f in feats:
        p=f.get("properties",{}); xy=f.get("geometry",{}).get("coordinates",[])
        if len(xy)<2 or not p.get("id"): raise RuntimeError("Candidate geometry or ID missing")
        pts.append((p["id"],float(xy[0]),float(xy[1]),p))
    # Small discovery envelope around the actual candidate set; not a leak buffer.
    pad=0.002
    bbox=[min(x[1] for x in pts)-pad,min(x[2] for x in pts)-pad,
          max(x[1] for x in pts)+pad,max(x[2] for x in pts)+pad]
    all_items={}; pages_by_collection={}
    errors=[]
    for col in COLLECTIONS:
        try:
            items,pages=fetch_catalog(bbox,col)
            pages_by_collection[col]=pages
            for item in items: all_items[(col,item.get("id"))]=item
        except Exception as e:
            errors.append({"collection":col,"error":str(e)})
            pages_by_collection[col]=0
    records=[]; candidate_summary={cid:[] for cid,_,_,_ in pts}
    for (col,_),item in all_items.items():
        geom=item.get("geometry")
        if not geom: continue
        try: footprint=shape(geom)
        except Exception: continue
        prop=item.get("properties",{})
        assets=item.get("assets",{})
        record={
          "collection":col,"item_id":item.get("id"),
          "datetime":prop.get("datetime") or prop.get("start_datetime"),
          "platform":prop.get("platform"),"instruments":prop.get("instruments"),
          "gsd_m":prop.get("gsd"),"proj_epsg":prop.get("proj:epsg"),
          "eo_cloud_cover_percent":prop.get("eo:cloud_cover"),
          "processing_level":prop.get("processing:level") or prop.get("landsat:collection_category"),
          "asset_keys":sorted(assets.keys()),
          "catalog_item_url":item.get("links",[{}])[0].get("href"),
          "evidence_status":"CATALOG_ITEM_MATCHED_NOT_PIXEL_EXTRACTED"
        }
        records.append(record)
        for cid,lon,lat,_ in pts:
            if footprint.covers(Point(lon,lat)):
                candidate_summary[cid].append(record)
    features=[]
    rows=[]
    for cid,lon,lat,props in pts:
        matches=candidate_summary[cid]
        s2=[r for r in matches if r["collection"]=="sentinel-2-l2a"]
        ls=[r for r in matches if r["collection"]=="landsat-c2-l2"]
        newp=dict(props)
        newp.update({
          "v869_sentinel2_catalog_items_covering_point":len(s2),
          "v869_landsat_catalog_items_covering_point":len(ls),
          "v869_optical_pixel_observations_extracted":0,
          "v869_optical_evidence_status":"CATALOG_METADATA_ONLY" if matches else "NO_CATALOG_MATCH_FOUND",
          "leak_confirmed":False,"field_verification_required":True
        })
        features.append({"type":"Feature","geometry":{"type":"Point","coordinates":[lon,lat]},"properties":newp})
        rows.append({"candidate_id":cid,"sentinel2_catalog_items":len(s2),
          "landsat_catalog_items":len(ls),"pixel_observations_extracted":0,
          "catalog_match_count":len(matches),"status":newp["v869_optical_evidence_status"]})
    OUT_GEO.write_text(json.dumps({"type":"FeatureCollection","name":"V8.69 optical catalogue matches per candidate","features":features},indent=2,ensure_ascii=False),encoding="utf-8")
    with OUT_JSON.open("w",encoding="utf-8") as f:
        json.dump({"version":"V8.69","generated_at_utc":datetime.now(timezone.utc).isoformat(),
          "catalog_api":API,"search_window_utc":{"start":START,"end_exclusive":END},
          "search_bbox_wgs84":bbox,"collections":COLLECTIONS,"catalog_pages":pages_by_collection,
          "catalog_item_count_unique":len(records),"candidate_count":len(pts),
          "candidate_matches":{cid:{"sentinel2":[r for r in candidate_summary[cid] if r["collection"]=="sentinel-2-l2a"],
            "landsat":[r for r in candidate_summary[cid] if r["collection"]=="landsat-c2-l2"]} for cid,_,_,_ in pts},
          "items":records,"catalog_errors":errors,
          "interpretation":"Catalogue footprints establish only that scenes cover candidate coordinates. No raster pixels, cloud masks, reflectance, NDVI, temperature or anomaly cause were extracted in this version.",
          "limitations":["Metadata discovery only; no per-pixel extraction or radiometric analysis.",
          "Scene coverage is not proof of a leak, pipe, valve, chamber, metal or buried works.",
          "Cloud cover is scene-level where supplied, not a candidate-pixel quality result.",
          "Coordinates remain provisional raster-derived locations; GPS accuracy is uncertified.",
          "No independent evidence confidence or cause percentages calculated."],
          "leak_confirmed":False,"confidence_percentages_fabricated":False,
          "main_modified":False,"commerce_modified":False,"production_deployed":False},f,indent=2,ensure_ascii=False)
    with OUT_CSV.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    qa={"version":"V8.69","candidate_count":len(pts),"catalog_items_found":len(records),
      "sentinel2_catalog_query_succeeded":pages_by_collection.get("sentinel-2-l2a",0)>0,
      "landsat_catalog_query_succeeded":pages_by_collection.get("landsat-c2-l2",0)>0,
      "catalog_errors":errors,"pixel_observations_extracted":0,
      "coordinates_modified":False,"candidate_ids_preserved":len({x[0] for x in pts})==len(pts),
      "no_leak_claims":True,"no_confidence_percentages_fabricated":True,
      "main_modified":False,"commerce_modified":False,"production_deployed":False,
      "status":"V869_CATALOG_METADATA_DISCOVERY_COMPLETE" if records else "V869_NO_CATALOG_ITEMS_FOUND"}
    QA.write_text(json.dumps(qa,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps(qa,indent=2,ensure_ascii=False))
    if not records and len(errors)==len(COLLECTIONS):
        raise RuntimeError("All STAC catalogue queries failed; no evidence ingestion claimed")

if __name__=="__main__": main()

# Trigger V8.69 isolated real optical STAC catalogue discovery.
