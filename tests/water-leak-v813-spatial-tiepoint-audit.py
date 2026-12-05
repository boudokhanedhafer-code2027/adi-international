#!/usr/bin/env python3
"""Spatial distribution audit for V8.13 ORB/RANSAC tie points. No GPS/leak output."""
import json, sys
import cv2
import numpy as np
import requests
import rasterio
from rasterio.warp import transform_bounds, reproject, Resampling
from rasterio.windows import from_bounds, Window

BASE="https://planetarycomputer.microsoft.com/api/sas/v1"
STAC="https://planetarycomputer.microsoft.com/api/stac/v1/search"
BBOX=[-4.10,5.37,-3.95,5.50]
PAIR=[
"S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A_rtc",
"S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_rtc"]
GRID=4
out={"version":"V8.13-spatial-tiepoint-audit","pair_ids":PAIR,"grid_cells_per_axis":GRID,
     "status":"BLOCKED","polarizations":{},"gps_candidates_enabled":False,"leak_diagnosis_enabled":False}

def sign(href):
    r=requests.get(BASE+"/sign",params={"href":href},timeout=45); r.raise_for_status()
    u=r.json().get("href")
    if not u: raise RuntimeError("SAS signer returned no href")
    return u

def robust_u8(a, valid):
    x=a[valid]; lo,hi=np.percentile(x,[2,98])
    if hi<=lo: raise RuntimeError("Image has no useful contrast")
    return np.clip((a-lo)*255/(hi-lo),0,255).astype("uint8")

