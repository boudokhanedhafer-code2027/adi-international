#!/usr/bin/env python3
"""V8.43: circular AOI mask and Sentinel-1 RTC radiometry audit."""
import json, math
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import numpy as np
import rasterio
from rasterio.windows import Window, from_bounds
from pyproj import Transformer

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
SIGN = "https://planetarycomputer.microsoft.com/api/sas/v1/sign"
CENTER_LAT, CENTER_LON, RADIUS_M = 5.416, -4.020, 1500.0
BBOX = [-4.04, 5.395, -4.00, 5.437]
START, END = "2026-09-01T00:00:00Z", "2026-12-10T00:00:00Z"
NODATA = -9999.0
RADIOMETRY_DOC = "https://planetarycomputer.microsoft.com/dataset/sentinel-1-rtc"

def get_json(url, body=None):
    data = None if body is None else json.dumps(body).encode()
    headers = {"Accept":"application/geo+json, application/json", "User-Agent":"ADI-WLF-V8.43"}
    if data is not None: headers["Content-Type"] = "application/json"
    with urlopen(Request(url, data=data, headers=headers), timeout=90) as r:
        return json.loads(r.read().decode("utf-8"))

def select_pair():
    result = get_json(STAC, {"collections":["sentinel-1-rtc"], "bbox":BBOX,
                             "datetime":f"{START}/{END}", "limit":100})
    groups = {}
    for item in result.get("features", []):
        p = item.get("properties", {})
        key = (p.get("platform"), p.get("sat:orbit_state"), p.get("sat:relative_orbit"))
        dt = p.get("datetime")
        if all(key) and dt:
            groups.setdefault(key, []).append({
                "id":item["id"], "datetime":dt, "assets":item.get("assets", {})})
    choices = [(k, sorted(v, key=lambda x:x["datetime"], reverse=True))
               for k,v in groups.items() if len(v) >= 2]
    choices.sort(key=lambda x:x[1][0]["datetime"], reverse=True)
    if not choices:
        raise RuntimeError("No same-platform/orbit/relative-orbit pair found")
    key, pair = choices[0]
    return len(result.get("features", [])), key, pair[:2]

def signed_href(href):
    result = get_json(SIGN + "?" + urlencode({"href":href}))
    if not result.get("href"):
        raise RuntimeError("Planetary Computer SAS signing failed")
    return result["href"]

def grid_offset(a, b):
    if a.crs != b.crs:
        raise RuntimeError("CRS mismatch")
    if not (math.isclose(a.transform.a,b.transform.a,abs_tol=1e-9) and
            math.isclose(a.transform.e,b.transform.e,abs_tol=1e-9)):
        raise RuntimeError("Pixel size mismatch")
    dc = (b.transform.c-a.transform.c)/a.transform.a
    dr = (b.transform.f-a.transform.f)/a.transform.e
    if not (math.isclose(dc,round(dc),abs_tol=1e-7) and
            math.isclose(dr,round(dr),abs_tol=1e-7)):
        raise RuntimeError("Origins are not on a common native pixel lattice")
    return int(round(dc)), int(round(dr))

def windows(ref, other, offset, bounds):
    dc,dr = offset
    c0,r0 = max(0,dc),max(0,dr)
    c1,r1 = min(ref.width,dc+other.width),min(ref.height,dr+other.height)
    if c1<=c0 or r1<=r0:
        raise RuntimeError("No common native overlap")
    overlap = Window(c0,r0,c1-c0,r1-r0)
    aoi = from_bounds(*bounds,transform=ref.transform).round_offsets().round_lengths()
    ac0,ar0 = max(int(aoi.col_off),int(overlap.col_off)),max(int(aoi.row_off),int(overlap.row_off))
    ac1,ar1 = min(int(aoi.col_off+aoi.width),int(overlap.col_off+overlap.width)),min(int(aoi.row_off+aoi.height),int(overlap.row_off+overlap.height))
    if ac1<=ac0 or ar1<=ar0:
        raise RuntimeError("AOI outside common overlap")
    wa = Window(ac0,ar0,ac1-ac0,ar1-ar0)
    wb = Window(ac0-dc,ar0-dr,ac1-ac0,ar1-ar0)
    return wa,wb,overlap

