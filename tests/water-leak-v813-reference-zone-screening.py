#!/usr/bin/env python3
"""V8.13 preliminary pseudo-invariant zone screening. Not a leak detector."""
import json, sys
import numpy as np
import requests, rasterio
from rasterio.warp import transform_bounds
from rasterio.windows import from_bounds, Window

BASE="https://planetarycomputer.microsoft.com/api/sas/v1"
STAC="https://planetarycomputer.microsoft.com/api/stac/v1/search"
BBOX=[-4.10,5.37,-3.95,5.50]
PAIR=[
"S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A_rtc",
"S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_rtc"]
N=4
out={"version":"V8.13-reference-zone-screening","study_area":"Abobo","mode":"PROTOTYPE_ONLY_NOT_FIELD_OPERATIONAL","pair_ids":PAIR,"grid":f"{N}x{N}",
     "status":"BLOCKED","polarizations":{},"cross_date_radiometric_consistency_gate":"NOT_PROVEN","independent_surveyed_gcp_gate":"MISSING","field_work_order_enabled":False,"gps_candidates_enabled":False,"leak_diagnosis_enabled":False}

def sign(href):
 r=requests.get(BASE+"/sign",params={"href":href},timeout=45); r.raise_for_status()
 u=r.json().get("href")
 if not u: raise RuntimeError("SAS signer returned no href")
 return u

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
    def grid_meta(ds):
     return {"crs":str(ds.crs),"width":ds.width,"height":ds.height,
      "transform":[float(v) for v in ds.transform],
      "pixel_size":[float(ds.transform.a),float(ds.transform.e)],
      "bounds":[float(v) for v in ds.bounds]}
    ga,gb=grid_meta(a),grid_meta(b)
    if a.crs!=b.crs:
     raise RuntimeError(pol+": CRS mismatch; A="+json.dumps(ga,sort_keys=True)+"; B="+json.dumps(gb,sort_keys=True))
    # Align only by exact integer pixel-index offsets on the same affine
    # lattice. No interpolation, reprojection, or resampling is permitted.
    ta,tb=a.transform,b.transform
    if any(abs(x-y)>1e-9 for x,y in [(ta.a,tb.a),(ta.b,tb.b),(ta.d,tb.d),(ta.e,tb.e)]):
     raise RuntimeError(pol+": pixel size/orientation differs; no resampling permitted; A="+json.dumps(ga,sort_keys=True)+"; B="+json.dumps(gb,sort_keys=True))
    dc=(tb.c-ta.c)/ta.a
    dr=(tb.f-ta.f)/ta.e
    if abs(dc-round(dc))>1e-7 or abs(dr-round(dr))>1e-7:
     raise RuntimeError(pol+": origins are not on the same integer pixel lattice; no resampling permitted; A="+json.dumps(ga,sort_keys=True)+"; B="+json.dumps(gb,sort_keys=True))
    dc,dr=int(round(dc)),int(round(dr))
    bounds=transform_bounds("EPSG:4326",a.crs,*BBOX,densify_pts=21)
    wa=from_bounds(*bounds,transform=ta).round_offsets().round_lengths()
    ac0=max(0,int(wa.col_off),dc); ar0=max(0,int(wa.row_off),dr)
    ac1=min(a.width,dc+b.width,int(wa.col_off+wa.width))
    ar1=min(a.height,dr+b.height,int(wa.row_off+wa.height))
    if ac1-ac0<64 or ar1-ar0<64: raise RuntimeError(pol+": insufficient common integer-grid window")
    aw=Window(ac0,ar0,ac1-ac0,ar1-ar0)
    bw=Window(ac0-dc,ar0-dr,ac1-ac0,ar1-ar0)
    aa=a.read(1,window=aw,masked=True).astype("float32").filled(np.nan)
    bb=b.read(1,window=bw,masked=True).astype("float32").filled(np.nan)
    out["polarizations"].setdefault(pol,{})
    out["polarizations"][pol]["grid_alignment"]={"method":"EXACT_INTEGER_PIXEL_OFFSET_NO_RESAMPLING",
      "A_window":[int(ac0),int(ar0),int(ac1-ac0),int(ar1-ar0)],
      "B_window":[int(ac0-dc),int(ar0-dr),int(ac1-ac0),int(ar1-ar0)],
      "B_offset_pixels_relative_to_A":[dc,dr],"A_grid":ga,"B_grid":gb}
    valid=np.isfinite(aa)&np.isfinite(bb)&(aa>0)&(bb>0)
    rows=[]
    for gy in range(N):
     for gx in range(N):
      y0=round(gy*aa.shape[0]/N); y1=round((gy+1)*aa.shape[0]/N)
      x0=round(gx*aa.shape[1]/N); x1=round((gx+1)*aa.shape[1]/N)
      va=aa[y0:y1,x0:x1]; vb=bb[y0:y1,x0:x1]; m=valid[y0:y1,x0:x1]
      count=int(m.sum()); total=m.size
      if count<max(500,int(total*0.25)):
       rows.append({"zone":f"R{gy+1}C{gx+1}","valid_pixels":count,"valid_fraction":count/total,
        "status":"INSUFFICIENT_VALID_PIXELS"})
       continue
      av=va[m].astype("float64"); bv=vb[m].astype("float64")
      denom=np.abs(av)+np.abs(bv)
      spd=200.0*(bv-av)/np.maximum(denom,1e-12)
      rows.append({"zone":f"R{gy+1}C{gx+1}","valid_pixels":count,"valid_fraction":count/total,
       "A_median":float(np.median(av)),"B_median":float(np.median(bv)),
       "median_symmetric_difference_pct":float(np.median(spd)),
       "abs_median_symmetric_difference_pct":float(abs(np.median(spd))),
       "symmetric_difference_p05_pct":float(np.percentile(spd,5)),
       "symmetric_difference_p95_pct":float(np.percentile(spd,95)),
       "status":"PRELIMINARY_LOW_CHANGE_SCREEN_ONLY"})
    eligible=[z for z in rows if z["status"]=="PRELIMINARY_LOW_CHANGE_SCREEN_ONLY"]
    ranked=sorted(eligible,key=lambda z:z["abs_median_symmetric_difference_pct"])
    out["polarizations"][pol]={"zones":rows,"eligible_zone_count":len(eligible),
      "preliminary_low_change_order":[z["zone"] for z in ranked],"grid_validation":"EXACT_MATCH_NO_RESAMPLING",
      "interpretation":"Low temporal difference is only a screening clue. It does not establish stable land cover, calibration validity, or absolute geolocation."}
    print(pol.upper(),json.dumps(out["polarizations"][pol]))
    eligible=[z for z in rows if z["status"]=="PRELIMINARY_LOW_CHANGE_SCREEN_ONLY"]
    ranked=sorted(eligible,key=lambda z:z["abs_median_symmetric_difference_pct"])
    out["polarizations"][pol]={"zones":rows,"eligible_zone_count":len(eligible),
      "preliminary_low_change_order":[z["zone"] for z in ranked],
      "interpretation":"Low temporal difference is only a screening clue. It does not establish stable land cover, calibration validity, or geometric accuracy."}
    print(pol.upper(),json.dumps(out["polarizations"][pol]))
 # Jointly rank only sectors that have usable VV and VH data. This is a
 # reconnaissance queue, not a leak score and not a field-ready GPS layer.
 vv={z["zone"]:z for z in out["polarizations"]["vv"]["zones"]}
 vh={z["zone"]:z for z in out["polarizations"]["vh"]["zones"]}
 joint=[]
 for zone in sorted(set(vv)&set(vh)):
  a,b=vv[zone],vh[zone]
  if a.get("status")!="PRELIMINARY_LOW_CHANGE_SCREEN_ONLY" or b.get("status")!="PRELIMINARY_LOW_CHANGE_SCREEN_ONLY":
   continue
  joint.append({"zone":zone,"vv_abs_median_difference_pct":a["abs_median_symmetric_difference_pct"],
   "vh_abs_median_difference_pct":b["abs_median_symmetric_difference_pct"],
   "joint_descriptive_change_pct":(a["abs_median_symmetric_difference_pct"]+b["abs_median_symmetric_difference_pct"])/2,
   "classification":"REVIEW_FIRST_NOT_LEAK_PRIORITY"})
 joint.sort(key=lambda z:z["joint_descriptive_change_pct"])
 out["joint_reconnaissance_order"]=joint
 out["field_sampling_note"]="Use sector labels to organize desk review only. No precise location or leak claim is produced."
 out["status"]="REFERENCE_ZONE_SCREEN_COMPLETED_REVIEW_REQUIRED"
 out["interpretation"]=("Zone summaries identify areas with comparatively low A/B backscatter difference for human review only. "
  "They are not certified pseudo-invariant targets, not leak indicators, and not GPS candidates. "
  "No radiometric normalization or independent surveyed control was applied. Abobo remains a prototype; no field-operational zones, GPS points, or work orders are authorized by this output.")
 with open("v813-reference-zone-report.json","w") as f: json.dump(out,f,indent=2)
 print("FINAL",json.dumps(out))
if __name__=="__main__":
 try: main()
 except Exception as e:
  out["blocker"]=str(e)
  with open("v813-reference-zone-report.json","w") as f: json.dump(out,f,indent=2)
  print("BLOCKED",str(e)); sys.exit(2)
