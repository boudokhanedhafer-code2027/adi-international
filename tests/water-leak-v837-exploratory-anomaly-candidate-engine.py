#!/usr/bin/env python3
"""V8.37 exploratory anomaly engine for georeferenced raster stacks.

Outputs are screening leads only. They are not leak detections or certified survey points.
"""
import argparse, csv, json, math
from pathlib import Path
import numpy as np
import rasterio
from rasterio.transform import xy
from scipy.ndimage import median_filter, maximum_filter

def analyse(path, outdir, threshold=3.5, min_separation_px=3):
    path, outdir = Path(path), Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    with rasterio.open(path) as ds:
        if ds.crs is None:
            raise ValueError("Raster has no CRS; GPS output is prohibited.")
        if ds.transform is None or ds.transform.is_identity:
            raise ValueError("Raster has no usable affine geotransform.")
        if ds.width < 7 or ds.height < 7:
            raise ValueError("Raster too small for local anomaly screening.")
        data = ds.read(masked=True).astype("float64")
        transform, crs = ds.transform, ds.crs
        bounds = list(ds.bounds)
        nodata_mask = np.any(np.ma.getmaskarray(data), axis=0)
        bands = data.filled(np.nan)
    per_band = []
    valid_all = ~nodata_mask
    for band in bands:
        valid = np.isfinite(band) & valid_all
        safe = np.where(valid, band, np.nan)
        # Fill masked cells with global valid median only for filtering; exclude them afterwards.
        global_med = float(np.nanmedian(safe))
        work = np.where(valid, safe, global_med)
        local_med = median_filter(work, size= nine(), mode="nearest")
        abs_dev = np.abs(work - local_med)
        local_mad = median_filter(abs_dev, size=9, mode="nearest") * 1.4826
        global_scale = float(np.nanmedian(np.abs(safe - global_med)) * 1.4826)
        scale = np.maximum(local_mad, max(global_scale * 0.05, 1e-9))
        z = (work - local_med) / scale
        z[~valid] = np.nan
        per_band.append(z)
    stack = np.stack(per_band)
    score = np.sqrt(np.nanmean(stack * stack, axis=0))
    score[~valid_all] = np.nan
    finite = np.isfinite(score)
    # Local maxima avoid exporting every pixel from one contiguous anomaly patch.
    peaks = finite & (score >= threshold) & (score == maximum_filter(np.nan_to_num(score, nan=-1e9), size=3, mode="nearest"))
    rows, cols = np.where(peaks)
    ranked = sorted(zip(rows.tolist(), cols.tolist()), key=lambda rc: float(score[rc]), reverse=True)
    chosen = []
    for r, c in ranked:
        if all((r-r0)**2 + (c-c0)**2 >= min_separation_px**2 for r0,c0 in chosen):
            chosen.append((r,c))
    features, records = [], []
    for idx, (r,c) in enumerate(chosen, 1):
        x, y = xy(transform, r, c, offset="center")
        pid = f"ADI-SUS-{idx:04d}"
        pixel_diag = math.hypot(transform.a, transform.e) if transform.b == 0 and transform.d == 0 else None
        props = {
            "id": pid, "status": "EXPLORATORY_ANOMALY_ZONE",
            "score": round(float(score[r,c]), 4), "threshold": threshold,
            "raster": path.name, "band_count": int(len(bands)),
            "row": int(r), "column": int(c), "crs": crs.to_string(),
            "pixel_diagonal_map_units": round(pixel_diag, 4) if pixel_diag is not None else None,
            "position_quality": "raster_georeferenced_only",
            "survey_accuracy": "NOT_INDEPENDENTLY_ESTABLISHED",
            "field_verification_required": True,
            "leak_confirmed": False
        }
        features.append({"type":"Feature","geometry":{"type":"Point","coordinates":[float(x),float(y)]},"properties":props})
        records.append({**props, "x":float(x), "y":float(y)})
    geojson={"type":"FeatureCollection","name":"ADI exploratory anomaly screening","crs":{"type":"name","properties":{"name":crs.to_string()}},"features":features}
    (outdir/"adi_suspects.geojson").write_text(json.dumps(geojson,indent=2),encoding="utf-8")
    (outdir/"adi_suspects.json").write_text(json.dumps({"source_raster":str(path),"crs":crs.to_string(),"bounds":bounds,"candidate_count":len(records),"candidates":records,"interpretation":"Exploratory raster anomalies only; not evidence of a leak, pipe, valve or buried metal."},indent=2),encoding="utf-8")
    with (outdir/"adi_suspects.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=list(records[0]) if records else ["id","status","score","crs","survey_accuracy"])
        w.writeheader(); w.writerows(records)
    return {"candidate_count":len(records),"crs":crs.to_string(),"output_files":["adi_suspects.geojson","adi_suspects.json","adi_suspects.csv"]}

def nine(): return 9

def self_test():
    import tempfile
    from rasterio.transform import from_origin
    with tempfile.TemporaryDirectory() as td:
        src=Path(td)/"fixture.tif"
        arr=np.zeros((1,41,41),dtype="float32")
        arr[0,20,20]=25.0
        with rasterio.open(src,"w",driver="GTiff",height=41,width=41,count=1,dtype="float32",crs="EPSG:32630",transform=from_origin(400000,600000,10,10),nodata=-9999) as ds:
            ds.write(arr)
        result=analyse(src,Path(td)/"out",threshold=3.0)
        gj=json.loads((Path(td)/"out"/"adi_suspects.geojson").read_text())
        assert result["candidate_count"] >= 1, result
        feat=gj["features"][0]
        assert feat["properties"]["id"]=="ADI-SUS-0001"
        assert feat["properties"]["survey_accuracy"]=="NOT_INDEPENDENTLY_ESTABLISHED"
        assert feat["geometry"]["coordinates"] == [400205.0,599795.0], feat["geometry"]["coordinates"]
        print(json.dumps({"test":"PASS","synthetic_fixture_only":True,"candidate_count":result["candidate_count"],"first_candidate":feat},indent=2))
if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--input"); p.add_argument("--outdir",default="v837-output")
    p.add_argument("--threshold",type=float,default=3.5); p.add_argument("--self-test",action="store_true")
    a=p.parse_args()
    if a.self_test: self_test()
    elif a.input: print(json.dumps(analyse(a.input,a.outdir,a.threshold),indent=2))
    else: p.error("Provide --input for a real raster or --self-test for the synthetic test.")
