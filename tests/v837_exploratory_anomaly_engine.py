#!/usr/bin/env python3
"""ADI Water Leak Finder V8.37 exploratory anomaly-zone engine.

This tool ranks unusual raster patches for later field screening. It does not
identify leaks, pipes, valves, or buried metal. Coordinates are derived only
from a supplied raster CRS/affine transform; no coordinates are invented.
"""
import argparse
import json
import math
from pathlib import Path

import numpy as np
import rasterio
from rasterio.features import shapes
from rasterio.transform import xy
from rasterio.warp import transform as transform_coords
from scipy import ndimage

VERSION = "V8.37"
THRESHOLD = 3.0


def robust_zscore(array):
    valid = np.isfinite(array)
    values = array[valid]
    if values.size < 20:
        raise ValueError("At least 20 valid pixels are required per band")
    median = float(np.median(values))
    mad = float(np.median(np.abs(values - median)))
    scale = 1.4826 * mad
    if scale <= 1e-12:
        scale = float(np.std(values))
    if scale <= 1e-12:
        return np.zeros(array.shape, dtype=np.float32)
    out = np.zeros(array.shape, dtype=np.float32)
    out[valid] = (array[valid] - median) / scale
    return out


def analyze_arrays(arrays, transform, crs, source_metadata=None, threshold=THRESHOLD):
    """Analyze already co-registered arrays; no resampling or reprojection."""
    if len(arrays) < 2:
        raise ValueError("At least two co-registered evidence bands are required")
    shape = arrays[0].shape
    if any(a.shape != shape for a in arrays):
        raise ValueError("Band dimensions differ; alignment cannot be assumed")
    if crs is None:
        raise ValueError("A declared raster CRS is mandatory for map coordinates")
    valid = np.logical_and.reduce([np.isfinite(a) for a in arrays])
    if int(valid.sum()) < 20:
        raise ValueError("Insufficient common valid pixels")
    z = [robust_zscore(a) for a in arrays]
    # A pixel is anomalous when at least two independent input bands are
    # individually unusual. This is a screening rule, not a leak classifier.
    votes = np.sum([np.abs(v) >= threshold for v in z], axis=0)
    mask = valid & (votes >= 2)
    labels, count = ndimage.label(mask, structure=np.ones((3, 3), dtype=int))
    candidates = []
    for label_id in range(1, count + 1):
        rr, cc = np.where(labels == label_id)
        if len(rr) < 2:
            continue
        row_c, col_c = float(np.mean(rr)), float(np.mean(cc))
        x, y = xy(transform, row_c, col_c, offset="center")
        lon, lat = transform_coords(crs, "EPSG:4326", [x], [y])
        strength = float(np.mean([np.abs(v[rr, cc]) for v in z]))
        candidates.append({
            "pixel_count": int(len(rr)),
            "row_col_centroid": [row_c, col_c],
            "map_xy": [float(x), float(y)],
            "longitude": float(lon[0]),
            "latitude": float(lat[0]),
            "pixel_resolution_map_units": [
                float(math.hypot(transform.a, transform.d)),
                float(math.hypot(transform.b, transform.e))
            ],
            "mean_absolute_robust_z": strength,
            "votes_required": 2,
            "geometry": {
                "type": "Point",
                "coordinates": [float(lon[0]), float(lat[0])]
            }
        })
    candidates.sort(key=lambda c: (-c["mean_absolute_robust_z"], -c["pixel_count"]))
    features = []
    for i, c in enumerate(candidates, 1):
        props = {k: v for k, v in c.items() if k not in ("geometry",)}
        props.update({
            "candidate_id": f"ADI-SUS-{i:04d}",
            "status": "EXPLORATORY_ANOMALY_ZONE",
            "field_check": "REQUIRED",
            "leak_confirmed": False,
            "gps_accuracy_m": None,
            "coordinate_note": "Raster-derived map coordinate only; absolute horizontal accuracy not independently certified.",
            "score_type": "mean absolute robust z-score; not probability"
        })
        features.append({"type": "Feature", "geometry": c["geometry"], "properties": props})
    return {
        "type": "FeatureCollection",
        "name": "ADI_WATER_LEAK_FINDER_V8_37_EXPLORATORY",
        "metadata": {
            "version": VERSION,
            "source": source_metadata or {},
            "crs": str(crs),
            "threshold_robust_z": threshold,
            "input_band_count": len(arrays),
            "common_valid_pixels": int(valid.sum()),
            "anomalous_pixels": int(mask.sum()),
            "candidate_count": len(features),
            "interpretation": "Exploratory surface-data anomalies only; not evidence of a leak, pipe, valve, or buried metal.",
            "coordinate_policy": "Coordinates are computed from valid raster pixels and the declared affine transform. No GPS points are fabricated.",
            "geolocation_limit": "No independent ground-control accuracy is asserted. GPS field-navigation suitability must be assessed against source geolocation metadata and local conditions.",
            "swarm_policy": "Regional magnetic context is not used to create local point candidates."
        },
        "features": features
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("input", help="Co-registered multiband GeoTIFF")
    parser.add_argument("--output", default="v837-exploratory-candidates.geojson")
    parser.add_argument("--threshold", type=float, default=THRESHOLD)
    args = parser.parse_args()
    with rasterio.open(args.input) as ds:
        if ds.count < 2:
            raise SystemExit("STOP: multiband input with at least two bands required")
        arrays = [ds.read(i, masked=True).filled(np.nan).astype(np.float32)
                  for i in range(1, ds.count + 1)]
        report = analyze_arrays(
            arrays, ds.transform, ds.crs,
            {"input_file": Path(args.input).name, "driver": ds.driver,
             "width": ds.width, "height": ds.height, "bands": ds.count,
             "nodata": ds.nodata},
            args.threshold
        )
    Path(args.output).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report["metadata"], indent=2))
    print(f"GeoJSON written: {args.output}")


if __name__ == "__main__":
    main()
