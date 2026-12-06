#!/usr/bin/env python3
"""V8.13 image tie-point co-registration diagnostic for real Sentinel-1 RTC VV/VH.
This is a quality gate only: it never classifies leaks or creates GPS candidates.
"""
import json, math, os, sys
from datetime import datetime, timezone
from urllib.parse import urlparse
import cv2
import numpy as np
import rasterio
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from rasterio.warp import transform_bounds
from rasterio.windows import from_bounds, Window

BBOX=[-4.10,5.37,-3.95,5.50]
STAC="https://planetarycomputer.microsoft.com/api/stac/v1/search"
TOKEN="https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel-1-rtc"
A_ID="S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A_rtc"
B_ID="S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_rtc"
OUT="v813-coregistration-report.json"

# Microsoft Planetary Computer can briefly return 429/5xx responses.
# Retry idempotent reads and the read-only STAC search POST; never bypass validation.
SESSION=requests.Session()
RETRY=Retry(
    total=5,
    connect=5,
    read=3,
    status=5,
    backoff_factor=2,
    status_forcelist=(429,500,502,503,504),
    allowed_methods=frozenset(("GET","POST")),
    respect_retry_after_header=True,
)
SESSION.mount("https://",HTTPAdapter(max_retries=RETRY))

def get_scene(item_id):
    r=SESSION.post(STAC,json={"collections":["sentinel-1-rtc"],"bbox":BBOX,
        "datetime":"2026-11-01T00:00:00Z/2026-12-01T23:59:59Z","limit":100},timeout=90)
    r.raise_for_status()
    for f in r.json().get("features",[]):
        if f.get("id")==item_id: return f
    raise RuntimeError("Acquisition STAC introuvable: "+item_id)

def signed(href,token):
    clean=href.split("?",1)[0]
    return clean+"?"+token if ".blob.core.windows.net/" in clean else href

def get_sas_token(item):
    """Try the collection token route, then the documented storage/container route."""
    attempts=[]
    endpoints=[("collection",TOKEN)]
    asset=next((v.get("href") for v in item.get("assets",{}).values()
                if isinstance(v,dict) and v.get("href")),None)
    if asset:
        parsed=urlparse(asset)
        host=(parsed.hostname or "")
        parts=[p for p in parsed.path.split("/") if p]
        if host.endswith(".blob.core.windows.net") and len(parts)>=2:
            account=host.split(".",1)[0]
            container=parts[0]
            endpoints.append(("storage_account_container",
                f"https://planetarycomputer.microsoft.com/api/sas/v1/token/{account}/{container}"))
    for method,endpoint in endpoints:
        try:
            response=SESSION.get(endpoint,timeout=45)
            response.raise_for_status()
            token=response.json().get("token")
            if token:
                return token,{"method":method,"attempts":attempts+[{"method":method,"http_status":response.status_code}]}
            attempts.append({"method":method,"http_status":response.status_code,
                             "error":"Réponse sans champ token"})
        except requests.exceptions.RequestException as exc:
            attempts.append({"method":method,"error_type":type(exc).__name__,
                             "error":str(exc)[:500]})
        except (ValueError,AttributeError) as exc:
            attempts.append({"method":method,"error_type":type(exc).__name__,
                             "error":str(exc)[:300]})
    raise requests.exceptions.RequestException(
        "Échec des routes SAS Planetary Computer; détails: "+json.dumps(attempts,ensure_ascii=False)
    )

