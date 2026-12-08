#!/usr/bin/env python3
"""ADI WATER LEAK FINDER V8.13: Sentinel-1 RTC geometric QA only.

This diagnostic does not detect leaks, identify buried infrastructure, generate
GPS candidates, publish data, or modify ADI INTERNATIONAL.
A passed tie-point test is not radiometric calibration or proof of a leak.
"""
from __future__ import annotations
import json, math, os, sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import cv2
import numpy as np
import rasterio
import requests
from affine import Affine
from rasterio.warp import transform_bounds
from rasterio.windows import Window, from_bounds
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

AREA = "Abobo pilot, Abidjan, Côte d’Ivoire"
BBOX = [-4.10, 5.37, -3.95, 5.50]
STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
SAS = "https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel-1-rtc"
COLLECTION = "sentinel-1-rtc"
DATE_RANGE = "2026-11-01T00:00:00Z/2026-12-01T23:59:59Z"
A_ID = "S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A_rtc"
B_ID = "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_rtc"
OUT = Path(os.environ.get("ADI_REPORT_PATH", "v813-coregistration-report.json"))
MIN_VALID = 0.95
MIN_MATCHES, MIN_INLIERS, MIN_CELLS = 12, 30, 8
MAX_RMSE, MAX_P95 = 0.50, 1.00
SESSION = requests.Session()
SESSION.mount("https://", HTTPAdapter(max_retries=Retry(
    total=5, connect=5, read=3, status=5, backoff_factor=1.5,
    status_forcelist=(429, 500, 502, 503, 504),
    allowed_methods=frozenset(("GET", "POST")),
    respect_retry_after_header=True)))

def stac_items():
    r = SESSION.post(STAC, json={"collections":[COLLECTION], "bbox":BBOX,
        "datetime":DATE_RANGE, "limit":100}, timeout=(20,90))
    r.raise_for_status()
    found = {x.get("id"):x for x in r.json().get("features",[])}
    missing = [x for x in (A_ID,B_ID) if x not in found]
    if missing:
        raise RuntimeError("Acquisition(s) absente(s) du STAC: "+", ".join(missing))
    return found[A_ID], found[B_ID]

def metadata(item):
    p=item.get("properties",{})
    return {"id":item.get("id"), "datetime":p.get("datetime"),
        "platform":p.get("platform"), "instrument_mode":p.get("sar:instrument_mode"),
        "orbit_state":p.get("sat:orbit_state"),
        "relative_orbit":p.get("sat:relative_orbit"),
        "polarizations":sorted(p.get("sar:polarizations") or [])}

def validate_metadata(a,b):
    ma,mb=metadata(a),metadata(b)
    fields=("platform","instrument_mode","orbit_state","relative_orbit","polarizations")
    missing=[k for k in fields if ma[k] in (None,[]) or mb[k] in (None,[])]
    mismatch=[k for k in fields if ma[k] not in (None,[]) and mb[k] not in (None,[]) and ma[k]!=mb[k]]
    return {"status":"PASSED" if not missing and not mismatch else "BLOCKED",
        "gate_pass":not missing and not mismatch,"missing_fields":missing,
        "mismatched_fields":mismatch,"scene_A":ma,"scene_B":mb,
        "note":"Compatibility metadata only; not proof of calibration or co-registration."}

def sas_token(item):
    endpoints=[("collection",SAS)]
    href=item.get("assets",{}).get("vv",{}).get("href")
    if href:
        u=urlparse(href); parts=[x for x in u.path.split("/") if x]
        if (u.hostname or "").endswith(".blob.core.windows.net") and len(parts)>=2:
            account=(u.hostname or "").split(".",1)[0]
            endpoints.append(("container",f"https://planetarycomputer.microsoft.com/api/sas/v1/token/{account}/{parts[0]}"))
    attempts=[]
    for label,url in endpoints:
        try:
            r=SESSION.get(url,timeout=(15,45)); r.raise_for_status()
            token=r.json().get("token")
            if token: return token,{"method":label,"attempts":attempts+[{"method":label,"http_status":r.status_code}]}
            attempts.append({"method":label,"error":"Réponse sans token"})
        except (requests.RequestException,ValueError,AttributeError) as e:
            attempts.append({"method":label,"error_type":type(e).__name__,"error":str(e)[:400]})
    raise requests.RequestException("Jeton SAS indisponible: "+json.dumps(attempts,ensure_ascii=False))

