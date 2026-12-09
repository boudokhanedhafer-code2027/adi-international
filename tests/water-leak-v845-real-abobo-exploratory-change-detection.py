#!/usr/bin/env python3
"""V8.45 exploratory Sentinel-1 change screening on real Abobo raster.
Coordinates are provisional raster-derived anomaly locations, never leak diagnoses.
"""
import csv, json
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import rasterio
from rasterio.transform import xy
from scipy import ndimage
from pyproj import Transformer

INPUT = "v843-abobo-sentinel1-circular-stack.tif"
SOURCE_REPORT = "v843-abobo-circular-radiometry-report.json"
OUT_TIF = "v845-abobo-exploratory-change.tif"
OUT_GEOJSON = "v845-abobo-exploratory-anomalies.geojson"
OUT_CSV = "v845-abobo-exploratory-anomalies.csv"
OUT_REPORT = "v845-abobo-exploratory-change-report.json"
THRESHOLD = 3.0
MIN_CLUSTER_PIXELS = 3

def robust_stats(a, mask):
    v = a[mask & np.isfinite(a)]
    if not v.size:
        raise RuntimeError("No valid paired pixels for robust statistics")
    med = float(np.median(v))
    mad = float(np.median(np.abs(v-med)))
    scale = 1.4826 * mad
    if scale <= 1e-9:
        raise RuntimeError("Robust MAD is zero; refusing unstable anomaly threshold")
    return {"count":int(v.size),"median":med,"mad":mad,"robust_sigma":scale,
            "p01":float(np.percentile(v,1)),"p99":float(np.percentile(v,99))}