def read_pair(a,b,token,pol):
    ha=signed(a["assets"][pol]["href"],token)
    hb=signed(b["assets"][pol]["href"],token)
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",GDAL_HTTP_MAX_RETRY="2",
                      GDAL_HTTP_RETRY_DELAY="1",CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.tiff"):
        with rasterio.open(ha) as da, rasterio.open(hb) as db:
            if da.crs!=db.crs: raise RuntimeError(pol+": CRS différent")
            ta,tb=da.transform,db.transform
            if any(abs(x-y)>1e-8 for x,y in [(ta.a,tb.a),(ta.b,tb.b),(ta.d,tb.d),(ta.e,tb.e)]):
                raise RuntimeError(pol+": grilles non parallèles, prétraitement bloqué")
            dc=(tb.c-ta.c)/ta.a; dr=(tb.f-ta.f)/ta.e
            if abs(dc-round(dc))>1e-7 or abs(dr-round(dr))>1e-7:
                raise RuntimeError(pol+": décalage non entier, pas de recalage implicite")
            cs,rs=int(round(dc)),int(round(dr))
            bounds=transform_bounds("EPSG:4326",da.crs,*BBOX,densify_pts=21)
            wa=from_bounds(*bounds,transform=ta)
            c0=max(0,cs,int(math.floor(wa.col_off))); r0=max(0,rs,int(math.floor(wa.row_off)))
            c1=min(da.width,cs+db.width,int(math.ceil(wa.col_off+wa.width)))
            r1=min(da.height,rs+db.height,int(math.ceil(wa.row_off+wa.height)))
            width,height=c1-c0,r1-r0
            if width<64 or height<64: raise RuntimeError(pol+": fenêtre commune trop petite")
            scale=1.0
            ow,oh=max(64,int(width*scale)),max(64,int(height*scale))
            arr_a=da.read(1,window=Window(c0,r0,width,height),out_shape=(oh,ow),resampling=rasterio.enums.Resampling.average,masked=True)
            arr_b=db.read(1,window=Window(c0-cs,r0-rs,width,height),out_shape=(oh,ow),resampling=rasterio.enums.Resampling.average,masked=True)
            va=np.asarray(arr_a.filled(np.nan),dtype=np.float32)
            vb=np.asarray(arr_b.filled(np.nan),dtype=np.float32)
            valid=np.isfinite(va)&np.isfinite(vb)&(va>=0)&(vb>=0)
            return va,vb,valid,{"crs":str(da.crs),"B_origin_offset_in_A_pixel_coordinates":[cs,rs],
                "window_native_pixels":[width,height],"analysis_pixels":[ow,oh],
                "downsample_factor":round(width/ow,5),"valid_fraction":round(float(valid.mean()),6),
                "A_units":list(da.units) if da.units else None,"B_units":list(db.units) if db.units else None,
                "A_tags":da.tags(1),"B_tags":db.tags(1)}

def to_u8(arr,valid):
    z=np.log1p(np.maximum(arr,0))
    vals=z[valid]
    lo,hi=np.percentile(vals,[2,98])
    if not np.isfinite(lo+hi) or hi<=lo: raise RuntimeError("Contraste insuffisant")
    x=np.clip((z-lo)/(hi-lo),0,1)
    u=(x*255).astype(np.uint8)
    u[~valid]=0
    return cv2.createCLAHE(clipLimit=2.0,tileGridSize=(8,8)).apply(u)

def register(va,vb,valid,meta,pol):
    if meta["valid_fraction"] < 0.95:
        return {"polarization":pol,"status":"BLOCKED","gate_pass":False,
                "reason":"moins de 95% de pixels communs valides",
                "valid_fraction":meta["valid_fraction"],
                "interpretation":"Insufficient common valid raster coverage; no feature matching performed."}
    ia,ib=to_u8(va,valid),to_u8(vb,valid)
    ia=cv2.GaussianBlur(ia,(3,3),0.7)
    ib=cv2.GaussianBlur(ib,(3,3),0.7)
    orb=cv2.ORB_create(nfeatures=12000,scaleFactor=1.2,nlevels=8,edgeThreshold=19,fastThreshold=10)
    ka,da=orb.detectAndCompute(ia,valid.astype(np.uint8)*255)
    kb,db=orb.detectAndCompute(ib,valid.astype(np.uint8)*255)
    result={"polarization":pol,"keypoints_A":len(ka),"keypoints_B":len(kb),"method":"ORB + Hamming KNN ratio + affinePartial2D RANSAC"}
    if da is None or db is None:
        result.update(status="BLOCKED",reason="descripteurs absents")
        return result
    pairs=cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(da,db,k=2)
    good=[m for pair in pairs if len(pair)==2 for m,n in [pair] if m.distance<0.75*n.distance]
    result["ratio_test_matches"]=len(good)
    if len(good)<12:
        result.update(status="BLOCKED",reason="moins de 12 correspondances fiables")
        return result
    src=np.float32([ka[m.queryIdx].pt for m in good]).reshape(-1,1,2)
    dst=np.float32([kb[m.trainIdx].pt for m in good]).reshape(-1,1,2)
    M,inliers=cv2.estimateAffinePartial2D(src,dst,method=cv2.RANSAC,
        ransacReprojThreshold=0.5,maxIters=20000,confidence=0.999,refineIters=20)
    if M is None or inliers is None:
        result.update(status="BLOCKED",reason="estimation RANSAC impossible")
        return result
    mask=inliers.ravel().astype(bool)
    pred=cv2.transform(src,M).reshape(-1,2)
    actual=dst.reshape(-1,2)
    residual=np.linalg.norm(pred-actual,axis=1)[mask]
    h,w=ia.shape
    pts=src.reshape(-1,2)[mask]
    cells={(min(3,int(y/(h/4))),min(3,int(x/(w/4)))) for x,y in pts}
    rmse=float(np.sqrt(np.mean(residual**2))) if len(residual) else None
    median=float(np.median(residual)) if len(residual) else None
    shift=[float(M[0,2]),float(M[1,2])]
    inlier_count=int(mask.sum()); ratio=inlier_count/len(good)
    result.update({"status":"MEASURED" if inlier_count>=20 else "BLOCKED",
        "inliers":inlier_count,"inlier_ratio":round(ratio,5),"rmse_pixels":round(rmse,5) if rmse is not None else None,
        "residual_p90_pixels":round(float(np.percentile(residual,90)),5) if len(residual) else None,
        "residual_p95_pixels":round(float(np.percentile(residual,95)),5) if len(residual) else None,
        "median_residual_pixels":round(median,5) if median is not None else None,
        "estimated_residual_translation_pixels_A_to_B": [round(x,5) for x in shift],
        "estimated_rotation_degrees":round(math.degrees(math.atan2(M[1,0],M[0,0])),5),
        "spatial_grid_4x4_cells_with_inliers":len(cells),"spatial_grid_cells":[list(x) for x in sorted(cells)],
        "gate_pass":bool(inlier_count>=30 and ratio>=0.25 and rmse is not None and rmse<=0.5 and float(np.percentile(residual,95))<=1.0 and len(cells)>=8),
        "interpretation":"Image tie-point diagnostic only; does not establish radiometric calibration or underground leakage."})
    return result

