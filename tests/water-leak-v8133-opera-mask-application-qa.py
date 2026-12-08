#!/usr/bin/env python3
"""V8.13.3 controlled OPERA mask application QA; read-only, no GPS output."""
import importlib.util, json, math
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import rasterio
from affine import Affine
from rasterio.windows import Window, from_bounds
from rasterio.warp import transform_bounds

BASE = Path("tests/water-leak-v813-asf-opera-native-raster-auth-qa.py")
MASK_QA = Path("tests/water-leak-v8132-opera-mask-semantics-qa.py")
OUT = Path("v8133-opera-mask-application-qa.json")
def load(path, name):
    spec=importlib.util.spec_from_file_location(name,path)
    mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod
base=load(BASE,"base_qa")
maskqa=load(MASK_QA,"mask_qa")
AOI=[-4.10,5.37,-3.95,5.50]
BURSTS=("T037_078371_IW2","T037_078370_IW2")
DATES={"2026-11-11","2026-11-23"}
TERMS=("mask","layover","shadow","static","rfi","noise","quality","valid")
report={
 "version":"V8.13.3-OPERA-controlled-mask-application-QA-1.0",
 "mode":"READ_ONLY_CONTROLLED_MASK_APPLICATION_AND_COMMON_PIXEL_AB_QA",
 "generated_at_utc":None,"aoi_bbox_wgs84":AOI,
 "mask_policy":{"retain_only_class_0":True,"exclude_classes":{"1":"shadow","2":"layover","3":"layover and shadow","255":"invalid/fill value"},
                "require_documented_metadata_semantics":True,"resampling":"NONE"},
 "source_rasters_modified":False,"full_files_downloaded":False,
 "gps_candidates_enabled":False,"leak_diagnosis_enabled":False,
 "pairs":[],"decision":"NOT_STARTED"
}
def props(row): return row.get("properties",row) if isinstance(row,dict) else {}
def walk(value,path=""):
    out=[]
    if isinstance(value,dict):
        for k,v in value.items(): out.extend(walk(v,path+"."+str(k)))
    elif isinstance(value,list):
        for i,v in enumerate(value): out.extend(walk(v,path+"["+str(i)+"]"))
    elif isinstance(value,str) and value.lower().startswith(("http://","https://")):
        name=value.split("?",1)[0].rstrip("/").rsplit("/",1)[-1]
        if any(t in name.lower() for t in TERMS): out.append({"name":name,"url":value,"field_path":path})
    return out
def read_aoi(url):
    signed=base.resolve_asset_url(url)
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",GDAL_HTTP_MULTIRANGE="YES",
                      GDAL_HTTP_MAX_RETRY="3",GDAL_HTTP_RETRY_DELAY="1"):
        with rasterio.open(signed) as ds:
            if ds.count<1: raise ValueError("Raster has no band")
            bounds=transform_bounds("EPSG:4326",ds.crs,*AOI,densify_pts=21)
            win=from_bounds(*bounds,transform=ds.transform)
            c0=max(0,math.floor(win.col_off)); r0=max(0,math.floor(win.row_off))
            c1=min(ds.width,math.ceil(win.col_off+win.width)); r1=min(ds.height,math.ceil(win.row_off+win.height))
            if c1<=c0 or r1<=r0: raise ValueError("AOI does not intersect raster")
            window=Window(c0,r0,c1-c0,r1-r0)
            raw=ds.read(1,window=window,masked=False)
            mask=ds.read_masks(1,window=window)>0
            nodata=ds.nodata
            valid=mask & np.isfinite(raw)
            if nodata is not None:
                if isinstance(nodata,float) and math.isnan(nodata): valid &= ~np.isnan(raw)
                else: valid &= raw!=nodata
            return {"array":raw,"valid":valid,"crs":str(ds.crs),"transform":ds.transform,
                    "window":[c0,r0,c1-c0,r1-r0],"nodata":nodata,
                    "scale":ds.scales[0] if ds.scales else 1.0,
                    "offset":ds.offsets[0] if ds.offsets else 0.0,
                    "tags":ds.tags(),"dtype":ds.dtypes[0]}
