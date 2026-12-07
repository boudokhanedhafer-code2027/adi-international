#!/usr/bin/env python3
"""V8.13 VV/VH spatial holdout outlier audit; image-only diagnostic, not GCP validation."""
import json, os, sys
import cv2
import numpy as np
import requests, rasterio
from rasterio.warp import transform_bounds, reproject, Resampling
from rasterio.windows import from_bounds, Window

BASE = "https://planetarycomputer.microsoft.com/api/sas/v1"
STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
BBOX = [-4.10, 5.37, -3.95, 5.50]
PAIR = [
 "S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A_rtc",
 "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_rtc"
]
GRID = 4
OUT = "v813-vv-vh-outlier-audit.json"

def sign(href):
    r=requests.get(BASE+"/sign",params={"href":href},timeout=45); r.raise_for_status()
    u=r.json().get("href")
    if not u: raise RuntimeError("SAS signer returned no href")
    return u

def robust_u8(a, valid):
    x=a[valid]; lo,hi=np.percentile(x,[2,98])
    if hi<=lo: raise RuntimeError("Insufficient image contrast")
    return np.clip((a-lo)*255/(hi-lo),0,255).astype("uint8")

def audit(pol, scenes):
    hrefs=[sign(s["assets"][pol]["href"]) for s in scenes]
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
      with rasterio.open(hrefs[0]) as a, rasterio.open(hrefs[1]) as b:
        if a.crs != b.crs: raise RuntimeError(pol+": CRS mismatch")
        bounds=transform_bounds("EPSG:4326",a.crs,*BBOX,densify_pts=21)
        left=max(a.bounds.left,b.bounds.left,bounds[0]); bottom=max(a.bounds.bottom,b.bounds.bottom,bounds[1])
        right=min(a.bounds.right,b.bounds.right,bounds[2]); top=min(a.bounds.top,b.bounds.top,bounds[3])
        w=from_bounds(left,bottom,right,top,transform=a.transform).round_offsets().round_lengths()
        co=max(0,int(w.col_off)); ro=max(0,int(w.row_off))
        w=Window(co,ro,min(a.width-co,int(w.width)),min(a.height-ro,int(w.height)))
        if w.width<64 or w.height<64: raise RuntimeError(pol+": common window too small")
        aa=a.read(1,window=w,masked=True).astype("float32").filled(np.nan)
        bb=np.full((int(w.height),int(w.width)),np.nan,dtype="float32")
        tr=rasterio.windows.transform(w,a.transform)
        reproject(source=rasterio.band(b,1),destination=bb,src_transform=b.transform,src_crs=b.crs,
          src_nodata=b.nodata,dst_transform=tr,dst_crs=a.crs,dst_nodata=np.nan,resampling=Resampling.bilinear)
        valid=np.isfinite(aa)&np.isfinite(bb)&(aa>0)&(bb>0)
        if valid.sum()<5000: raise RuntimeError(pol+": too few valid pixels")
        ia=robust_u8(aa,valid); ib=robust_u8(bb,valid)
        orb=cv2.ORB_create(nfeatures=16000,scaleFactor=1.2,nlevels=8,edgeThreshold=19,fastThreshold=8)
        kpa,da=orb.detectAndCompute(ia,None); kpb,db=orb.detectAndCompute(ib,None)
        if da is None or db is None: raise RuntimeError(pol+": missing descriptors")
        knn=cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(da,db,k=2)
        good=[m for pair in knn if len(pair)==2 for m,n in [pair] if m.distance<0.72*n.distance]
        if len(good)<30: raise RuntimeError(pol+": too few matches")
        src=np.float32([kpa[m.queryIdx].pt for m in good])
        dst=np.float32([kpb[m.trainIdx].pt for m in good])
        gx=np.minimum(GRID-1,(src[:,0]/ia.shape[1]*GRID).astype(int))
        gy=np.minimum(GRID-1,(src[:,1]/ia.shape[0]*GRID).astype(int))
        test=((gx+2*gy)%4)==0; train=~test
        M,mask=cv2.estimateAffinePartial2D(src[train].reshape(-1,1,2),dst[train].reshape(-1,1,2),
          method=cv2.RANSAC,ransacReprojThreshold=2.5,maxIters=15000,confidence=0.995,refineIters=20)
        if M is None: raise RuntimeError(pol+": training transform failed")
        pred=cv2.transform(src[test].reshape(-1,1,2),M).reshape(-1,2)
        residual=np.linalg.norm(pred-dst[test],axis=1)
        src_t=src[test]; dst_t=dst[test]; gx_t=gx[test]; gy_t=gy[test]
        order=np.argsort(residual)[::-1]
        outliers=[]
        for j in order[:25]:
            outliers.append({
              "residual_px":float(residual[j]),
              "source_xy_px":[float(v) for v in src_t[j]],
              "target_xy_px":[float(v) for v in dst_t[j]],
              "predicted_target_xy_px":[float(v) for v in pred[j]],
              "residual_vector_xy_px":[float(v) for v in (dst_t[j]-pred[j])],
              "source_grid_cell_row_col":[int(gy_t[j]),int(gx_t[j])]
            })
        thresholds={}
        for t in (0.5,1,2,5,10,20,50,100):
            thresholds[str(t)]={"count":int(np.sum(residual>t)),"fraction":float(np.mean(residual>t))}
        cell_counts={}
        for rr,cc in zip(gy_t,gx_t):
            key=f"R{int(rr)+1}C{int(cc)+1}"; cell_counts[key]=cell_counts.get(key,0)+1
        return {
          "matches_total":int(len(good)),"training_matches":int(train.sum()),"heldout_matches":int(test.sum()),
          "residual_median_px":float(np.median(residual)),
          "residual_p90_px":float(np.percentile(residual,90)),
          "residual_p95_px":float(np.percentile(residual,95)),
          "residual_p99_px":float(np.percentile(residual,99)),
          "residual_max_px":float(np.max(residual)),
          "threshold_exceedance":thresholds,
          "heldout_count_by_source_cell":cell_counts,
          "largest_25_residuals":outliers,
          "interpretation":"Image-feature correspondences only; pixel coordinates are local to the cropped image window, not surveyed ground coordinates."
        }

