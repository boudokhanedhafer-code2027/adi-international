#!/usr/bin/env python3
"""V8.13 Tunisia alternate Sentinel-1 RTC pair search.
Read-only diagnostic. Requires >=95% common valid pixels for VV and VH.
Never classifies leaks and never creates GPS candidates.
"""
import json, math, os
from datetime import datetime
import cv2
import numpy as np
import rasterio
import requests
from rasterio.warp import transform_bounds
from rasterio.windows import from_bounds, Window

BBOX = [10.777, 35.626, 10.795, 35.633]
START = os.getenv("START", "2026-09-01T00:00:00Z")
END = os.getenv("END", "2026-12-04T23:59:59Z")
MIN_DAYS = int(os.getenv("MIN_DAYS", "5"))
MIN_COMMON = float(os.getenv("MIN_COMMON", "0.95"))
if not math.isfinite(MIN_COMMON) or MIN_COMMON < 0.95 or MIN_COMMON > 1.0:
    raise ValueError("MIN_COMMON must remain between 0.95 and 1.00; the 95% quality gate cannot be lowered.")
MAX_PAIRS = int(os.getenv("MAX_PAIRS", "30"))
STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
TOKEN_URL = "https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel-1-rtc"
OUT = "v813-tunisia-alternate-pair-report.json"

def meta(item):
    p = item.get("properties", {})
    return {
        "id": item.get("id"), "datetime": p.get("datetime"),
        "platform": (p.get("platform") or p.get("constellation") or "").lower(),
        "orbit_state": p.get("sat:orbit_state"),
        "relative_orbit": p.get("sat:relative_orbit") or p.get("sat:relative_orbit_number"),
        "instrument_mode": p.get("sar:instrument_mode"),
        "product_type": p.get("sar:product_type"),
        "polarizations": sorted(p.get("sar:polarizations") or []),
        "vv": item.get("assets", {}).get("vv", {}).get("href"),
        "vh": item.get("assets", {}).get("vh", {}).get("href"),
    }

def compatible(a,b):
    keys=("platform","orbit_state","relative_orbit","instrument_mode","product_type","polarizations")
    return all(a.get(k) not in (None,"",[]) and a.get(k)==b.get(k) for k in keys) and all(a.get(p) and b.get(p) for p in ("vv","vh"))

def signed(href, token):
    clean=href.split("?",1)[0]
    return clean+"?"+token if ".blob.core.windows.net/" in clean else href

def read_pair(a,b,token,pol):
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",GDAL_HTTP_MAX_RETRY="2",
                      GDAL_HTTP_RETRY_DELAY="1",CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.tiff"):
        with rasterio.open(signed(a[pol],token)) as da, rasterio.open(signed(b[pol],token)) as db:
            if da.crs != db.crs:
                raise RuntimeError(pol+": CRS mismatch")
            ta,tb=da.transform,db.transform
            if any(abs(x-y)>1e-8 for x,y in [(ta.a,tb.a),(ta.b,tb.b),(ta.d,tb.d),(ta.e,tb.e)]):
                raise RuntimeError(pol+": non-parallel pixel grids")
            dc=(tb.c-ta.c)/ta.a; dr=(tb.f-ta.f)/ta.e
            if abs(dc-round(dc))>1e-7 or abs(dr-round(dr))>1e-7:
                raise RuntimeError(pol+": non-integer pixel offset; no implicit resampling")
            cs,rs=int(round(dc)),int(round(dr))
            bounds=transform_bounds("EPSG:4326",da.crs,*BBOX,densify_pts=21)
            w=from_bounds(*bounds,transform=ta)
            c0=max(0,cs,int(math.floor(w.col_off))); r0=max(0,rs,int(math.floor(w.row_off)))
            c1=min(da.width,cs+db.width,int(math.ceil(w.col_off+w.width)))
            r1=min(da.height,rs+db.height,int(math.ceil(w.row_off+w.height)))
            width,height=c1-c0,r1-r0
            if width<16 or height<16:
                raise RuntimeError(pol+": common footprint too small")
            aa=da.read(1,window=Window(c0,r0,width,height),masked=True)
            bb=db.read(1,window=Window(c0-cs,r0-rs,width,height),masked=True)
            va=np.asarray(aa.data,dtype=np.float32); vb=np.asarray(bb.data,dtype=np.float32)
            valid=(~np.ma.getmaskarray(aa)) & (~np.ma.getmaskarray(bb)) & np.isfinite(va) & np.isfinite(vb) & (va>=0) & (vb>=0)
            fraction=float(valid.mean())
            return va,vb,valid,{"crs":str(da.crs),"pixel_shift_B_to_A":[cs,rs],
                "window_native_pixels":[width,height],"valid_pixels":int(valid.sum()),
                "total_pixels":int(valid.size),"valid_fraction":round(fraction,6),
                "A_units":list(da.units) if da.units else None,"B_units":list(db.units) if db.units else None}