def main():
    nitems,key,pair = select_pair()
    opened = {}
    try:
        for scene in pair:
            opened[scene["id"]] = {}
            for pol in ("vv","vh"):
                asset = scene["assets"].get(pol)
                if not asset:
                    raise RuntimeError(f"Missing {pol} asset: {scene['id']}")
                opened[scene["id"]][pol] = rasterio.open(signed_href(asset["href"]))
        a,b = pair
        avv,bvv = opened[a["id"]]["vv"],opened[b["id"]]["vv"]
        avh,bvh = opened[a["id"]]["vh"],opened[b["id"]]["vh"]
        datasets = [avv,avh,bvv,bvh]
        offsets = [grid_offset(avv,bvv),grid_offset(avv,avh),grid_offset(avv,bvh)]
        if offsets[0] != (0,0) and offsets[1] != (0,0):
            raise RuntimeError("VV/VH within-scene grid mismatch")
        if grid_offset(avv,avh)!=(0,0) or grid_offset(bvv,bvh)!=(0,0):
            raise RuntimeError("VV and VH grids differ within a scene")
        if grid_offset(avv,bvv)!=grid_offset(avh,bvh):
            raise RuntimeError("Temporal VV/VH grid offsets disagree")

        # Collection-level product documentation identifies RTC backscatter.
        # Per-asset tags must independently identify linear scale before dB conversion.
        scale_tags = [ds.tags(1).get("Scale","").strip().lower() for ds in datasets]
        linear_tags_verified = all(v=="linear" for v in scale_tags)
        if not linear_tags_verified:
            raise RuntimeError(f"Expected explicit Scale=linear tags on all assets; got {scale_tags}")

        transformer = Transformer.from_crs("EPSG:4326",avv.crs,always_xy=True)
        cx,cy = transformer.transform(CENTER_LON,CENTER_LAT)
        bounds = (cx-RADIUS_M,cy-RADIUS_M,cx+RADIUS_M,cy+RADIUS_M)
        off = grid_offset(avv,bvv)
        wa,wb,overlap = windows(avv,bvv,off,bounds)
        arrays=[]; valid_masks=[]; summaries={}
        for label,ds,win in (("VV_A",avv,wa),("VH_A",avh,wa),("VV_B",bvv,wb),("VH_B",bvh,wb)):
            raw=ds.read(1,window=win).astype(np.float32)
            valid=(ds.read_masks(1,window=win)>0)&np.isfinite(raw)&(raw>0)
            arrays.append(raw)
            valid_masks.append(valid)
            vals=raw[valid]
            summaries[label]={"valid_before_circle":int(valid.sum()),
                "linear_min":float(vals.min()) if vals.size else None,
                "linear_max":float(vals.max()) if vals.size else None,
                "linear_mean":float(vals.mean()) if vals.size else None}
        # Circle is defined in projected metres using pixel-centre coordinates.
        transform=avv.window_transform(wa)
        cols=np.arange(int(wa.width),dtype=np.float64)+0.5
        rows=np.arange(int(wa.height),dtype=np.float64)+0.5
        xs=transform.c+cols*transform.a
        ys=transform.f+rows*transform.e
        xx,yy=np.meshgrid(xs,ys)
        circle=(xx-cx)**2+(yy-cy)**2 <= RADIUS_M**2
        common=np.logical_and.reduce(valid_masks)&circle
        if int(circle.sum()) == 0 or int(common.sum()) == 0:
            raise RuntimeError("Circular AOI contains no common valid pixels")

        out_arrays=[]
        for raw,valid in zip(arrays,valid_masks):
            lin=raw.copy()
            lin[~(valid&circle)]=NODATA
            db=np.full(raw.shape,NODATA,dtype=np.float32)
            good=valid&circle&(raw>0)
            db[good]=10.0*np.log10(raw[good])
            out_arrays.extend([lin,db])
        out="v843-abobo-sentinel1-circular-stack.tif"
        profile=avv.profile.copy()
        profile.update(driver="GTiff",height=int(wa.height),width=int(wa.width),
                       count=8,dtype="float32",nodata=NODATA,transform=transform,
                       compress="deflate",tiled=True,bigtiff="IF_SAFER")
        names=["VV_A_linear","VV_A_dB","VH_A_linear","VH_A_dB",
               "VV_B_linear","VV_B_dB","VH_B_linear","VH_B_dB"]
        with rasterio.open(out,"w",**profile) as dst:
            for i,(arr,name) in enumerate(zip(out_arrays,names),1):
                dst.write(arr,i); dst.set_band_description(i,name)
            dst.update_tags(project="ADI WATER LEAK FINDER",version="V8.43",
                aoi_shape="CIRCLE",center_lat=str(CENTER_LAT),center_lon=str(CENTER_LON),
                radius_m=str(RADIUS_M),source="Microsoft Planetary Computer sentinel-1-rtc",
                radiometric_product="RTC gamma0 backscatter; source values tagged linear",
                db_formula="10*log10(linear_power)",resampling="NONE",
                caveat="Radar surface context only; not direct leak/pipe/valve detection.")
        report={
          "version":"V8.43","generated_at_utc":datetime.now(timezone.utc).isoformat(),
          "catalog_items_returned":nitems,"collection":"sentinel-1-rtc",
          "pair":{"platform":key[0],"orbit_state":key[1],"relative_orbit":key[2],
             "scene_a":{"id":a["id"],"datetime":a["datetime"]},
             "scene_b":{"id":b["id"],"datetime":b["datetime"]}},
          "aoi":{"shape":"circle","center_lat":CENTER_LAT,"center_lon":CENTER_LON,
             "radius_m":RADIUS_M,"crs":str(avv.crs),"bounding_width_pixels":int(wa.width),
             "bounding_height_pixels":int(wa.height),"bounding_pixel_count":int(wa.width*wa.height),
             "circle_pixel_centres_inside":int(circle.sum()),"circle_area_m2":math.pi*RADIUS_M**2},
          "native_grid":{"offset_scene_b_vs_a":{"column":off[0],"row":off[1]},
             "resampling_used":False,"common_overlap_pixels":int(overlap.width*overlap.height),
             "window_a":[int(wa.col_off),int(wa.row_off),int(wa.width),int(wa.height)],
             "window_b":[int(wb.col_off),int(wb.row_off),int(wb.width),int(wb.height)]},
          "radiometry":{"asset_scale_tags":scale_tags,"linear_scale_tags_verified":linear_tags_verified,
             "collection_documentation":RADIOMETRY_DOC,
             "product_interpretation":"Sentinel-1 RTC gamma0 backscatter, linear power values",
             "db_conversion_applied":True,"formula":"10*log10(linear_power)",
             "scene_specific_calibration_auxiliary_layers_verified":False,
             "note":"Collection convention and linear encoding are supported by product documentation and asset tags; scene-specific calibration auxiliary layers/processing report are not independently audited."},
          "bands":summaries,"all_four_band_common_valid_circle_pixels":int(common.sum()),
          "all_four_band_common_valid_circle_fraction":float(common.sum()/max(1,circle.sum())),
          "output":{"geotiff":out,"band_count":8,"bands":names,
             "outside_circle":"NODATA","format":"GeoTIFF EPSG:32630; native grid; QGIS/QField"},
          "readiness":{"real_data_downloaded":True,"circular_aoi_mask_applied":True,
             "linear_radiometry_tag_verified":linear_tags_verified,
             "gamma0_product_convention_documented":True,
             "scene_specific_calibration_auxiliary_audit_complete":False,
             "temporal_anomaly_scoring_performed":False,"gps_candidates_created":False,
             "next_gate":"Complete scene-specific RTC processing/geolocation QA and temporal comparability checks before anomaly scoring."},
          "integrity":{"synthetic_data_used":False,"coordinates_fabricated":False,
             "leak_confirmed":False,"main_modified":False,"commerce_modified":False,
             "production_deployed":False}}
        Path("v843-abobo-circular-radiometry-report.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
        print(json.dumps({"status":"V843_CIRCULAR_AOI_AND_RADIOMETRY_AUDIT_COMPLETE",
            "aoi":report["aoi"],"radiometry":report["radiometry"],
            "common_valid_circle_pixels":report["all_four_band_common_valid_circle_pixels"],
            "readiness":report["readiness"]},indent=2))
    finally:
        for scene in opened.values():
            for ds in scene.values(): ds.close()

if __name__=="__main__":
    main()