def signed_href(href,token):
    clean=href.split("?",1)[0]
    return clean+"?"+token.lstrip("?&") if ".blob.core.windows.net/" in clean else href

def grid_offset(ta:Affine,tb:Affine):
    mapping=(~ta)*tb
    if any(abs(x-y)>1e-7 for x,y in zip((mapping.a,mapping.b,mapping.d,mapping.e),(1,0,0,1))):
        raise RuntimeError("Grilles natives différentes (résolution/orientation); aucun rééchantillonnage.")
    dc,dr=mapping.c,mapping.f
    if abs(dc-round(dc))>1e-6 or abs(dr-round(dr))>1e-6:
        raise RuntimeError(f"Décalage fractionnaire des grilles: col={dc:.7f}, row={dr:.7f}")
    return int(round(dc)),int(round(dr))

def read_pair(a,b,token,pol):
    aa=a.get("assets",{}); ab=b.get("assets",{})
    if pol not in aa or pol not in ab: raise RuntimeError(f"Asset {pol} absent")
    ha,hb=signed_href(aa[pol]["href"],token),signed_href(ab[pol]["href"],token)
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
        GDAL_HTTP_MAX_RETRY="3",GDAL_HTTP_RETRY_DELAY="1",
        CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.tiff"):
      with rasterio.open(ha) as da, rasterio.open(hb) as db:
        if da.crs is None or db.crs is None or da.crs!=db.crs:
            raise RuntimeError("CRS absent ou différent")
        dc,dr=grid_offset(da.transform,db.transform)
        bounds=transform_bounds("EPSG:4326",da.crs,*BBOX,densify_pts=21)
        w=from_bounds(*bounds,transform=da.transform)
        ac0=max(0,math.floor(w.col_off)); ar0=max(0,math.floor(w.row_off))
        ac1=min(da.width,math.ceil(w.col_off+w.width)); ar1=min(da.height,math.ceil(w.row_off+w.height))
        c0=max(ac0,0,dc); r0=max(ar0,0,dr)
        c1=min(ac1,da.width,dc+db.width); r1=min(ar1,da.height,dr+db.height)
        width,height=c1-c0,r1-r0
        if width<64 or height<64: raise RuntimeError(f"Intersection commune trop petite: {width}x{height}")
        wa,wb=Window(c0,r0,width,height),Window(c0-dc,r0-dr,width,height)
        ma,mb=da.read(1,window=wa,masked=True),db.read(1,window=wb,masked=True)
        sa=float(da.scales[0]) if da.scales else 1.0
        sb=float(db.scales[0]) if db.scales else 1.0
        oa=float(da.offsets[0]) if da.offsets else 0.0
        ob=float(db.offsets[0]) if db.offsets else 0.0
        va=np.asarray(ma.filled(np.nan),np.float32)*sa+oa
        vb=np.asarray(mb.filled(np.nan),np.float32)*sb+ob
        valid=(np.isfinite(va)&np.isfinite(vb)&(va>=0)&(vb>=0)&
            ~np.ma.getmaskarray(ma)&~np.ma.getmaskarray(mb))
        requested=max(1,(ac1-ac0)*(ar1-ar0))
        meta={"crs":str(da.crs),"B_origin_offset_in_A_pixels":[dc,dr],
          "common_native_window_pixels":[width,height],"common_native_pixel_count":width*height,
          "common_fraction_of_clipped_AOI":round(width*height/requested,6),
          "valid_common_pixel_fraction":round(float(valid.mean()),6),
          "resampling":"none; native pixels only",
          "A":{"size":[da.width,da.height],"transform":list(da.transform)[:6],
            "dtype":da.dtypes[0],"nodata":da.nodata,"units":list(da.units) if da.units else None,
            "scale":sa,"offset":oa,"tags":da.tags(1)},
          "B":{"size":[db.width,db.height],"transform":list(db.transform)[:6],
            "dtype":db.dtypes[0],"nodata":db.nodata,"units":list(db.units) if db.units else None,
            "scale":sb,"offset":ob,"tags":db.tags(1)},
          "radiometric_calibration":"NOT_VALIDATED; scale/offset metadata recorded only"}
        return va,vb,valid,meta

def gray_image(a,valid):
    z=np.log1p(np.maximum(a,0)); q=z[valid]
    if q.size<100: raise RuntimeError("Trop peu de pixels valides")
    lo,hi=np.percentile(q,[2,98])
    if not np.isfinite(lo+hi) or hi<=lo: raise RuntimeError("Contraste insuffisant")
    out=(np.clip((z-lo)/(hi-lo),0,1)*255).astype(np.uint8)
    out[~valid]=0
    return cv2.createCLAHE(clipLimit=2.0,tileGridSize=(8,8)).apply(out)