def main():
    print("V8.13 — IMAGE TIE-POINT CO-REGISTRATION — ABOBO")
    report={
      "version":"V8.13-image-tiepoint-coregistration",
      "area":"Abobo pilot, Abidjan, Côte d’Ivoire",
      "acquisitions":[
        {"id":A_ID,"datetime":None},
        {"id":B_ID,"datetime":None}
      ],
      "results":{},
      "final_gate_pass":False,
      "gps_candidates_enabled":False,
      "execution_status":"INCOMPLETE",
      "stage":"initialization",
      "failure_class":None,
      "error":None
    }
    stage="STAC acquisition lookup"
    try:
        a,b=get_scene(A_ID),get_scene(B_ID)
        report["acquisitions"][0]["datetime"]=a.get("properties",{}).get("datetime")
        report["acquisitions"][1]["datetime"]=b.get("properties",{}).get("datetime")

        stage="Sentinel-1 RTC SAS token retrieval"
        token,access_diag=get_sas_token(a)
        report["data_access"]={
            "provider":"Microsoft Planetary Computer",
            "token_method":access_diag["method"],
            "attempts":access_diag["attempts"],
            "note":"Aucune donnée n'est considérée valide avant lecture raster et contrôles."
        }

        for pol in ("vv","vh"):
            stage=f"Raster reading and common-grid validation ({pol.upper()})"
            va,vb,valid,meta=read_pair(a,b,token,pol)
            stage=f"Image tie-point registration ({pol.upper()})"
            res=register(va,vb,valid,meta,pol)
            res["raster_metadata"]=meta
            report["results"][pol]=res
            print(pol.upper(),json.dumps(res,ensure_ascii=False))

        report["final_gate_pass"]=all(
            x.get("gate_pass") is True for x in report["results"].values()
        )
        report["execution_status"]="COMPLETED"
        report["decision"]=(
            "COREGISTRATION_GATE_PASSED_DIAGNOSTIC_ONLY"
            if report["final_gate_pass"] else "COREGISTRATION_GATE_BLOCKED"
        )
        report["stage"]="completed"
        report["note"]=(
            "Even a passed tie-point diagnostic does not authorize candidate GPS points: "
            "radiometric calibration, independent dates/sensors, robust anomaly evidence "
            "and field validation remain separate gates."
        )
    except Exception as exc:
        report["execution_status"]="INCOMPLETE"
        report["stage"]=stage
        report["final_gate_pass"]=False
        report["gps_candidates_enabled"]=False
        report["decision"]="DIAGNOSTIC_INCOMPLETE_NO_SCIENTIFIC_CONCLUSION"
        report["failure_class"]=(
            "PROVIDER_OR_NETWORK_UNAVAILABLE"
            if isinstance(exc,requests.exceptions.RequestException)
            else "PROCESSING_OR_VALIDATION_ERROR"
        )
        report["error"]={
            "type":type(exc).__name__,
            "message":str(exc)[:1500]
        }
        report["note"]=(
            "No co-registration conclusion can be drawn because execution did not complete. "
            "This is not a measured geometric failure and does not authorize GPS candidates."
        )
        print("DIAGNOSTIC_INCOMPLETE:",json.dumps(report["error"],ensure_ascii=False))
    finally:
        report["generated_at_utc"]=datetime.now(timezone.utc).isoformat()
        report["gps_candidates_enabled"]=False
        with open(OUT,"w",encoding="utf-8") as f:
            json.dump(report,f,ensure_ascii=False,indent=2)
        print("REPORT_WRITTEN:",OUT)
        print("FINAL:",report.get("decision","DIAGNOSTIC_INCOMPLETE_NO_SCIENTIFIC_CONCLUSION"))
        print("GPS_CANDIDATES_ENABLED: false")

    if report["execution_status"]!="COMPLETED":
        sys.exit(2)

if __name__=="__main__":
    main()