def to_u8(arr,valid):
    z=np.log1p(np.maximum(arr,0)); vals=z[valid]
    lo,hi=np.percentile(vals,[2,98])
    if not np.isfinite(lo+hi) or hi<=lo: raise RuntimeError("insufficient contrast")
    u=(np.clip((z-lo)/(hi-lo),0,1)*255).astype(np.uint8); u[~valid]=0
    return cv2.createCLAHE(clipLimit=2.0,tileGridSize=(8,8)).apply(u)

def register(va,vb,valid,coverage,pol):
    ia,ib=to_u8(va,valid),to_u8(vb,valid)
    ia=cv2.GaussianBlur(ia,(3,3),0.7); ib=cv2.GaussianBlur(ib,(3,3),0.7)
    orb=cv2.ORB_create(nfeatures=12000,scaleFactor=1.2,nlevels=8,edgeThreshold=19,fastThreshold=10)
    ka,da=orb.detectAndCompute(ia,valid.astype(np.uint8)*255)
    kb,db=orb.detectAndCompute(ib,valid.astype(np.uint8)*255)
    result={"polarization":pol,"coverage":coverage,"keypoints_A":len(ka),"keypoints_B":len(kb),
            "method":"ORB + Hamming KNN ratio + affinePartial2D RANSAC"}
    if da is None or db is None:
        result.update(status="BLOCKED",reason="descriptors absent",gate_pass=False); return result
    pairs=cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(da,db,k=2)
    good=[m for pair in pairs if len(pair)==2 for m,n in [pair] if m.distance<0.75*n.distance]
    result["ratio_test_matches"]=len(good)
    if len(good)<12:
        result.update(status="BLOCKED",reason="fewer than 12 reliable matches",gate_pass=False); return result
    src=np.float32([ka[m.queryIdx].pt for m in good]).reshape(-1,1,2)
    dst=np.float32([kb[m.trainIdx].pt for m in good]).reshape(-1,1,2)
    M,inliers=cv2.estimateAffinePartial2D(src,dst,method=cv2.RANSAC,ransacReprojThreshold=2.0,
        maxIters=10000,confidence=0.999,refineIters=20)
    if M is None or inliers is None:
        result.update(status="BLOCKED",reason="RANSAC estimation failed",gate_pass=False); return result
    mask=inliers.ravel().astype(bool); pred=cv2.transform(src,M).reshape(-1,2)
    actual=dst.reshape(-1,2); residual=np.linalg.norm(pred-actual,axis=1)[mask]
    h,w=ia.shape; pts=src.reshape(-1,2)[mask]
    cells=set((min(3,int(y/(h/4))),min(3,int(x/(w/4)))) for x,y in pts)
    rmse=float(np.sqrt(np.mean(residual**2))) if len(residual) else None
    count=int(mask.sum()); ratio=count/len(good)
    passed=bool(count>=30 and ratio>=0.25 and rmse is not None and rmse<=0.5 and len(cells)>=8)
    result.update(status="MEASURED",inliers=count,inlier_ratio=round(ratio,5),
        rmse_pixels=round(rmse,5) if rmse is not None else None,
        median_residual_pixels=round(float(np.median(residual)),5) if len(residual) else None,
        residual_translation_pixels_B_to_A=[round(float(M[0,2]),5),round(float(M[1,2]),5)],
        rotation_degrees=round(math.degrees(math.atan2(M[1,0],M[0,0])),5),
        spatial_grid_4x4_cells_with_inliers=len(cells),gate_pass=passed,
        interpretation="Image tie-point diagnostic only; not evidence of a leak.")
    return result

