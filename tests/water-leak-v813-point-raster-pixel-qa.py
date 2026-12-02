#!/usr/bin/env python3
"""Read-only raster pixel QA around one supplied WGS84 point.
Downloads/reads only small windows from public Sentinel-1 RTC and Sentinel-2 L2A COG assets.
No leak inference, no candidate GPS, no map marker, no edits to production.
"""
import json, math, os, sys
from datetime import datetime, timezone
import numpy as np
import planetary_computer
from pystac_client import Client
import rasterio
from rasterio.windows import Window

LAT, LON = 35.629417, 10.787255
ROOT = "https://planetarycomputer.microsoft.com/api/stac/v1"
OUT = "v813-point-raster-pixel-qa-35629417-10787255.json"
START = "2026-10-01T00:00:00Z"
END = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
POINT = {"type":"Point","coordinates":[LON,LAT]}

def finite_stats(a):
    x = np.asarray(a, dtype="float64")
    x = x[np.isfinite(x)]
    if x.size == 0:
        return {"valid_pixels":0}
    return {"valid_pixels":int(x.size), "min":float(np.min(x)),
            "p05":float(np.percentile(x,5)), "median":float(np.median(x)),
            "mean":float(np.mean(x)), "p95":float(np.percentile(x,95)),
            "max":float(np.max(x))}

def read_window(asset, label, radius=2):
    signed = planetary_computer.sign(asset)
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
        with rasterio.open(signed.href) as ds:
            row, col = ds.index(LON, LAT)
            if row < 0 or col < 0 or row >= ds.height or col >= ds.width:
                raise ValueError("Point index falls outside raster dimensions")
            c0, r0 = max(0,col-radius), max(0,row-radius)
            c1, r1 = min(ds.width,col+radius+1), min(ds.height,row+radius+1)
            win = Window(c0,r0,c1-c0,r1-r0)
            arr = ds.read(1, window=win, masked=True).astype("float64")
            vals = arr.filled(np.nan)
            nodata = ds.nodata
            if nodata is not None:
                vals[vals == nodata] = np.nan
            return {"asset":label, "crs":str(ds.crs), "resolution":list(ds.res),
                    "raster_size":[ds.width,ds.height], "point_row_col":[int(row),int(col)],
                    "window":{"row_off":int(r0),"col_off":int(c0),
                              "height":int(r1-r0),"width":int(c1-c0)},
                    "nodata":nodata, "dtype":str(ds.dtypes[0]),
                    "scale":ds.scales[0] if ds.scales else None,
                    "offset":ds.offsets[0] if ds.offsets else None,
                    "stats":finite_stats(vals), "samples":vals.tolist()}

def search(collection, query):
    cat=Client.open(ROOT)
    return list(cat.search(collections=[collection], intersects=POINT,
                           datetime=f"{START}/{END}", query=query,
                           max_items=100).items())

def main():
    report={"project":"ADI WATER LEAK FINDER","module":"V8.13 actual raster point-window QA",
      "point_wgs84":{"latitude":LAT,"longitude":LON,"crs":"EPSG:4326"},
      "date_range_utc":[START,END],"catalogue":ROOT,
      "interpretation":["This report samples actual raster pixels in a small window around the supplied point.",
        "Pixel values are observations, not evidence of a leak or buried infrastructure.",
        "No leak score, candidate GPS, or map marker is generated.",
        "S1 and S2 pixel values are not directly interchangeable; acquisition geometry, masks and processing metadata matter."],
      "collections":[]}
    # Sentinel-1: retain a descending relative-orbit group with at least two dates.
    try:
        items=search("sentinel-1-rtc", {"sat:orbit_state":{"eq":"descending"}})
        items.sort(key=lambda i:i.datetime or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
        groups={}
        for it in items:
            p=it.properties
            key=(p.get("sat:relative_orbit"),p.get("sar:instrument_mode"),p.get("sar:polarizations"))
            groups.setdefault(key,[]).append(it)
        pair=None
        for key, group in groups.items():
            if len(group)>=2:
                pair=(key,group[:2]); break
        if not pair: raise RuntimeError("No two-date descending relative-orbit pair found")
        key, group=pair
        rows=[]
        for it in group:
            band={}
            for name in ("vv","vh"):
                if name in it.assets:
                    band[name]=read_window(it.assets[name],name)
            rows.append({"item_id":it.id,"datetime":it.datetime.isoformat(),
                         "platform":it.properties.get("platform"),
                         "relative_orbit":it.properties.get("sat:relative_orbit"),
                         "orbit_state":it.properties.get("sat:orbit_state"),
                         "bands":band})
        report["collections"].append({"collection":"sentinel-1-rtc","status":"PIXEL_WINDOWS_READ",
             "pair_key":{"relative_orbit":key[0],"instrument_mode":key[1]},
             "acquisitions":rows})
    except Exception as e:
        report["collections"].append({"collection":"sentinel-1-rtc","status":"RASTER_READ_ERROR",
                                      "error":type(e).__name__+": "+str(e)})
    # Sentinel-2: choose a low-cloud scene, then read visible/NIR and scene classification.
    try:
        items=search("sentinel-2-l2a", {"eo:cloud_cover":{"lt":30}})
        items.sort(key=lambda i:(i.properties.get("eo:cloud_cover",100), -(i.datetime.timestamp() if i.datetime else 0)))
        if not items: raise RuntimeError("No Sentinel-2 scene below 30% scene cloud cover")
        it=items[0]
        bands={}
        for name in ("B02","B03","B04","B08","SCL"):
            if name in it.assets: bands[name]=read_window(it.assets[name],name)
        scl=bands.get("SCL",{}).get("samples")
        report["collections"].append({"collection":"sentinel-2-l2a","status":"PIXEL_WINDOWS_READ",
            "item_id":it.id,"datetime":it.datetime.isoformat() if it.datetime else None,
            "platform":it.properties.get("platform"),
            "scene_cloud_cover_percent":it.properties.get("eo:cloud_cover"),
            "bands":bands,
            "scl_note":"SCL categorical codes are reported as raw samples; interpret using Sentinel-2 L2A class definitions."})
    except Exception as e:
        report["collections"].append({"collection":"sentinel-2-l2a","status":"RASTER_READ_ERROR",
                                      "error":type(e).__name__+": "+str(e)})
    report["overall_status"]="PIXEL_QA_COMPLETED" if any(x.get("status")=="PIXEL_WINDOWS_READ" for x in report["collections"]) else "NO_PIXEL_WINDOWS_READ"
    with open(OUT,"w",encoding="utf-8") as f: json.dump(report,f,ensure_ascii=False,indent=2,allow_nan=False)
    print(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False))
    if report["overall_status"]!="PIXEL_QA_COMPLETED": return 1
    return 0

if __name__=="__main__": sys.exit(main())
