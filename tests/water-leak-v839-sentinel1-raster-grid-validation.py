#!/usr/bin/env python3
"""V8.39 Sentinel-1 RTC real-raster grid/provenance validation for Abobo."""
import json, math
from datetime import datetime, timezone
from urllib.request import Request, urlopen
import rasterio

STAC="https://planetarycomputer.microsoft.com/api/stac/v1/search"
BBOX=[-4.035,5.400,-4.005,5.432]
START="2026-09-01T00:00:00Z"; END="2026-12-10T00:00:00Z"

def stac_items():
    body={"collections":["sentinel-1-rtc"],"bbox":BBOX,"datetime":f"{START}/{END}","limit":100}
    req=Request(STAC,data=json.dumps(body).encode(),headers={"Content-Type":"application/json","Accept":"application/geo+json","User-Agent":"ADI-WLF-V8.39"})
    with urlopen(req,timeout=90) as r: return json.loads(r.read().decode()).get("features",[])

def props(item):
    p=item.get("properties",{})
    return {"id":item.get("id"),"datetime":p.get("datetime"),"platform":p.get("platform"),
            "orbit_state":p.get("sat:orbit_state"),"relative_orbit":p.get("sat:relative_orbit"),
            "epsg":p.get("proj:epsg"),"assets":item.get("assets",{})}

def inspect_asset(asset):
    href=asset.get("href")
    if not href: return {"opened":False,"error":"Missing asset href"}
    try:
        # GDAL performs range reads; no full local raster copy is required.
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.tiff"):
            with rasterio.open(href) as ds:
                return {"opened":True,"driver":ds.driver,"width":ds.width,"height":ds.height,
                        "count":ds.count,"crs":str(ds.crs),"transform":list(ds.transform)[:6],
                        "bounds":[ds.bounds.left,ds.bounds.bottom,ds.bounds.right,ds.bounds.top],
                        "resolution":[ds.res[0],ds.res[1]],"nodata":ds.nodata,"dtypes":list(ds.dtypes)}
    except Exception as e: return {"opened":False,"error":f"{type(e).__name__}: {e}"}

def same_grid(a,b):
    return a.get("opened") and b.get("opened") and all(
        a[k]==b[k] for k in ("width","height","crs","transform")
    )

def main():
    items=stac_items()
    rows=[props(x) for x in items]
    # Choose a real pair from same platform/orbit track, prioritizing newest.
    groups={}
    for row in rows:
        key=(row["platform"],row["orbit_state"],row["relative_orbit"])
        if all(key): groups.setdefault(key,[]).append(row)
    eligible=[(k,sorted(v,key=lambda x:x.get("datetime") or "",reverse=True)) for k,v in groups.items() if len(v)>=2]
    eligible.sort(key=lambda kv:kv[1][0].get("datetime") or "",reverse=True)
    report={"version":"V8.39","generated_at_utc":datetime.now(timezone.utc).isoformat(),
            "source":"Microsoft Planetary Computer STAC / Sentinel-1 RTC",
            "pilot_bbox_wgs84":BBOX,"catalog_items":len(rows),"pair":None,
            "raster_validation":{},"decision":{}}
    if not eligible:
        report["decision"]={"status":"BLOCKED_NO_COMPATIBLE_SCENE_PAIR","anomaly_analysis_performed":False,"gps_candidates_created":False}
    else:
        key,pair=eligible[0]; chosen=pair[:2]
        report["pair"]={"selection_key":{"platform":key[0],"orbit_state":key[1],"relative_orbit":key[2]},
                        "scenes":[{"id":x["id"],"datetime":x["datetime"]} for x in chosen]}
        checks={}
        for scene in chosen:
            assets=scene["assets"]
            checks[scene["id"]]={}
            for band in ("vv","vh"):
                if band not in assets:
                    checks[scene["id"]][band]={"opened":False,"error":"Asset key absent"}
                else:
                    checks[scene["id"]][band]=inspect_asset(assets[band])
        report["raster_validation"]=checks
        valid=[checks[s["id"]] for s in chosen]
        vv_aligned=same_grid(valid[0].get("vv",{}),valid[1].get("vv",{}))
        vh_aligned=same_grid(valid[0].get("vh",{}),valid[1].get("vh",{}))
        report["decision"]={
          "vv_pair_same_native_grid":vv_aligned,"vh_pair_same_native_grid":vh_aligned,
          "all_four_assets_opened":all(valid[i].get(b,{}).get("opened") for i in range(2) for b in ("vv","vh")),
          "anomaly_analysis_performed":False,"gps_candidates_created":False,
          "status":"RASTER_GRID_VALIDATION_PASSED_READY_FOR_CALIBRATION_QA" if vv_aligned and vh_aligned else "STOP_GRID_OR_ASSET_VALIDATION_FAILED",
          "reason":"This stage only inspects real raster metadata and native-grid equality. It does not resample, calculate anomalies, or assert leak evidence."
        }
    report["integrity"]={"synthetic_data_used":False,"coordinates_fabricated":False,"leak_confirmed":False,
                         "main_modified":False,"commerce_modified":False,"production_deployed":False}
    with open("v839-sentinel1-raster-validation.json","w",encoding="utf-8") as f: json.dump(report,f,indent=2,ensure_ascii=False)
    print(json.dumps({"version":"V8.39","catalog_items":len(rows),"pair":report["pair"],
                      "decision":report["decision"]},indent=2))
    # Keep CI successful even when evidence reveals a scientifically meaningful blocker.
if __name__=="__main__": main()