def main():
    r=requests.post(STAC,json={"collections":["sentinel-1-rtc"],"bbox":BBOX,
      "datetime":"2026-09-01T00:00:00Z/2026-12-01T23:59:59Z","limit":100},timeout=90)
    r.raise_for_status()
    items={f["id"]:f for f in r.json().get("features",[])}
    if any(i not in items for i in PAIR): raise RuntimeError("Selected A/B STAC item missing")
    scenes=[items[i] for i in PAIR]
    out={"version":"V8.13-vv-vh-outlier-audit","pair_ids":PAIR,"status":"BLOCKED",
         "polarizations":{},"gps_candidates_enabled":False,"leak_diagnosis_enabled":False}
    for pol in ("vv","vh"): out["polarizations"][pol]=audit(pol,scenes)
    out["status"]="OUTLIER_DIAGNOSTICS_COMPLETED_REVIEW_REQUIRED"
    out["decision"]="No geometric certification or GPS candidates. Investigate high residual correspondences and obtain independently surveyed GCPs."
    with open(OUT,"w") as f: json.dump(out,f,indent=2)
    print(json.dumps(out,indent=2))

if __name__=="__main__":
    try: main()
    except Exception as e:
        payload={"version":"V8.13-vv-vh-outlier-audit","status":"BLOCKED","blocker":str(e),
                 "gps_candidates_enabled":False,"leak_diagnosis_enabled":False}
        with open(OUT,"w") as f: json.dump(payload,f,indent=2)
        print(json.dumps(payload,indent=2)); sys.exit(2)
