#!/usr/bin/env python3
"""V8.42 focused real-data ingestion for Abobo; no anomaly score until calibration QA."""
import json, math
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import numpy as np
import rasterio
from rasterio.windows import Window, from_bounds
from pyproj import Transformer

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
SIGN = "https://planetarycomputer.microsoft.com/api/sas/v1/sign"
CENTER_LAT, CENTER_LON = 5.416, -4.020
RADIUS_M = 1500.0
BBOX = [-4.04, 5.395, -4.00, 5.437]
START, END = "2026-09-01T00:00:00Z", "2026-12-10T00:00:00Z"
NODATA_OUT = -9999.0

def get_json(url, body=None):
    data = None if body is None else json.dumps(body).encode()
    headers = {"Accept":"application/geo+json, application/json", "User-Agent":"ADI-WLF-V8.42"}
    if data is not None: headers["Content-Type"] = "application/json"
    with urlopen(Request(url, data=data, headers=headers), timeout=90) as r:
        return json.loads(r.read().decode("utf-8"))

def stac_pair():
    result = get_json(STAC, {"collections":["sentinel-1-rtc"], "bbox":BBOX,
                             "datetime":f"{START}/{END}", "limit":100})
    rows=[]
    for item in result.get("features", []):
        p=item.get("properties", {})
        row={"id":item["id"],"datetime":p.get("datetime"),"platform":p.get("platform"),
             "orbit":p.get("sat:orbit_state"),"relative_orbit":p.get("sat:relative_orbit"),
             "assets":item.get("assets",{})}
        if all(row[k] for k in ("datetime","platform","orbit","relative_orbit")):
            rows.append(row)
    groups={}
    for row in rows:
        groups.setdefault((row["platform"],row["orbit"],row["relative_orbit"]),[]).append(row)
    groups=[(k,sorted(v,key=lambda x:x["datetime"],reverse=True)) for k,v in groups.items() if len(v)>=2]
    groups.sort(key=lambda x:x[1][0]["datetime"],reverse=True)
    if not groups: raise RuntimeError("No same-platform/orbit/relative-orbit pair found")
    key,pair=groups[0]
    return len(result.get("features",[])),key,pair[:2]

def signed_href(href):
    data=get_json(SIGN+"?"+urlencode({"href":href}))
    if not data.get("href"): raise RuntimeError("SAS signing did not return href")
    return data["href"]

def integer_offset(reference, other):
    a,b=reference.transform,other.transform
    if reference.crs != other.crs: raise RuntimeError("Scene CRS mismatch")
    if any(abs(v)>1e-10 for v in (a.b,a.d,b.b,b.d)): raise RuntimeError("Rotated/sheared raster grid")
    if not (math.isclose(a.a,b.a,abs_tol=1e-9) and math.isclose(a.e,b.e,abs_tol=1e-9)):
        raise RuntimeError("Pixel size mismatch")
    dc=(b.c-a.c)/a.a
    dr=(b.f-a.f)/a.e
    if not (math.isclose(dc,round(dc),abs_tol=1e-7) and math.isclose(dr,round(dr),abs_tol=1e-7)):
        raise RuntimeError("Scene origins are not on the same integer pixel lattice")
    return int(round(dc)),int(round(dr))

def intersect_window(ref, other, offset, bounds):
    dc,dr=offset
    c0=max(0,dc); r0=max(0,dr)
    c1=min(ref.width,dc+other.width); r1=min(ref.height,dr+other.height)
    if c1<=c0 or r1<=r0: raise RuntimeError("Scenes have no common native-pixel overlap")
    overlap=Window(c0,r0,c1-c0,r1-r0)
    aoi=from_bounds(*bounds, transform=ref.transform).round_offsets().round_lengths()
    ac0=max(int(aoi.col_off),int(overlap.col_off))
    ar0=max(int(aoi.row_off),int(overlap.row_off))
    ac1=min(int(aoi.col_off+aoi.width),int(overlap.col_off+overlap.width))
    ar1=min(int(aoi.row_off+aoi.height),int(overlap.row_off+overlap.height))
    if ac1<=ac0 or ar1<=ar0: raise RuntimeError("Abobo AOI does not intersect common scene overlap")
    wa=Window(ac0,ar0,ac1-ac0,ar1-ar0)
    wb=Window(ac0-dc,ar0-dr,ac1-ac0,ar1-ar0)
    return wa,wb,overlap