def tiepoint_qa(a,b,valid,meta,pol):
    vf=meta["valid_common_pixel_fraction"]
    if vf<MIN_VALID:
        return {"polarization":pol,"status":"BLOCKED","gate_pass":False,
            "reason":"Fraction de pixels communs valides sous le seuil","valid_fraction":vf}
    try: ia,ib=gray_image(a,valid),gray_image(b,valid)
    except RuntimeError as e: return {"polarization":pol,"status":"BLOCKED","gate_pass":False,"reason":str(e)}
    ia=cv2.GaussianBlur(ia,(3,3),0.7); ib=cv2.GaussianBlur(ib,(3,3),0.7)
    orb=cv2.ORB_create(nfeatures=15000,scaleFactor=1.2,nlevels=8,edgeThreshold=19,fastThreshold=10)
    ka,da=orb.detectAndCompute(ia,valid.astype(np.uint8)*255)
    kb,db=orb.detectAndCompute(ib,valid.astype(np.uint8)*255)
    base={"polarization":pol,"keypoints_A":len(ka),"keypoints_B":len(kb),
        "method":"ORB mutual Hamming ratio + affinePartial2D RANSAC"}
    if da is None or db is None: return {**base,"status":"BLOCKED","gate_pass":False,"reason":"Descripteurs absents"}
    matcher=cv2.BFMatcher(cv2.NORM_HAMMING)
    ab=matcher.knnMatch(da,db,k=2); ba=matcher.knnMatch(db,da,k=2)
    good_ab={m.queryIdx:m.trainIdx for p in ab if len(p)==2 for m,n in [p] if m.distance<.75*n.distance}
    good_ba={m.queryIdx:m.trainIdx for p in ba if len(p)==2 for m,n in [p] if m.distance<.75*n.distance}
    pairs=[(i,j) for i,j in good_ab.items() if good_ba.get(j)==i]
    base["mutual_matches"]=len(pairs)
    if len(pairs)<MIN_MATCHES: return {**base,"status":"BLOCKED","gate_pass":False,"reason":"Moins de correspondances mutuelles"}
    src=np.float32([ka[i].pt for i,j in pairs]).reshape(-1,1,2)
    dst=np.float32([kb[j].pt for i,j in pairs]).reshape(-1,1,2)
    M,mask=cv2.estimateAffinePartial2D(src,dst,method=cv2.RANSAC,
        ransacReprojThreshold=.5,maxIters=20000,confidence=.999,refineIters=20)
    if M is None or mask is None: return {**base,"status":"BLOCKED","gate_pass":False,"reason":"RANSAC impossible"}
    mask=mask.ravel().astype(bool); pred=cv2.transform(src,M).reshape(-1,2); obs=dst.reshape(-1,2)
    residual=np.linalg.norm(pred-obs,axis=1)[mask]
    if not residual.size: return {**base,"status":"BLOCKED","gate_pass":False,"reason":"Aucun inlier"}
    pts=src.reshape(-1,2)[mask]; h,w=ia.shape
    cells={(min(3,int(y/(h/4))),min(3,int(x/(w/4)))) for x,y in pts}
    scale=math.hypot(M[0,0],M[1,0]); rot=math.degrees(math.atan2(M[1,0],M[0,0]))
    n=int(mask.sum()); ratio=n/len(pairs); rmse=float(np.sqrt(np.mean(residual**2))); p95=float(np.percentile(residual,95))
    passed=bool(n>=MIN_INLIERS and ratio>=.25 and rmse<=MAX_RMSE and p95<=MAX_P95 and
        len(cells)>=MIN_CELLS and .995<=scale<=1.005 and abs(rot)<=.1)
    sample=[]
    allres=np.linalg.norm(pred-obs,axis=1)
    for i,(p1,p2) in enumerate(zip(src.reshape(-1,2),dst.reshape(-1,2))):
        if i>=200: break
        sample.append({"A_xy":[round(float(p1[0]),3),round(float(p1[1]),3)],
            "B_xy":[round(float(p2[0]),3),round(float(p2[1]),3)],
            "residual_px":round(float(allres[i]),5),"inlier":bool(mask[i])})
    return {**base,"status":"MEASURED","inliers":n,"inlier_ratio":round(ratio,5),
        "rmse_pixels":round(rmse,5),"residual_p95_pixels":round(p95,5),
        "scale":round(scale,7),"rotation_degrees":round(rot,6),
        "spatial_cells_4x4":len(cells),"spatial_cells":[list(x) for x in sorted(cells)],
        "gate_pass":passed,"tie_points_sample":sample,
        "interpretation":"Relative image tie-point consistency only; not absolute geolocation accuracy, ground-control validation, radiometric calibration, leak detection or buried-asset proof."}

