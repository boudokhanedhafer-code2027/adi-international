#!/usr/bin/env python3
"""Read-only EnMAP coverage check for one user-supplied WGS84 point.
Catalogue footprints only: no raster download, leak inference, or GPS candidate creation.
"""
import json, sys, time
from datetime import datetime, timezone
import requests

LAT, LON = 35.629417, 10.787255
HALF = 0.015  # approximate ~1.5 km search half-width; discovery envelope only
BBOX = [LON-HALF, LAT-HALF, LON+HALF, LAT+HALF]
ROOT = "https://geoservice.dlr.de/eoc/ogc/stac/v1"
COLLECTION = "ENMAP_HSI_L2A"
OUT = "v813-enmap-point-35629417-10787255.json"

def ring_contains(ring, x, y):
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if ((yi > y) != (yj > y)) and (x < (xj-xi)*(y-yi)/(yj-yi+1e-30)+xi):
            inside = not inside
        j = i
    return inside

def contains(geom, x, y):
    if not geom: return False
    typ, c = geom.get("type"), geom.get("coordinates", [])
    if typ == "Polygon":
        return bool(c) and ring_contains(c[0], x, y) and not any(ring_contains(r, x, y) for r in c[1:])
    if typ == "MultiPolygon":
        return any(contains({"type":"Polygon","coordinates":p}, x, y) for p in c)
    return False

def main():
    end = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = {"collections":[COLLECTION], "bbox":BBOX,
               "datetime":f"2022-01-01T00:00:00Z/{end}", "limit":100}
    s = requests.Session()
    s.headers.update({"Accept":"application/geo+json, application/json",
                      "User-Agent":"ADI-Water-Leak-Finder-V8.13-point-coverage-audit/1.0"})
    s.mount("https://", requests.adapters.HTTPAdapter(max_retries=3))
    pages, features, url, method, body, source = 0, [], ROOT+"/search", "POST", payload, ROOT+"/search"
    try:
        while url and pages < 10:
            pages += 1
            if method == "POST":
                r = s.post(url, json=body, timeout=60)
            else:
                r = s.get(url, timeout=60)
            if r.status_code >= 400 and pages == 1:
                url = ROOT+f"/collections/{COLLECTION}/items"
                r = s.get(url, params={"bbox":",".join(map(str,BBOX)),
                    "datetime":payload["datetime"],"limit":100}, timeout=60)
                source = url
            r.raise_for_status()
            page = r.json()
            features.extend(page.get("features", []))
            nxt = next((a for a in page.get("links",[]) if a.get("rel")=="next"), None)
            if nxt:
                from urllib.parse import urljoin
                url = urljoin(url, nxt["href"])
                method = nxt.get("method","GET").upper()
                body = nxt.get("body")
            else:
                url = None
        scenes=[]
        for f in features:
            if contains(f.get("geometry"), LON, LAT):
                p=f.get("properties",{})
                scenes.append({"id":f.get("id"),"datetime":p.get("datetime") or p.get("start_datetime"),
                  "cloud_cover_percent":p.get("eo:cloud_cover"),"platform":p.get("platform"),
                  "processing_level":p.get("processing:level") or p.get("product:type"),
                  "assets_available":sorted((f.get("assets") or {}).keys()),
                  "footprint_contains_test_point":True})
        status = "POINT_COVERED_BY_ENMAP_SCENE_REQUIRES_QUALITY_REVIEW" if scenes else "NO_ENMAP_FOOTPRINT_FOUND_AT_POINT_IN_QUERY"
        result={"project":"ADI WATER LEAK FINDER","module":"V8.13 EnMAP single-point coverage test",
          "point_wgs84":{"latitude":LAT,"longitude":LON,"crs":"EPSG:4326"},
          "search_bbox_wgs84":BBOX,"collection":COLLECTION,
          "date_range_utc":["2022-01-01T00:00:00Z",end],"catalogue_source":source,
          "pages_read":pages,"features_returned":len(features),"scenes_covering_exact_point":len(scenes),
          "status":status,"scenes":scenes,
          "limits":["Catalogue footprint check only; no image pixels downloaded or analyzed.",
          "No cloud, radiometric, or geometric quality acceptance decision.",
          "No leak, pipe, valve, or suspect GPS marker generated.",
          "This test is independent of the Abobo pilot area."]}
    except Exception as e:
        result={"project":"ADI WATER LEAK FINDER","module":"V8.13 EnMAP single-point coverage test",
          "point_wgs84":{"latitude":LAT,"longitude":LON,"crs":"EPSG:4326"},
          "search_bbox_wgs84":BBOX,"collection":COLLECTION,"status":"CATALOG_QUERY_ERROR",
          "error":f"{type(e).__name__}: {e}","scenes_covering_exact_point":None,
          "limits":["A catalogue error is not evidence that no scene exists."]}
    with open(OUT,"w",encoding="utf-8") as f: json.dump(result,f,ensure_ascii=False,indent=2)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0

if __name__=="__main__": sys.exit(main())