def same_grid(a,b):
    if a["crs"]!=b["crs"]: return False,"CRS differs"
    rel=(~a["transform"])*b["transform"]
    if any(abs(x-y)>1e-7 for x,y in zip((rel.a,rel.b,rel.d,rel.e),(1,0,0,1))):
        return False,"pixel basis differs"
    if abs(rel.c)>1e-6 or abs(rel.f)>1e-6: return False,"pixel origins differ"
    if a["window"]!=b["window"]: return False,"AOI windows differ"
    if a["array"].shape!=b["array"].shape: return False,"array shapes differ"
    return True,None
def stats(x):
    x=np.asarray(x,dtype=np.float64); x=x[np.isfinite(x)]
    if not x.size: return {"count":0}
    return {"count":int(x.size),"mean":float(np.mean(x)),"median":float(np.median(x)),
            "stddev":float(np.std(x)),"p02":float(np.percentile(x,2)),
            "p98":float(np.percentile(x,98)),"min":float(np.min(x)),"max":float(np.max(x))}
def main():
    rows=base.fetch_catalogue()
    compact=[base.compact(r) for r in rows]
    completed=0; blocked=0
    for burst in BURSTS:
        dated={}
        for raw,item in zip(rows,compact):
            day=str(item.get("start_time",""))[:10]
            if (item.get("burst_id")==burst and item.get("platform")=="Sentinel-1C"
                and str(item.get("direction","")).upper()=="DESCENDING"
                and str(item.get("relative_orbit"))=="37" and day in DATES):
                dated.setdefault(day,(raw,item))
        pair={"burst_id":burst,"status":"BLOCKED","polarizations":{}}
        if not DATES.issubset(dated):
            pair["reason"]="Expected Sentinel-1C descending relative-orbit-37 pair not both found"
            report["pairs"].append(pair); blocked+=1; continue
        pair["acquisitions"]={day:dated[day][1].get("start_time") for day in sorted(DATES)}
        mask_reads={}
        for day in sorted(DATES):
            raw,item=dated[day]
            candidates=walk(props(raw))
            unique=[]; seen=set()
            for c in candidates:
                if c["url"] not in seen: seen.add(c["url"]); unique.append(c)
            # Use only an asset whose own raster metadata documents the expected classes.
            valid_masks=[]
            errors=[]
            for c in unique:
                try:
                    m=read_aoi(c["url"])
                    sem=maskqa.parse_mask_semantics(m["tags"])
                    if sem["validated"]: valid_masks.append((c,m,sem))
                except Exception as e: errors.append(type(e).__name__+":"+str(e)[:180])
            if len(valid_masks)!=1:
                mask_reads[day]={"status":"BLOCKED","documented_mask_count":len(valid_masks),
                                 "candidate_count":len(unique),"errors":errors[:8]}
            else:
                c,m,sem=valid_masks[0]
                vals,counts=np.unique(m["array"][m["valid"]],return_counts=True)
                mask_reads[day]={"status":"OK","asset_name":c["name"],"mask":m,"semantics":sem,
                    "value_counts":[{"value":int(v),"count":int(n)} for v,n in zip(vals,counts)]}
        for pol in ("vv","vh"):
            result={"status":"BLOCKED"}
            try:
                if any(mask_reads.get(d,{}).get("status")!="OK" for d in sorted(DATES)):
                    raise ValueError("A unique metadata-validated mask is not available for both acquisitions")
                a_day,b_day=sorted(DATES)
                a_item=dated[a_day][1]; b_item=dated[b_day][1]
                a=read_aoi(a_item[pol+"_url"]); b=read_aoi(b_item[pol+"_url"])
                ma=mask_reads[a_day]["mask"]; mb=mask_reads[b_day]["mask"]
                for label,x,y in (("mask_A_to_"+pol,a,ma),("mask_B_to_"+pol,b,mb)):
                    ok,why=same_grid(x,y)
                    if not ok: raise ValueError(label+" grid mismatch: "+why)
                ok,why=same_grid(a,b)
                if not ok: raise ValueError("A/B native grid mismatch: "+why)
                valid_a= a["valid"] & ma["valid"] & (ma["array"]==0)
                valid_b= b["valid"] & mb["valid"] & (mb["array"]==0)
                common=valid_a & valid_b
                count=int(np.count_nonzero(common))
                if count==0: raise ValueError("No common valid unmasked pixels")
                va=a["array"][common].astype(np.float64)*a["scale"]+a["offset"]
                vb=b["array"][common].astype(np.float64)*b["scale"]+b["offset"]
                delta=vb-va
                mean_a=float(np.mean(va)); mean_b=float(np.mean(vb))
                pct=((mean_b-mean_a)/abs(mean_a)*100.0) if mean_a!=0 else None
                result={"status":"MASK_APPLIED_COMMON_NATIVE_PIXELS_COMPUTED",
                    "common_valid_unmasked_pixels":count,
                    "aoi_pixels":int(common.size),
                    "excluded_A_mask_or_nodata":int(common.size-np.count_nonzero(valid_a)),
                    "excluded_B_mask_or_nodata":int(common.size-np.count_nonzero(valid_b)),
                    "mask_A_value_counts":mask_reads[a_day]["value_counts"],
                    "mask_B_value_counts":mask_reads[b_day]["value_counts"],
                    "A_statistics":stats(va),"B_statistics":stats(vb),
                    "B_minus_A_statistics":stats(delta),
                    "mean_change_percent_descriptive_only":pct,
                    "native_grid_only":True,"resampling":"NONE",
                    "scale_offset_applied_from_raster_metadata":True,
                    "interpretation":"Descriptive backscatter change only; not evidence of a leak, pipe, valve, or buried metal."}
                completed+=1
            except Exception as e:
                result={"status":"BLOCKED","error_type":type(e).__name__,"reason":str(e)[:800]}
                blocked+=1
            pair["polarizations"][pol]=result
        pair["mask_acquisitions"]={d:{k:v for k,v in mask_reads[d].items() if k!="mask"} for d in sorted(mask_reads)}
        pair["status"]="COMPLETED_WITH_MASKED_AB_METRICS" if all(x["status"]=="MASK_APPLIED_COMMON_NATIVE_PIXELS_COMPUTED" for x in pair["polarizations"].values()) else "PARTIAL_OR_BLOCKED"
        report["pairs"].append(pair)
    report["summary"]={"polarization_comparisons_completed":completed,"comparisons_blocked":blocked,
                       "burst_pairs":len(BURSTS)}
    report["decision"]="MASK_APPLICATION_AND_AB_QA_COMPLETED_REVIEW_REQUIRED" if completed==4 and blocked==0 else "MASK_APPLICATION_OR_AB_QA_INCOMPLETE"
    report["limitations"]=[
      "Only pixels with OPERA mask class 0 and valid finite non-nodata values in both acquisitions are retained.",
      "Mask semantics are accepted only when the raster LAYER_DESCRIPTION documents all five expected classes.",
      "All comparisons require exact native-grid, CRS, transform and AOI-window equality; no resampling or interpolation.",
      "Raster scale and offset metadata are applied before descriptive statistics; physical calibration is not independently certified.",
      "Backscatter changes are contextual observations, not leak evidence or proof of buried infrastructure.",
      "Absolute geolocation and field accuracy are not validated; no GPS candidates or leak diagnosis are generated."
    ]
    return 0 if completed==4 and blocked==0 else 2
if __name__=="__main__":
    code=2
    try: code=main()
    except Exception as e:
        report["fatal_error"]={"type":type(e).__name__,"message":str(e)[:1200]}
        report["decision"]="V8133_FATAL_VALIDATION_ERROR"
    finally:
        report["generated_at_utc"]=datetime.now(timezone.utc).isoformat()
        OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
        print(json.dumps(report,indent=2,ensure_ascii=False))
    raise SystemExit(code)
