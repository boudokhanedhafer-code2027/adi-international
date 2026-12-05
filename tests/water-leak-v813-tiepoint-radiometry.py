#!/usr/bin/env python3
"""V8.13 tie-point and radiometric metadata diagnostics. No GPS/leak output."""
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
out={"version":"V8.13-tiepoint-radiometry-diagnostic","pair_ids":PAIR,
     "status":"BLOCKED","tie_points":{},"radiometry":{},
     "gps_candidates_enabled":False,"leak_diagnosis_enabled":False}

def sign(href):
    r=requests.get(BASE+"/sign",params={"href":href},timeout=45); r.raise_for_status()
    u=r.json().get("href")
    if not u: raise RuntimeError("SAS signer returned no href")
    return u

def robust_u8(a, valid):
    x=a[valid]
    lo,hi=np.percentile(x,[2,98])
    if hi<=lo: raise RuntimeError("Image has no useful contrast")
    return np.clip((a-lo)*255/(hi-lo),0,255).astype("uint8")

def main():
    r=requests.post(STAC,json={"collections":["sentinel-1-rtc"],"bbox":BBOX,
      "datetime":"2026-09-01T00:00:00Z/2026-12-01T23:59:59Z","limit":100},timeout=90)
    r.raise_for_status()
    items={f["id"]:f for f in r.json().get("features",[])}
    if any(i not in items for i in PAIR): raise RuntimeError("Selected A/B STAC item missing")
    scenes=[items[i] for i in PAIR]
    out["stac_properties"]=[{k:v for k,v in s.get("properties",{}).items()
      if any(t in k.lower() for t in ("platform","orbit","sar","processing","product","instrument","datetime"))}
      for s in scenes]
    out["radiometry"]["stac_metadata"]=[]
    for s in scenes:
      out["radiometry"]["stac_metadata"].append({
        "id":s["id"],"assets":{p:{k:v for k,v in s["assets"][p].items()
          if k in ("title","type","roles","raster:bands","eo:bands","href")}
          for p in ("vv","vh") if p in s.get("assets",{})}})
    for pol in ("vv","vh"):
      hrefs=[sign(s["assets"][pol]["href"]) for s in scenes]
      with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                        GDAL_HTTP_MAX_RETRY="2",GDAL_HTTP_RETRY_DELAY="1"):
       with rasterio.open(hrefs[0]) as a, rasterio.open(hrefs[1]) as b:
        if a.crs!=b.crs: raise RuntimeError(pol+": CRS mismatch")
        bounds=transform_bounds("EPSG:4326",a.crs,*BBOX,densify_pts=21)
        left=max(a.bounds.left,b.bounds.left,bounds[0]); bottom=max(a.bounds.bottom,b.bounds.bottom,bounds[1])
        right=min(a.bounds.right,b.bounds.right,bounds[2]); top=min(a.bounds.top,b.bounds.top,bounds[3])
        w=from_bounds(left,bottom,right,top,transform=a.transform).round_offsets().round_lengths()
        w=Window(max(0,w.col_off),max(0,w.row_off),min(a.width-max(0,w.col_off),w.width),min(a.height-max(0,w.row_off),w.height))
        if w.width<64 or w.height<64: raise RuntimeError(pol+": insufficient common window")
        aa=a.read(1,window=w,masked=True).astype("float32")
        bb=np.full((int(w.height),int(w.width)),np.nan,dtype="float32")
        tr=rasterio.windows.transform(w,a.transform)
        reproject(source=rasterio.band(b,1),destination=bb,src_transform=b.transform,
          src_crs=b.crs,src_nodata=b.nodata,dst_transform=tr,dst_crs=a.crs,
          dst_nodata=np.nan,resampling=Resampling.bilinear)
        av=aa.filled(np.nan); valid=np.isfinite(av)&np.isfinite(bb)
        if valid.sum()<5000: raise RuntimeError(pol+": too few paired valid pixels")
        # Metadata audit: preserve source scale/offset/units and tags, never assume calibrated units.
        out["radiometry"][pol]={
          "A":{"dtype":a.dtypes[0],"nodata":a.nodata,"scales":list(a.scales),"offsets":list(a.offsets),
               "units":list(a.units) if a.units else None,"tags":a.tags(1)},
          "B":{"dtype":b.dtypes[0],"nodata":b.nodata,"scales":list(b.scales),"offsets":list(b.offsets),
               "units":list(b.units) if b.units else None,"tags":b.tags(1)},
          "paired_pixels":int(valid.sum()),
          "metadata_calibration_complete":bool(a.units and b.units and a.scales and b.scales and
            a.offsets and b.offsets and a.units[0] and b.units[0])}
        # Feature matching after geospatial grid harmonization. Diagnostic only, not sub-pixel proof.
        ia=robust_u8(av,valid); ib=robust_u8(bb,valid)
        orb=cv2.ORB_create(nfeatures=12000,scaleFactor=1.2,nlevels=8,edgeThreshold=19,fastThreshold=8)
        kpa,da=orb.detectAndCompute(ia,None); kpb,db=orb.detectAndCompute(ib,None)
        if da is None or db is None: raise RuntimeError(pol+": ORB found insufficient descriptors")
        pairs=cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(da,db,k=2)
        good=[m for pair in pairs if len(pair)==2 for m,n in [pair] if m.distance<0.72*n.distance]
        entry={"keypoints_A":len(kpa),"keypoints_B":len(kpb),"ratio_test_matches":len(good)}
        if len(good)>=8:
          src=np.float32([kpa[m.queryIdx].pt for m in good]).reshape(-1,1,2)
          dst=np.float32([kpb[m.trainIdx].pt for m in good]).reshape(-1,1,2)
          M,mask=cv2.estimateAffinePartial2D(src,dst,method=cv2.RANSAC,
             ransacReprojThreshold=2.5,maxIters=10000,confidence=0.995,refineIters=20)
          if M is not None and mask is not None:
            inl=mask.ravel().astype(bool); pred=cv2.transform(src,M).reshape(-1,2)
            residual=np.linalg.norm(pred-dst.reshape(-1,2),axis=1)[inl]
            entry.update({"ransac_inliers":int(inl.sum()),"inlier_fraction":float(inl.mean()),
              "median_residual_pixels":float(np.median(residual)) if len(residual) else None,
              "p95_residual_pixels":float(np.percentile(residual,95)) if len(residual) else None,
              "estimated_translation_pixels":[float(M[0,2]),float(M[1,2])],
              "estimated_rotation_degrees":float(np.degrees(np.arctan2(M[1,0],M[0,0]))),
              "estimated_scale":float(np.hypot(M[0,0],M[1,0]))})
        entry["status"]="TIEPOINT_DIAGNOSTIC_REVIEW_REQUIRED"
        out["tie_points"][pol]=entry
        print(pol.upper(),json.dumps(entry))
    out["status"]="DIAGNOSTICS_COMPLETED_REVIEW_REQUIRED"
    out["interpretation"]=("ORB/RANSAC results are image-feature diagnostics, not surveyed ground control or proof of sub-pixel co-registration. "
      "Radiometric fields are metadata only; missing units/scales/offsets mean calibrated physical values are not certified. "
      "No GPS candidates or leak diagnosis were produced.")
    with open("v813-tiepoint-radiometry-report.json","w") as f: json.dump(out,f,indent=2)
    print("FINAL",json.dumps(out))
if __name__=="__main__":
 try: main()
 except Exception as e:
  out["blocker"]=str(e)
  with open("v813-tiepoint-radiometry-report.json","w") as f: json.dump(out,f,indent=2)
  print("BLOCKED",str(e)); sys.exit(2)
