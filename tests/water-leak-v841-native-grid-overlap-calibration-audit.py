#!/usr/bin/env python3
"""V8.41: native-grid overlap and Sentinel-1 RTC calibration metadata audit."""
import json, math
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
import numpy as np
import rasterio
from rasterio.windows import Window

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
SIGN = "https://planetarycomputer.microsoft.com/api/sas/v1/sign"
BBOX = [-4.035, 5.400, -4.005, 5.432]
START, END = "2026-09-01T00:00:00Z", "2026-12-10T00:00:00Z"
SAMPLE_STRIDE = 10
BLOCK = 512

def get_json(url, body=None):
    data = None if body is None else json.dumps(body).encode()
    headers = {"Accept": "application/geo+json, application/json",
               "User-Agent": "ADI-WLF-V8.41"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    with urlopen(Request(url, data=data, headers=headers), timeout=90) as r:
        return json.loads(r.read().decode("utf-8"))

def sign(href):
    result = get_json(SIGN + "?" + urlencode({"href": href}))
    if not result.get("href"):
        raise RuntimeError("Planetary Computer signing response missing href")
    return result["href"]

def catalog():
    result = get_json(STAC, {"collections":["sentinel-1-rtc"], "bbox":BBOX,
                             "datetime":f"{START}/{END}", "limit":100})
    rows=[]
    for item in result.get("features", []):
        p=item.get("properties", {})
        rows.append({"id":item.get("id"), "datetime":p.get("datetime"),
                     "platform":p.get("platform"), "orbit":p.get("sat:orbit_state"),
                     "relative_orbit":p.get("sat:relative_orbit"),
                     "assets":item.get("assets", {})})
    groups={}
    for row in rows:
        key=(row["platform"],row["orbit"],row["relative_orbit"])
        if all(key): groups.setdefault(key,[]).append(row)
    eligible=[(k,sorted(v,key=lambda x:x["datetime"] or "",reverse=True))
              for k,v in groups.items() if len(v)>=2]
    eligible.sort(key=lambda x:x[1][0]["datetime"] or "",reverse=True)
    if not eligible: raise RuntimeError("No same-platform/orbit scene pair")
    key,pair=eligible[0]
    return len(rows),key,pair[:2]

def metadata(ds):
    keys=("AREA_OR_POINT","TIFFTAG_DATETIME","TIFFTAG_SOFTWARE","TIFFTAG_IMAGEDESCRIPTION",
          "TIFFTAG_DOCUMENTNAME","TIFFTAG_COPYRIGHT")
    default={k:v for k,v in ds.tags().items()
             if k in keys or any(t in k.upper() for t in
             ("CAL","SCALE","OFFSET","UNIT","POLAR","RTC","GAMMA","SIGMA","ORBIT","PROCESS"))}
    band_tags=[]
    for i in range(1,ds.count+1):
        band_tags.append({"band":i,"description":ds.descriptions[i-1],
                          "unit":ds.units[i-1],"scale":ds.scales[i-1],
                          "offset":ds.offsets[i-1],
                          "tags":{k:v for k,v in ds.tags(i).items()
                                  if any(t in k.upper() for t in
                                  ("CAL","SCALE","OFFSET","UNIT","POLAR","RTC","GAMMA","SIGMA"))}})
    return {"driver":ds.driver,"width":ds.width,"height":ds.height,
            "crs":str(ds.crs),"transform":list(ds.transform)[:6],
            "resolution":[ds.res[0],ds.res[1]],"nodata":ds.nodata,
            "dtypes":list(ds.dtypes),"dataset_tags":default,"bands":band_tags}

def grid_offset(ref, other):
    # Only permit north-up, same CRS and identical pixel size; integer offsets only.
    if ref.crs != other.crs: return None, "CRS mismatch"
    a,b=ref.transform,other.transform
    if any(abs(v)>1e-10 for v in (a.b,a.d,b.b,b.d)): return None, "Rotated/sheared grid"
    if not (math.isclose(a.a,b.a,abs_tol=1e-9) and
            math.isclose(a.e,b.e,abs_tol=1e-9)): return None, "Pixel resolution mismatch"
    dc=(b.c-a.c)/a.a
    dr=(b.f-a.f)/a.e
    if not (math.isclose(dc,round(dc),abs_tol=1e-7) and
            math.isclose(dr,round(dr),abs_tol=1e-7)):
        return None, "Origins are not on the same integer pixel lattice"
    return (int(round(dc)),int(round(dr))), None

def overlap_windows(ref, other, offset):
    dc,dr=offset
    c0=max(0,dc); r0=max(0,dr)
    c1=min(ref.width,dc+other.width); r1=min(ref.height,dr+other.height)
    if c1<=c0 or r1<=r0: return None
    w=Window(c0,r0,c1-c0,r1-r0)
    other_w=Window(c0-dc,r0-dr,c1-c0,r1-r0)
    return w,other_w

def sampled_compare(ds_a,ds_b,wa,wb):
    total=valid=0
    stats=[{"n":0,"sum":0.0,"sumsq":0.0,"min":None,"max":None},
           {"n":0,"sum":0.0,"sumsq":0.0,"min":None,"max":None}]
    height=int(wa.height); width=int(wa.width)
    for r in range(0,height,BLOCK):
        for c in range(0,width,BLOCK):
            h=min(BLOCK,height-r); w=min(BLOCK,width-c)
            xa=ds_a.read(1,window=Window(wa.col_off+c,wa.row_off+r,w,h),
                         masked=False)[::SAMPLE_STRIDE,::SAMPLE_STRIDE]
            xb=ds_b.read(1,window=Window(wb.col_off+c,wb.row_off+r,w,h),
                         masked=False)[::SAMPLE_STRIDE,::SAMPLE_STRIDE]
            ma=ds_a.read_masks(1,window=Window(wa.col_off+c,wa.row_off+r,w,h))[::SAMPLE_STRIDE,::SAMPLE_STRIDE] > 0
            mb=ds_b.read_masks(1,window=Window(wb.col_off+c,wb.row_off+r,w,h))[::SAMPLE_STRIDE,::SAMPLE_STRIDE] > 0
            mask=ma & mb & np.isfinite(xa) & np.isfinite(xb)
            total += mask.size
            valid += int(mask.sum())
            for idx,arr in enumerate((xa,xb)):
                v=arr[mask].astype(np.float64)
                if v.size:
                    s=stats[idx]; s["n"]+=int(v.size); s["sum"]+=float(v.sum())
                    s["sumsq"]+=float(np.square(v).sum())
                    mn=float(v.min()); mx=float(v.max())
                    s["min"]=mn if s["min"] is None else min(s["min"],mn)
                    s["max"]=mx if s["max"] is None else max(s["max"],mx)
    for s in stats:
        n=s["n"]
        if n:
            s["mean"]=s["sum"]/n
            s["std_sampled"]=math.sqrt(max(0.0,s["sumsq"]/n-s["mean"]**2))
        s.pop("sum",None); s.pop("sumsq",None)
    return {"sample_stride_pixels":SAMPLE_STRIDE,"sampled_positions":total,
            "joint_valid_sampled_positions":valid,"valid_fraction_of_sample":valid/total if total else None,
            "scene_a_sampled_values":stats[0],"scene_b_sampled_values":stats[1]}

def main():
    nitems,key,pair=catalog()
    report={"version":"V8.41","generated_at_utc":datetime.now(timezone.utc).isoformat(),
            "source":"Microsoft Planetary Computer Sentinel-1 RTC; SAS-signed COG assets",
            "catalog_items":nitems,"pair":{"platform":key[0],"orbit_state":key[1],
            "relative_orbit":key[2],"scenes":[{"id":x["id"],"datetime":x["datetime"]} for x in pair]},
            "asset_metadata":{},"native_grid":{},"sampled_common_pixels":{},
            "decision":{}}
    opened={}
    try:
        for scene in pair:
            opened[scene["id"]]={}
            for band in ("vv","vh"):
                asset=scene["assets"].get(band)
                if not asset: raise RuntimeError(f"Missing {band} asset in {scene['id']}")
                href=sign(asset["href"])
                ds=rasterio.open(href)
                opened[scene["id"]][band]=ds
                report["asset_metadata"].setdefault(scene["id"],{})[band]=metadata(ds)
        a,b=pair
        for band in ("vv","vh"):
            da=opened[a["id"]][band]; db=opened[b["id"]][band]
            offset,error=grid_offset(da,db)
            if error:
                report["native_grid"][band]={"aligned_integer_pixel_lattice":False,"reason":error}
                continue
            wins=overlap_windows(da,db,offset)
            if not wins:
                report["native_grid"][band]={"aligned_integer_pixel_lattice":True,"overlap":False}
                continue
            wa,wb=wins
            report["native_grid"][band]={
                "aligned_integer_pixel_lattice":True,"origin_offset_other_in_reference_pixels":{"column":offset[0],"row":offset[1]},
                "resampling_used":False,"overlap_width_pixels":int(wa.width),
                "overlap_height_pixels":int(wa.height),
                "overlap_pixel_positions":int(wa.width*wa.height),
                "reference_window":[int(wa.col_off),int(wa.row_off),int(wa.width),int(wa.height)],
                "other_window":[int(wb.col_off),int(wb.row_off),int(wb.width),int(wb.height)]}
            report["sampled_common_pixels"][band]=sampled_compare(da,db,wa,wb)
        lattice=all(report["native_grid"].get(x,{}).get("aligned_integer_pixel_lattice") and
                    report["native_grid"].get(x,{}).get("overlap") is not False
                    for x in ("vv","vh"))
        report["decision"]={"same_native_pixel_lattice_vv_vh":bool(lattice),
            "resampling_used":False,"common_overlap_sampled":bool(report["sampled_common_pixels"]),
            "calibration_provenance_complete":False,
            "anomaly_analysis_performed":False,"gps_candidates_created":False,
            "status":"NATIVE_OVERLAP_ESTABLISHED_CALIBRATION_REVIEW_REQUIRED" if lattice
                    else "STOP_NATIVE_GRID_INCOMPATIBLE",
            "reason":"Integer-pixel overlap can be compared by matching native windows without resampling. "
                     "Sampled values are diagnostic only. RTC calibration/processing provenance still "
                     "requires authoritative confirmation before temporal anomaly scoring."}
    finally:
        for scenes in opened.values():
            for ds in scenes.values(): ds.close()
    report["integrity"]={"synthetic_data_used":False,"coordinates_fabricated":False,
        "leak_confirmed":False,"main_modified":False,"commerce_modified":False,
        "production_deployed":False}
    with open("v841-native-grid-overlap-calibration-audit.json","w",encoding="utf-8") as f:
        json.dump(report,f,indent=2,ensure_ascii=False)
    print(json.dumps({"version":"V8.41","catalog_items":nitems,
        "native_grid":report["native_grid"],"decision":report["decision"]},indent=2))

if __name__=="__main__": main()

# V8.41 workflow trigger verification commit; no processing behavior changed.