def tags_summary(ds):
    alltags=ds.tags()
    bandtags=ds.tags(1) if ds.count else {}
    needles=("CAL","SCALE","OFFSET","UNIT","POLAR","RTC","GAMMA","SIGMA","PROCESS")
    return {"crs":str(ds.crs),"transform":list(ds.transform)[:6],
            "width":ds.width,"height":ds.height,"resolution_m":list(ds.res),
            "dtype":list(ds.dtypes),"nodata":ds.nodata,"scale":list(ds.scales),
            "offset":list(ds.offsets),"units":list(ds.units),
            "dataset_tags":{k:v for k,v in alltags.items() if any(n in k.upper() for n in needles)},
            "band1_tags":{k:v for k,v in bandtags.items() if any(n in k.upper() for n in needles)}}

def main():
    nitems,key,pair=stac_pair()
    first,second=pair
    opened={}
    try:
        for scene in pair:
            opened[scene["id"]]={}
            for pol in ("vv","vh"):
                asset=scene["assets"].get(pol)
                if not asset: raise RuntimeError(f"Missing {pol} asset for {scene['id']}")
                opened[scene["id"]][pol]=rasterio.open(signed_href(asset["href"]))
        a_vv=opened[first["id"]]["vv"]; b_vv=opened[second["id"]]["vv"]
        a_vh=opened[first["id"]]["vh"]; b_vh=opened[second["id"]]["vh"]
        if not (a_vv.crs==a_vh.crs==b_vv.crs==b_vh.crs):
            raise RuntimeError("VV/VH or temporal scene CRS mismatch")
        off_vv=integer_offset(a_vv,b_vv)
        off_vh=integer_offset(a_vh,b_vh)
        if off_vv!=off_vh: raise RuntimeError("VV and VH native-grid offsets disagree")
        transformer=Transformer.from_crs("EPSG:4326",a_vv.crs,always_xy=True)
        cx,cy=transformer.transform(CENTER_LON,CENTER_LAT)
        bounds=(cx-RADIUS_M,cy-RADIUS_M,cx+RADIUS_M,cy+RADIUS_M)
        wa,wb,overlap=intersect_window(a_vv,b_vv,off_vv,bounds)
        # VH must cover the exact same native windows; assert before reading.
        if wa.width> a_vh.width or wa.height>a_vh.height: raise RuntimeError("VH dimensions inconsistent")
        arrays=[]; masks=[]; summaries={}
        for label,ds,win in (
            ("VV_A",a_vv,wa),("VH_A",a_vh,wa),
            ("VV_B",b_vv,wb),("VH_B",b_vh,wb)):
            raw=ds.read(1,window=win,masked=False).astype(np.float32)
            valid=(ds.read_masks(1,window=win)>0)&np.isfinite(raw)
            raw[~valid]=NODATA_OUT
            arrays.append(raw); masks.append(valid)
            vals=raw[valid]
            summaries[label]={"valid_pixels":int(valid.sum()),
                "valid_fraction":float(valid.mean()),
                "raw_min":float(vals.min()) if vals.size else None,
                "raw_max":float(vals.max()) if vals.size else None,
                "raw_mean":float(vals.mean()) if vals.size else None}
        common=np.logical_and.reduce(masks)
        out="v842-abobo-sentinel1-native-stack.tif"
        profile=a_vv.profile.copy()
        profile.update(driver="GTiff",height=int(wa.height),width=int(wa.width),
                       count=4,dtype="float32",nodata=NODATA_OUT,
                       transform=a_vv.window_transform(wa),compress="deflate",
                       tiled=True,bigtiff="IF_SAFER")
        with rasterio.open(out,"w",**profile) as dst:
            for i,(arr,name) in enumerate(zip(arrays,("VV_20261205","VH_20261205","VV_20261123","VH_20261123")),1):
                dst.write(arr, i); dst.set_band_description(i,name)
            dst.update_tags(project="ADI WATER LEAK FINDER",version="V8.42",
                area="Abobo pilot focused AOI",center_lat=str(CENTER_LAT),
                center_lon=str(CENTER_LON),radius_m=str(RADIUS_M),
                source="Microsoft Planetary Computer Sentinel-1 RTC",
                scene_a=first["id"],scene_b=second["id"],
                processing="Native-pixel crop and stack; no resampling; raw source values preserved",
                calibration="NOT_INDEPENDENTLY_VERIFIED; do not score temporal anomalies yet",
                interpretation="Surface radar context only; not direct leak/pipe/valve detection")
        report={
          "version":"V8.42","generated_at_utc":datetime.now(timezone.utc).isoformat(),
          "catalog_items_returned":nitems,"collection":"sentinel-1-rtc",
          "pair":{"platform":key[0],"orbit_state":key[1],"relative_orbit":key[2],
            "scene_a":{"id":first["id"],"datetime":first["datetime"]},
            "scene_b":{"id":second["id"],"datetime":second["datetime"]}},
          "aoi":{"center_lat":CENTER_LAT,"center_lon":CENTER_LON,"radius_m":RADIUS_M,
            "crs":str(a_vv.crs),"width_pixels":int(wa.width),"height_pixels":int(wa.height),
            "pixel_count":int(wa.width*wa.height)},
          "native_grid":{"integer_pixel_offset_other_vs_a":{"column":off_vv[0],"row":off_vv[1]},
            "resampling_used":False,"common_overlap_pixels":int(overlap.width*overlap.height),
            "aoi_windows":[int(wa.col_off),int(wa.row_off),int(wa.width),int(wa.height)],
            "scene_b_windows":[int(wb.col_off),int(wb.row_off),int(wb.width),int(wb.height)]},
          "source_metadata":{"scene_a_vv":tags_summary(a_vv),"scene_a_vh":tags_summary(a_vh),
            "scene_b_vv":tags_summary(b_vv),"scene_b_vh":tags_summary(b_vh)},
          "band_quality":summaries,"all_four_band_common_valid_pixels":int(common.sum()),
          "all_four_band_common_valid_fraction":float(common.mean()),
          "output":{"geotiff":out,"bands":["VV_A","VH_A","VV_B","VH_B"],
            "format":"GeoTIFF EPSG:32630; native pixel grid; suitable for QGIS/QField inspection"},
          "readiness":{"real_satellite_data_downloaded":True,"focused_aoi_stack_created":True,
            "radiometric_calibration_provenance_verified":False,
            "temporal_anomaly_scoring_performed":False,"gps_candidates_created":False,
            "next_gate":"Verify RTC radiometric convention/calibration metadata and source geolocation before anomaly scoring."},
          "integrity":{"synthetic_data_used":False,"coordinates_fabricated":False,
            "leak_confirmed":False,"main_modified":False,"commerce_modified":False,
            "production_deployed":False}}
        Path("v842-abobo-ingestion-report.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
        print(json.dumps({"status":"FOCUSED_REAL_DATA_INGESTION_COMPLETE",
            "aoi":report["aoi"],"pair":report["pair"],"native_grid":report["native_grid"],
            "common_valid_fraction":report["all_four_band_common_valid_fraction"],
            "readiness":report["readiness"]},indent=2))
    finally:
        for scene in opened.values():
            for ds in scene.values(): ds.close()

if __name__=="__main__": main()

# V8.42 trigger verification: preserve processing behavior.