def main():
    report={"version":"V8.13-SAR-native-grid-tiepoint-QA","area":AREA,
        "aoi_bbox_wgs84":BBOX,"acquisitions":[{"id":A_ID},{"id":B_ID}],
        "metadata_gate":None,"results":{},"final_gate_pass":False,"relative_tiepoint_gate_pass":False,
        "absolute_geolocation_gate_pass":False,
        "absolute_geolocation_status":"NOT_VALIDATED_GROUND_CONTROL_POINTS_REQUIRED",
        "gps_candidates_enabled":False,"radiometric_calibration":"NOT_VALIDATED",
        "execution_status":"INCOMPLETE","decision":"DIAGNOSTIC_INCOMPLETE_NO_SCIENTIFIC_CONCLUSION"}
    stage="STAC acquisition lookup"
    try:
        a,b=stac_items()
        report["acquisitions"][0]["datetime"]=a.get("properties",{}).get("datetime")
        report["acquisitions"][1]["datetime"]=b.get("properties",{}).get("datetime")
        stage="STAC metadata compatibility"
        report["metadata_gate"]=validate_metadata(a,b)
        if not report["metadata_gate"]["gate_pass"]: raise RuntimeError("Metadata STAC incompatibles ou incompletes")
        stage="SAS token retrieval"
        token,diag=sas_token(a); report["data_access"]={"provider":"Microsoft Planetary Computer",**diag}
        for pol in ("vv","vh"):
            stage=f"Native raster and tie-point QA {pol.upper()}"
            try:
                va,vb,valid,meta=read_pair(a,b,token,pol)
                result=tiepoint_qa(va,vb,valid,meta,pol); result["raster_metadata"]=meta
            except Exception as e:
                result={"polarization":pol,"status":"BLOCKED","gate_pass":False,
                    "error_type":type(e).__name__,"error":str(e)[:1000]}
            report["results"][pol]=result
            print(pol.upper(),json.dumps(result,ensure_ascii=False)[:10000])
        report["relative_tiepoint_gate_pass"]=bool(report["metadata_gate"]["gate_pass"] and
            set(report["results"])=={"vv","vh"} and all(x.get("gate_pass") is True for x in report["results"].values()))
        report["final_gate_pass"]=report["relative_tiepoint_gate_pass"]
        report["absolute_geolocation_gate_pass"]=False
        report["absolute_geolocation_status"]="NOT_VALIDATED_GROUND_CONTROL_POINTS_REQUIRED"
        report["execution_status"]="COMPLETED"
        report["decision"]="RELATIVE_TIEPOINT_QA_PASSED_ABSOLUTE_GEOLOCATION_NOT_VALIDATED_NO_LEAK_OR_GPS_APPROVAL" if report["relative_tiepoint_gate_pass"] else "RELATIVE_TIEPOINT_QA_BLOCKED"
        report["stage"]="completed"
    except Exception as e:
        report.update({"execution_status":"INCOMPLETE","stage":stage,"final_gate_pass":False,
            "gps_candidates_enabled":False,"decision":"DIAGNOSTIC_INCOMPLETE_NO_SCIENTIFIC_CONCLUSION",
            "failure_class":"PROVIDER_OR_NETWORK_UNAVAILABLE" if isinstance(e,requests.RequestException) else "PROCESSING_OR_VALIDATION_ERROR",
            "error":{"type":type(e).__name__,"message":str(e)[:1500]}})
        print("DIAGNOSTIC_INCOMPLETE:",json.dumps(report["error"],ensure_ascii=False))
    finally:
        report["generated_at_utc"]=datetime.now(timezone.utc).isoformat()
        report["gps_candidates_enabled"]=False
        OUT.parent.mkdir(parents=True,exist_ok=True)
        OUT.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        print("REPORT_WRITTEN:",OUT)
        print("FINAL:",report["decision"])
        print("GPS_CANDIDATES_ENABLED: false")
    return 0 if report["execution_status"]=="COMPLETED" else 2

if __name__=="__main__":
    sys.exit(main())