def main():
    with rasterio.open(INPUT) as ds:
        if ds.count != 8 or ds.crs is None or ds.crs.to_string() != "EPSG:32630":
            raise RuntimeError("Unexpected source raster structure")
        names = {ds.descriptions[i]:i+1 for i in range(ds.count)}
        required = ["VV_A_dB","VV_B_dB","VH_A_dB","VH_B_dB"]
        if any(n not in names for n in required):
            raise RuntimeError(f"Required dB bands missing; found descriptions: {ds.descriptions}")
        vv_a = ds.read(names["VV_A_dB"],masked=True).filled(np.nan).astype("float64")
        vv_b = ds.read(names["VV_B_dB"],masked=True).filled(np.nan).astype("float64")
        vh_a = ds.read(names["VH_A_dB"],masked=True).filled(np.nan).astype("float64")
        vh_b = ds.read(names["VH_B_dB"],masked=True).filled(np.nan).astype("float64")
        valid = np.isfinite(vv_a)&np.isfinite(vv_b)&np.isfinite(vh_a)&np.isfinite(vh_b)
        rows,cols = np.indices(valid.shape)
        cx,cy = Transformer.from_crs("EPSG:4326",ds.crs,always_xy=True).transform(-4.020,5.416)
        xs = ds.transform.c+(cols+0.5)*ds.transform.a
        ys = ds.transform.f+(rows+0.5)*ds.transform.e
        circle = (xs-cx)**2+(ys-cy)**2 <= 1500.0**2
        valid &= circle
        dvv = np.where(valid,vv_b-vv_a,np.nan)
        dvh = np.where(valid,vh_b-vh_a,np.nan)
        svv = robust_stats(dvv,valid)
        svh = robust_stats(dvh,valid)
        zvv = (dvv-svv["median"])/svv["robust_sigma"]
        zvh = (dvh-svh["median"])/svh["robust_sigma"]
        mask = valid&(np.abs(zvv)>=THRESHOLD)&(np.abs(zvh)>=THRESHOLD)&(np.sign(zvv)==np.sign(zvh))
        labels,nlabels = ndimage.label(mask,structure=np.ones((3,3),dtype=np.uint8))
        components=[]
        to_wgs = Transformer.from_crs(ds.crs,"EPSG:4326",always_xy=True)
        for label_id in range(1,nlabels+1):
            rr,cc = np.where(labels==label_id)
            if len(rr)<MIN_CLUSTER_PIXELS:
                continue
            weights = np.minimum(np.abs(zvv[rr,cc]),8.0)+np.minimum(np.abs(zvh[rr,cc]),8.0)
            row_c = float(np.average(rr,weights=weights))
            col_c = float(np.average(cc,weights=weights))
            x,y = xy(ds.transform,row_c,col_c,offset="center")
            lon,lat = to_wgs.transform(x,y)
            components.append({
                "pixel_count":int(len(rr)),"area_m2_approx":float(len(rr)*abs(ds.transform.a*ds.transform.e)),
                "centroid_row":row_c,"centroid_col":col_c,"easting_m":float(x),"northing_m":float(y),
                "longitude":float(lon),"latitude":float(lat),
                "vv_delta_db_median":float(np.median(dvv[rr,cc])),
                "vh_delta_db_median":float(np.median(dvh[rr,cc])),
                "vv_robust_z_median":float(np.median(zvv[rr,cc])),
                "vh_robust_z_median":float(np.median(zvh[rr,cc])),
                "bbox_pixel_rc":[int(rr.min()),int(cc.min()),int(rr.max()),int(cc.max())]
            })
        components.sort(key=lambda c:(c["pixel_count"],max(abs(c["vv_robust_z_median"]),abs(c["vh_robust_z_median"]))),reverse=True)
        features=[]
        csv_rows=[]
        for i,c in enumerate(components,1):
            c.update({"id":f"ADI-SUS-{i:04d}","status":"EXPLORATORY_SAR_CHANGE_CANDIDATE",
                "coordinate_status":"PROVISIONAL_RASTER_DERIVED_NOT_SURVEYED","gps_accuracy_m":None,
                "leak_confirmed":False,"field_verification_required":True})
            features.append({"type":"Feature","geometry":{"type":"Point","coordinates":[c["longitude"],c["latitude"]]},
                "properties":{k:v for k,v in c.items() if k not in ("longitude","latitude")}})
            csv_rows.append(c)
        candidate_labels=[i for i in range(1,nlabels+1) if np.count_nonzero(labels==i)>=MIN_CLUSTER_PIXELS]
        candidate_mask=np.isin(labels,candidate_labels).astype("uint8")
        threshold_pixel_count=int(mask.sum())
        retained_candidate_pixel_count=int(candidate_mask.sum())
        profile=ds.profile.copy()
        profile.update(driver="GTiff",count=3,dtype="float32",nodata=-9999.0,compress="deflate")
        with rasterio.open(OUT_TIF,"w",**profile) as out:
            for idx,(arr,name) in enumerate(((dvv,"VV_B_minus_A_dB"),(dvh,"VH_B_minus_A_dB"),(candidate_mask.astype("float32"),"candidate_cluster_mask")),1):
                data=np.where(valid,arr,-9999.0).astype("float32")
                if idx==3: data=np.where(valid,candidate_mask.astype("float32"),-9999.0)
                out.write(data,idx); out.set_band_description(idx,name)
            out.update_tags(project="ADI WATER LEAK FINDER",version="V8.45",
                method="two-polarization robust z-score screen; abs(z)>=3; same-sign agreement; 8-neighbour clusters",
                caveat="Exploratory SAR surface-change screening only; not leak, pipe, valve, or buried-metal detection.")
    Path(OUT_GEOJSON).write_text(json.dumps({"type":"FeatureCollection","name":"ADI exploratory SAR change candidates","features":features},indent=2),encoding="utf-8")
    with open(OUT_CSV,"w",newline="",encoding="utf-8") as f:
        fields=list(csv_rows[0].keys()) if csv_rows else ["id","status","pixel_count","latitude","longitude","gps_accuracy_m","leak_confirmed"]
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(csv_rows)
    report={"version":"V8.45","generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "source_raster":INPUT,"source_qa_report":SOURCE_REPORT,
      "method":{"threshold_abs_robust_z":THRESHOLD,"polarization_agreement":"VV and VH both exceed threshold with same sign",
        "connected_component_connectivity":8,"minimum_cluster_pixels":MIN_CLUSTER_PIXELS,
        "robust_scale":"1.4826 * median absolute deviation","resampling_used":False},
      "valid_common_circle_pixels":int(valid.sum()),"vv_delta_statistics":svv,"vh_delta_statistics":svh,
      "candidate_pixel_count":retained_candidate_pixel_count,"threshold_pixel_count_before_min_cluster_filter":threshold_pixel_count,"components_total_before_minimum":int(nlabels),
      "candidate_count":len(components),"candidates":components,
      "outputs":{"change_geotiff":OUT_TIF,"geojson":OUT_GEOJSON,"csv":OUT_CSV},
      "interpretation":"Candidates are areas of statistically unusual two-date SAR backscatter change in the selected AOI. They are not evidence of a water leak.",
      "limitations":["Only two Sentinel-1 acquisitions approximately 12 days apart.",
        "Scene-specific calibration auxiliary layers are not independently verified.",
        "Absolute geolocation accuracy is not certified by independent local ground control.",
        "Rainfall, soil moisture, vegetation, construction, surface roughness, incidence geometry and processing effects can cause changes.",
        "Coordinates inherit the raster georeferencing and are provisional, not surveyed GPS controls."],
      "readiness":{"exploratory_change_screening_executed":True,"gps_candidate_coordinates_are_provisional":True,
        "leak_confirmed":False,"field_verification_required":True,"swarm_used_for_local_ranking":False},
      "integrity":{"real_satellite_data":True,"synthetic_data_used":False,"coordinates_fabricated":False,
        "main_modified":False,"commerce_modified":False,"production_deployed":False}}
    Path(OUT_REPORT).write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps({"status":"V845_EXPLORATORY_CHANGE_SCREEN_COMPLETE","candidate_count":len(components),
        "candidate_pixel_count":retained_candidate_pixel_count,"threshold_pixel_count_before_min_cluster_filter":threshold_pixel_count,"valid_common_circle_pixels":int(valid.sum()),
        "vv_delta_statistics":svv,"vh_delta_statistics":svh,
        "decision":"PROVISIONAL_FIELD_CHECK_LOCATIONS_ONLY" if components else "NO_CANDIDATE_PASSED_CONSERVATIVE_TWO_POLARIZATION_SCREEN"},indent=2))

if __name__=="__main__": main()
