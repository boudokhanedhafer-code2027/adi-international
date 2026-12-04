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

BBOX = [10.755, 35.602, 10.820, 35.657]  # Expanded context for tie-point geometry; target point remains 35.629417, 10.787255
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
    """Compare independent feature detectors; never alter or export georeferenced rasters."""
    ia,ib=to_u8(va,valid),to_u8(vb,valid)
    ia=cv2.GaussianBlur(ia,(3,3),0.7); ib=cv2.GaussianBlur(ib,(3,3),0.7)
    mask=valid.astype(np.uint8)*255
    h,w=ia.shape
    methods=[]
    detectors=[]
    sift_factory=getattr(cv2,"SIFT_create",None)
    if callable(sift_factory):
        detectors.append(("SIFT",sift_factory(nfeatures=12000,contrastThreshold=0.015,edgeThreshold=10),
                          cv2.NORM_L2,0.72))
    akaze_factory=getattr(cv2,"AKAZE_create",None)
    if callable(akaze_factory):
        detectors.append(("AKAZE",akaze_factory(),cv2.NORM_HAMMING,0.80))
    orb_factory=getattr(cv2,"ORB_create",None)
    if callable(orb_factory):
        detectors.append(("ORB",orb_factory(nfeatures=16000,scaleFactor=1.2,nlevels=8,
                              edgeThreshold=15,fastThreshold=7),cv2.NORM_HAMMING,0.80))
    if not detectors:
        raise RuntimeError("No supported OpenCV feature detector is available")
    for name,detector,norm,ratio_limit in detectors:
        ka,da=detector.detectAndCompute(ia,mask)
        kb,db=detector.detectAndCompute(ib,mask)
        row={"method":name,"keypoints_A":len(ka),"keypoints_B":len(kb)}
        if da is None or db is None:
            row.update(status="BLOCKED",reason="descriptors absent",gate_pass=False)
            methods.append(row); continue
        matches=cv2.BFMatcher(norm).knnMatch(da,db,k=2)
        good=[m for pair in matches if len(pair)==2 for m,n in [pair] if m.distance<ratio_limit*n.distance]
        row["ratio_test_matches"]=len(good)
        if len(good)<12:
            row.update(status="BLOCKED",reason="fewer than 12 ratio-test matches",gate_pass=False)
            methods.append(row); continue
        src=np.float32([ka[m.queryIdx].pt for m in good]).reshape(-1,1,2)
        dst=np.float32([kb[m.trainIdx].pt for m in good]).reshape(-1,1,2)
        M,inliers=cv2.estimateAffinePartial2D(src,dst,method=cv2.RANSAC,
            ransacReprojThreshold=1.5,maxIters=20000,confidence=0.999,refineIters=50)
        if M is None or inliers is None:
            row.update(status="BLOCKED",reason="RANSAC estimation failed",gate_pass=False)
            methods.append(row); continue
        chosen=inliers.ravel().astype(bool)
        pred=cv2.transform(src,M).reshape(-1,2); actual=dst.reshape(-1,2)
        residual=np.linalg.norm(pred-actual,axis=1)[chosen]
        pts=src.reshape(-1,2)[chosen]
        cells=set((min(3,int(y/(h/4))),min(3,int(x/(w/4)))) for x,y in pts)
        count=int(chosen.sum()); inlier_ratio=count/len(good)
        rmse=float(np.sqrt(np.mean(residual**2))) if len(residual) else None
        passed=bool(count>=30 and inlier_ratio>=0.25 and rmse is not None and
                    rmse<=0.5 and len(cells)>=8)
        # Diagnostic-only sensitivity study: tighter RANSAC consensus thresholds.
        # The baseline gate above is unchanged; these runs cannot promote GPS candidates.
        sensitivity=[]
        for threshold in (1.0,0.75,0.6):
            Mt,it=cv2.estimateAffinePartial2D(src,dst,method=cv2.RANSAC,
                ransacReprojThreshold=threshold,maxIters=20000,confidence=0.999,refineIters=50)
            if Mt is None or it is None:
                sensitivity.append({"ransac_threshold_pixels":threshold,"status":"BLOCKED"})
                continue
            keep=it.ravel().astype(bool)
            pred_t=cv2.transform(src,Mt).reshape(-1,2)
            res_t=np.linalg.norm(pred_t-actual,axis=1)[keep]
            pts_t=src.reshape(-1,2)[keep]
            cells_t=set((min(3,int(y/(h/4))),min(3,int(x/(w/4)))) for x,y in pts_t)
            n_t=int(keep.sum()); ratio_t=n_t/len(good)
            rmse_t=float(np.sqrt(np.mean(res_t**2))) if len(res_t) else None
            strict_pass=bool(n_t>=30 and ratio_t>=0.25 and rmse_t is not None and
                             rmse_t<=0.5 and len(cells_t)>=8)
            sensitivity.append({"ransac_threshold_pixels":threshold,"status":"MEASURED",
                "inliers":n_t,"inlier_ratio":round(ratio_t,5),
                "rmse_pixels":round(rmse_t,5) if rmse_t is not None else None,
                "median_residual_pixels":round(float(np.median(res_t)),5) if len(res_t) else None,
                "p90_residual_pixels":round(float(np.percentile(res_t,90)),5) if len(res_t) else None,
                "p95_residual_pixels":round(float(np.percentile(res_t,95)),5) if len(res_t) else None,
                "max_residual_pixels":round(float(np.max(res_t)),5) if len(res_t) else None,
                "spatial_grid_4x4_cells_with_inliers":len(cells_t),
                "strict_sensitivity_gate_pass":strict_pass})
        # Independent spatial holdout: train on one checkerboard of 4x4 cells,
        # score on the complementary cells; repeat with the roles reversed.
        # Validation residuals include ALL held-out ratio-test matches, not only
        # RANSAC inliers, so the score cannot be improved by evaluating training points.
        holdout_folds=[]
        src_xy=src.reshape(-1,2); dst_xy=dst.reshape(-1,2)
        cell_x=np.minimum(3,(src_xy[:,0]/(w/4)).astype(int))
        cell_y=np.minimum(3,(src_xy[:,1]/(h/4)).astype(int))
        parity=(cell_x+cell_y)%2
        for fold in (0,1):
            train=parity==fold; test=~train
            fold_row={"training_matches":int(train.sum()),"validation_matches":int(test.sum())}
            if int(train.sum())<12 or int(test.sum())<30:
                fold_row.update(status="BLOCKED",reason="insufficient spatially held-out matches",gate_pass=False)
                holdout_folds.append(fold_row); continue
            cv2.setRNGSeed(8130+fold)
            Mh,ih=cv2.estimateAffinePartial2D(src[train],dst[train],method=cv2.RANSAC,
                ransacReprojThreshold=0.75,maxIters=20000,confidence=0.999,refineIters=50)
            if Mh is None:
                fold_row.update(status="BLOCKED",reason="holdout training transform failed",gate_pass=False)
                holdout_folds.append(fold_row); continue
            pred_h=cv2.transform(src[test],Mh).reshape(-1,2)
            actual_h=dst_xy[test]
            residual_h=np.linalg.norm(pred_h-actual_h,axis=1)
            inlier_h=residual_h<=0.5
            val_ratio=float(inlier_h.mean())
            val_rmse=float(np.sqrt(np.mean(residual_h**2)))
            val_cells=set((int(y),int(x)) for x,y in zip(cell_x[test][inlier_h],cell_y[test][inlier_h]))
            holdout_pass=bool(int(test.sum())>=30 and val_ratio>=0.25 and
                val_rmse<=0.5 and len(val_cells)>=4)
            fold_row.update(status="MEASURED",validation_inliers=int(inlier_h.sum()),
                validation_inlier_ratio=round(val_ratio,5),
                validation_rmse_all_matches_pixels=round(val_rmse,5),
                validation_p95_all_matches_pixels=round(float(np.percentile(residual_h,95)),5),
                validation_spatial_cells_with_inliers=len(val_cells),gate_pass=holdout_pass)
            holdout_folds.append(fold_row)
        row["spatial_holdout_validation"]={
            "method":"two-fold 4x4 checkerboard spatial holdout; fit and score on disjoint cells",
            "ransac_threshold_pixels":0.75,"folds":holdout_folds,
            "gate_pass":bool(len(holdout_folds)==2 and all(x.get("gate_pass") is True for x in holdout_folds)),
            "note":"Validation RMSE includes every held-out ratio-test match, including mismatches; this is an independent generalization check, not a leak detector."}
        row.update(ransac_sensitivity=sensitivity)
        row.update(status="MEASURED",inliers=count,inlier_ratio=round(inlier_ratio,5),
            rmse_pixels=round(rmse,5) if rmse is not None else None,
            median_residual_pixels=round(float(np.median(residual)),5) if len(residual) else None,
            translation_pixels_B_to_A=[round(float(M[0,2]),5),round(float(M[1,2]),5)],
            rotation_degrees=round(math.degrees(math.atan2(M[1,0],M[0,0])),5),
            spatial_grid_4x4_cells_with_inliers=len(cells),gate_pass=passed)
        methods.append(row)
    # ECC and phase correlation are independent corroborative diagnostics only;
    # they can never promote a pair through the geometric tie-point gate.
    ecc={}
    try:
        a=ia.astype(np.float32)/255.0; b=ib.astype(np.float32)/255.0
        warp=np.eye(2,3,dtype=np.float32)
        criteria=(cv2.TERM_CRITERIA_EPS|cv2.TERM_CRITERIA_COUNT,300,1e-7)
        score,warp=cv2.findTransformECC(a,b,warp,cv2.MOTION_AFFINE,criteria,mask,5)
        ecc={"correlation":round(float(score),6),"warp_matrix":warp.tolist(),
             "status":"MEASURED","corroborative_only":True}
    except cv2.error as exc:
        ecc={"status":"BLOCKED","reason":str(exc).splitlines()[0],"corroborative_only":True}
    phase={}
    try:
        gx1=cv2.Sobel(ia,cv2.CV_32F,1,0,ksize=3); gy1=cv2.Sobel(ia,cv2.CV_32F,0,1,ksize=3)
        gx2=cv2.Sobel(ib,cv2.CV_32F,1,0,ksize=3); gy2=cv2.Sobel(ib,cv2.CV_32F,0,1,ksize=3)
        g1=cv2.magnitude(gx1,gy1); g2=cv2.magnitude(gx2,gy2)
        shift,response=cv2.phaseCorrelate(g1,g2)
        phase={"shift_pixels": [round(float(shift[0]),5),round(float(shift[1]),5)],
               "response":round(float(response),6),"status":"MEASURED","corroborative_only":True}
    except cv2.error as exc:
        phase={"status":"BLOCKED","reason":str(exc).splitlines()[0],"corroborative_only":True}
    measured=[x for x in methods if x.get("status")=="MEASURED"]
    passing=[x for x in measured if x.get("gate_pass")]
    return {"polarization":pol,"coverage":coverage,
        "method":"SIFT/AKAZE/ORB feature comparison + RANSAC; ECC and phase-correlation corroboration",
        "methods":methods,"ecc":ecc,"phase_correlation":phase,
        "gate_pass":bool(passing),
        "best_method":max(passing or measured,key=lambda x:(x.get("inliers",0),-x.get("rmse_pixels",999)))["method"] if (passing or measured) else None,
        "interpretation":"Feature matching is a geometric diagnostic only. ECC and phase correlation are corroborative and cannot independently pass the gate."}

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
    report={"version":"V8.13-Tunisia-expanded-context-registration","area":"Tunisia supplied point 35.629417, 10.787255",
        "bbox_epsg4326":BBOX,"registration_context":"Expanded surrounding context for geometric tie points; target remains 35.629417, 10.787255 and any later local review must be a separate 40 m crop.","period":{"start":START,"end":END},"minimum_common_valid_fraction":MIN_COMMON,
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
                row["registration"]={}
                for pol,(va,vb,valid,cov) in arrays.items():
                    row["registration"][pol]=register(va,vb,valid,cov,pol)
                row["final_coregistration_gate_pass"]=all(
                    row["registration"][p].get("gate_pass") is True for p in ("vv","vh"))
                score=(int(row["final_coregistration_gate_pass"]),
                       sum(max((m.get("inliers",0) for m in row["registration"][p]["methods"]),default=0)
                           for p in ("vv","vh")))
                if selected is None or score>selected[4]:
                    selected=(a,b,arrays,row,score)
        if selected:
            a,b,arrays,row,_score=selected
            report["selected_pair"]={"A":{"id":a["id"],"datetime":a["datetime"]},
                "B":{"id":b["id"],"datetime":b["datetime"]}}
            report["coverage_gate_pass"]=True
            report["results"]=row["registration"]
            report["coverage_passing_pairs"]=[
                {"A":x["A"],"B":x["B"],"registration":x.get("registration",{}),
                 "final_coregistration_gate_pass":x.get("final_coregistration_gate_pass",False)}
                for x in report["tested_pairs"] if x.get("pair_coverage_pass")]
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