def main():
    r=requests.post(STAC,json={"collections":["sentinel-1-rtc"],"bbox":BBOX,
      "datetime":"2026-09-01T00:00:00Z/2026-12-01T23:59:59Z","limit":100},timeout=90)
    r.raise_for_status()
    items={f["id"]:f for f in r.json().get("features",[])}
    if any(i not in items for i in PAIR): raise RuntimeError("Selected A/B STAC item missing")
    scenes=[items[i] for i in PAIR]
    for pol in ("vv","vh"):
      hrefs=[sign(s["assets"][pol]["href"]) for s in scenes]
      with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",GDAL_HTTP_MAX_RETRY="2",GDAL_HTTP_RETRY_DELAY="1"):
       with rasterio.open(hrefs[0]) as a, rasterio.open(hrefs[1]) as b:
        if a.crs!=b.crs: raise RuntimeError(pol+": CRS mismatch")
        bounds=transform_bounds("EPSG:4326",a.crs,*BBOX,densify_pts=21)
        left=max(a.bounds.left,b.bounds.left,bounds[0]); bottom=max(a.bounds.bottom,b.bounds.bottom,bounds[1])
        right=min(a.bounds.right,b.bounds.right,bounds[2]); top=min(a.bounds.top,b.bounds.top,bounds[3])
        w=from_bounds(left,bottom,right,top,transform=a.transform).round_offsets().round_lengths()
        co=max(0,int(w.col_off)); ro=max(0,int(w.row_off))
        w=Window(co,ro,min(a.width-co,int(w.width)),min(a.height-ro,int(w.height)))
        if w.width<64 or w.height<64: raise RuntimeError(pol+": insufficient common window")
        aa=a.read(1,window=w,masked=True).astype("float32").filled(np.nan)
        bb=np.full((int(w.height),int(w.width)),np.nan,dtype="float32")
        tr=rasterio.windows.transform(w,a.transform)
        reproject(source=rasterio.band(b,1),destination=bb,src_transform=b.transform,src_crs=b.crs,
          src_nodata=b.nodata,dst_transform=tr,dst_crs=a.crs,dst_nodata=np.nan,resampling=Resampling.bilinear)
        valid=np.isfinite(aa)&np.isfinite(bb)&(aa>0)&(bb>0)
        if valid.sum()<5000: raise RuntimeError(pol+": too few paired valid pixels")
        ia=robust_u8(aa,valid); ib=robust_u8(bb,valid)
        orb=cv2.ORB_create(nfeatures=12000,scaleFactor=1.2,nlevels=8,edgeThreshold=19,fastThreshold=8)
        kpa,da=orb.detectAndCompute(ia,None); kpb,db=orb.detectAndCompute(ib,None)
        if da is None or db is None: raise RuntimeError(pol+": insufficient ORB descriptors")
        matches=cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(da,db,k=2)
        good=[m for pair in matches if len(pair)==2 for m,n in [pair] if m.distance<0.72*n.distance]
        if len(good)<8: raise RuntimeError(pol+": fewer than 8 ratio-test matches")
        src=np.float32([kpa[m.queryIdx].pt for m in good]).reshape(-1,1,2)
        dst=np.float32([kpb[m.trainIdx].pt for m in good]).reshape(-1,1,2)
        M,mask=cv2.estimateAffinePartial2D(src,dst,method=cv2.RANSAC,ransacReprojThreshold=2.5,
             maxIters=10000,confidence=0.995,refineIters=20)
        if M is None or mask is None: raise RuntimeError(pol+": affine RANSAC failed")
        inl=mask.ravel().astype(bool); s=src.reshape(-1,2)[inl]; d=dst.reshape(-1,2)[inl]
        pred=cv2.transform(src,M).reshape(-1,2)[inl]; residual_vec=pred-d
        residual=np.linalg.norm(residual_vec,axis=1)
        cells=[]
        for gy in range(GRID):
          for gx in range(GRID):
            x0=gx*ia.shape[1]/GRID; x1=(gx+1)*ia.shape[1]/GRID
            y0=gy*ia.shape[0]/GRID; y1=(gy+1)*ia.shape[0]/GRID
            sel=(s[:,0]>=x0)&(s[:,0]<x1)&(s[:,1]>=y0)&(s[:,1]<y1)
            vals=residual[sel]
            cells.append({"row":gy,"col":gx,"inliers":int(sel.sum()),
              "median_residual_px":float(np.median(vals)) if len(vals) else None,
              "p95_residual_px":float(np.percentile(vals,95)) if len(vals) else None})
        occupied=sum(c["inliers"]>0 for c in cells)
        quadrant_counts=[]
        for qname,sel in [
          ("top_left",(s[:,0]<ia.shape[1]/2)&(s[:,1]<ia.shape[0]/2)),
          ("top_right",(s[:,0]>=ia.shape[1]/2)&(s[:,1]<ia.shape[0]/2)),
          ("bottom_left",(s[:,0]<ia.shape[1]/2)&(s[:,1]>=ia.shape[0]/2)),
          ("bottom_right",(s[:,0]>=ia.shape[1]/2)&(s[:,1]>=ia.shape[0]/2))]:
          quadrant_counts.append({"quadrant":qname,"inliers":int(sel.sum())})
        out["polarizations"][pol]={
          "keypoints_A":len(kpa),"keypoints_B":len(kpb),"ratio_test_matches":len(good),
          "ransac_inliers":int(inl.sum()),"inlier_fraction":float(inl.mean()),
          "median_residual_px":float(np.median(residual)),"p95_residual_px":float(np.percentile(residual,95)),
          "residual_vector_median_dx_px":float(np.median(residual_vec[:,0])),
          "residual_vector_median_dy_px":float(np.median(residual_vec[:,1])),
          "grid_occupied_cells":occupied,"grid_total_cells":GRID*GRID,
          "grid_coverage_fraction":float(occupied/(GRID*GRID)),
          "quadrants":quadrant_counts,"grid_cells":cells,
          "interpretation":"Image-feature spatial coverage only; not independent ground control or certified co-registration."}
        print(pol.upper(),json.dumps(out["polarizations"][pol]))
    out["status"]="SPATIAL_AUDIT_COMPLETED_REVIEW_REQUIRED"
    out["interpretation"]=("Spatial distribution of ORB/RANSAC inliers and residuals is diagnostic only. "
      "It cannot certify physical/sub-pixel co-registration without independent surveyed control. "
      "No GPS candidates or leak diagnosis were produced.")
    with open("v813-spatial-tiepoint-report.json","w") as f: json.dump(out,f,indent=2)
    print("FINAL",json.dumps(out))
if __name__=="__main__":
 try: main()
 except Exception as e:
  out["blocker"]=str(e)
  with open("v813-spatial-tiepoint-report.json","w") as f: json.dump(out,f,indent=2)
  print("BLOCKED",str(e)); sys.exit(2)