def main():
    print("V8.13 Tunisia alternate pair search:",START,"to",END,"minimum common pixels",MIN_COMMON)
    response=requests.post(STAC,json={"collections":["sentinel-1-rtc"],"bbox":BBOX,
        "datetime":START+"/"+END,"limit":100,"sortby":[{"field":"properties.datetime","direction":"desc"}]},timeout=90)
    response.raise_for_status()
    items=[meta(x) for x in response.json().get("features",[])]
    items=[x for x in items if x["datetime"] and x["vv"] and x["vh"]]
    pairs=[]
    for i,a in enumerate(items):
        for b in items[i+1:]:
            if compatible(a,b):
                ta=datetime.fromisoformat(a["datetime"].replace("Z","+00:00"))
                tb=datetime.fromisoformat(b["datetime"].replace("Z","+00:00"))
                if abs((ta-tb).total_seconds())>=MIN_DAYS*86400:
                    pairs.append((a,b))
    pairs.sort(key=lambda p:max(p[0]["datetime"],p[1]["datetime"]),reverse=True)
    pairs=pairs[:MAX_PAIRS]
    report={"version":"V8.13-Tunisia-alternate-pair-coverage","area":"Tunisia supplied point 35.629417, 10.787255",
        "bbox_epsg4326":BBOX,"period":{"start":START,"end":END},"minimum_common_valid_fraction":MIN_COMMON,
        "stac_scene_count":len(items),"compatible_pairs_tested":0,"tested_pairs":[],
        "selected_pair":None,"results":{},"coverage_gate_pass":False,"final_coregistration_gate_pass":False,
        "gps_candidates_enabled":False}
    if not pairs:
        report["decision"]="NO_COMPATIBLE_PAIR_FOUND"
    else:
        tok=requests.get(TOKEN_URL,timeout=45);tok.raise_for_status(); token=tok.json().get("token")
        if not token: raise RuntimeError("Planetary Computer SAS token missing")
        selected=None; best=None
        for a,b in pairs:
            row={"A":{"id":a["id"],"datetime":a["datetime"]},
                 "B":{"id":b["id"],"datetime":b["datetime"]},"polarizations":{}}
            arrays={}
            try:
                for pol in ("vv","vh"):
                    va,vb,valid,cov=read_pair(a,b,token,pol)
                    row["polarizations"][pol]=cov
                    arrays[pol]=(va,vb,valid,cov)
                row["pair_coverage_pass"]=all(row["polarizations"][p]["valid_fraction"]>=MIN_COMMON for p in ("vv","vh"))
            except Exception as exc:
                row["pair_coverage_pass"]=False; row["error"]=str(exc)
            report["tested_pairs"].append(row); report["compatible_pairs_tested"]+=1
            score=min((row.get("polarizations",{}).get(p,{}).get("valid_fraction",0) for p in ("vv","vh")))
            if best is None or score>best[0]: best=(score,row)
            if row["pair_coverage_pass"]:
                selected=(a,b,arrays,row); break
        if selected:
            a,b,arrays,row=selected
            report["selected_pair"]={"A":{"id":a["id"],"datetime":a["datetime"]},
                "B":{"id":b["id"],"datetime":b["datetime"]}}
            report["coverage_gate_pass"]=True
            for pol,(va,vb,valid,cov) in arrays.items():
                report["results"][pol]=register(va,vb,valid,cov,pol)
            report["final_coregistration_gate_pass"]=all(x.get("gate_pass") is True for x in report["results"].values())
            report["decision"]="COVERAGE_AND_COREGISTRATION_DIAGNOSTIC_PASSED" if report["final_coregistration_gate_pass"] else "COVERAGE_PASSED_COREGISTRATION_BLOCKED"
        else:
            report["best_pair_by_minimum_polarization_coverage"]=best[1] if best else None
            report["decision"]="NO_PAIR_MEETS_95_PERCENT_COMMON_VALID_PIXELS"
    report["note"]="A coverage or tie-point pass is only a raster quality diagnostic. It does not prove radiometric consistency, a buried pipe/valve, or water leakage. No GPS candidates are produced."
    with open(OUT,"w",encoding="utf-8") as f: json.dump(report,f,ensure_ascii=False,indent=2)
    print(json.dumps({"decision":report["decision"],"scenes":len(items),
        "pairs_tested":report["compatible_pairs_tested"],"selected_pair":report["selected_pair"],
        "coverage_gate_pass":report["coverage_gate_pass"],
        "final_coregistration_gate_pass":report["final_coregistration_gate_pass"],
        "gps_candidates_enabled":False},ensure_ascii=False))
if __name__=="__main__": main()
