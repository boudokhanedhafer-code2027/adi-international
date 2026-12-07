#!/usr/bin/env python3
"""Read-only raster pixel QA around one supplied WGS84 point.

Reads small windows from public Sentinel-1 RTC and Sentinel-2 L2A COG assets.
No leak inference, candidate GPS, map marker, or production edits.
"""
import json
import math
import sys
from datetime import datetime, timezone

import numpy as np
import planetary_computer
from pystac_client import Client
import rasterio
from rasterio.windows import Window
from rasterio.warp import transform

LAT, LON = 35.629417, 10.787255
ROOT = "https://planetarycomputer.microsoft.com/api/stac/v1"
OUT = "v813-point-raster-pixel-qa-35629417-10787255.json"
START = "2026-10-01T00:00:00Z"
END = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
POINT = {"type": "Point", "coordinates": [LON, LAT]}
REQUIRED_S2_BANDS = ("B02", "B03", "B04", "B08", "SCL")


def finite_stats(a):
    x = np.asarray(a, dtype="float64")
    x = x[np.isfinite(x)]
    if x.size == 0:
        return {"valid_pixels": 0}
    return {
        "valid_pixels": int(x.size),
        "min": float(np.min(x)),
        "p05": float(np.percentile(x, 5)),
        "median": float(np.median(x)),
        "mean": float(np.mean(x)),
        "p95": float(np.percentile(x, 95)),
        "max": float(np.max(x)),
    }


def sentinel1_group_key(properties):
    """Return a hashable, deterministic key even for nested STAC JSON arrays."""
    polarizations = properties.get("sar:polarizations") or []
    polarization_key = json.dumps(
        polarizations, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return (
        properties.get("platform"),
        properties.get("sat:relative_orbit"),
        properties.get("sar:instrument_mode"),
        polarization_key,
    )


def select_distinct_date_pair(items):
    """Select two newest acquisitions from one compatible group on distinct UTC dates."""
    groups = {}
    for item in items:
        groups.setdefault(sentinel1_group_key(item.properties), []).append(item)
    for key, group in groups.items():
        ordered = sorted(
            group,
            key=lambda item: item.datetime or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )
        selected = []
        seen_dates = set()
        for item in ordered:
            if item.datetime is None:
                continue
            acquisition_date = item.datetime.astimezone(timezone.utc).date()
            if acquisition_date in seen_dates:
                continue
            selected.append(item)
            seen_dates.add(acquisition_date)
            if len(selected) == 2:
                return key, selected
    return None


def point_to_pixel(dataset, lon=LON, lat=LAT):
    """Transform WGS84 lon/lat into the raster CRS before calculating row/column."""
    if dataset.crs is None:
        raise ValueError("Raster has no CRS; cannot transform the WGS84 point")
    xs, ys = transform("EPSG:4326", dataset.crs, [float(lon)], [float(lat)])
    x, y = float(xs[0]), float(ys[0])
    if not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError(f"Coordinate transform returned non-finite values: x={x}, y={y}")
    row, col = dataset.index(x, y)
    if row < 0 or col < 0 or row >= dataset.height or col >= dataset.width:
        raise ValueError(
            "WGS84 point is outside this raster after CRS transformation "
            f"(lon={lon}, lat={lat}, x={x}, y={y}, row={row}, col={col}, "
            f"raster={dataset.width}x{dataset.height}, crs={dataset.crs})"
        )
    return int(row), int(col), x, y


def read_window(asset, label, radius=2):
    signed = planetary_computer.sign(asset)
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
        with rasterio.open(signed.href) as ds:
            row, col, x, y = point_to_pixel(ds)
            c0, r0 = max(0, col - radius), max(0, row - radius)
            c1, r1 = min(ds.width, col + radius + 1), min(ds.height, row + radius + 1)
            if c1 <= c0 or r1 <= r0:
                raise ValueError(f"{label}: computed pixel window is empty")
            win = Window(c0, r0, c1 - c0, r1 - r0)
            arr = ds.read(1, window=win, masked=True).astype("float64")
            vals = arr.filled(np.nan)
            if ds.nodata is not None:
                vals[vals == ds.nodata] = np.nan
            samples = [
                [float(v) if np.isfinite(v) else None for v in line]
                for line in vals.tolist()
            ]
            return {
                "asset": label,
                "crs": str(ds.crs),
                "resolution": list(ds.res),
                "raster_size": [ds.width, ds.height],
                "point_row_col": [row, col],
                "point_xy_in_raster_crs": [x, y],
                "window": {
                    "row_off": int(r0),
                    "col_off": int(c0),
                    "height": int(r1 - r0),
                    "width": int(c1 - c0),
                },
                "nodata": ds.nodata,
                "dtype": str(ds.dtypes[0]),
                "scale": ds.scales[0] if ds.scales else None,
                "offset": ds.offsets[0] if ds.offsets else None,
                "stats": finite_stats(vals),
                "samples": samples,
            }


def search(collection, query):
    cat = Client.open(ROOT)
    return list(
        cat.search(
            collections=[collection],
            intersects=POINT,
            datetime=f"{START}/{END}",
            query=query,
            max_items=100,
        ).items()
    )


def main():
    report = {
        "project": "ADI WATER LEAK FINDER",
        "module": "V8.13 actual raster point-window QA",
        "point_wgs84": {"latitude": LAT, "longitude": LON, "crs": "EPSG:4326"},
        "date_range_utc": [START, END],
        "catalogue": ROOT,
        "interpretation": [
            "Actual raster pixels are sampled in small windows around the supplied point.",
            "Pixel values are observations, not evidence of a leak or buried infrastructure.",
            "No leak score, candidate GPS, or map marker is generated.",
            "S1 and S2 values are not directly interchangeable; acquisition geometry, masks and processing metadata matter.",
        ],
        "collections": [],
    }

    # Sentinel-1: two dates must share platform, relative orbit, mode and polarization metadata.
    try:
        items = search("sentinel-1-rtc", {"sat:orbit_state": {"eq": "descending"}})
        items.sort(
            key=lambda i: i.datetime or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )
        pair = select_distinct_date_pair(items)
        if not pair:
            raise RuntimeError(
                "No two distinct UTC acquisition dates share platform/orbit/mode/polarizations"
            )
        _, group = pair
        rows = []
        for item in group:
            bands = {}
            for name in ("vv", "vh"):
                if name in item.assets:
                    bands[name] = read_window(item.assets[name], name)
            rows.append(
                {
                    "item_id": item.id,
                    "datetime": item.datetime.isoformat() if item.datetime else None,
                    "platform": item.properties.get("platform"),
                    "relative_orbit": item.properties.get("sat:relative_orbit"),
                    "orbit_state": item.properties.get("sat:orbit_state"),
                    "polarizations": item.properties.get("sar:polarizations") or [],
                    "bands": bands,
                }
            )
        first_properties = group[0].properties
        report["collections"].append(
            {
                "collection": "sentinel-1-rtc",
                "status": "PIXEL_WINDOWS_READ",
                "pair_key": {
                    "platform": first_properties.get("platform"),
                    "relative_orbit": first_properties.get("sat:relative_orbit"),
                    "instrument_mode": first_properties.get("sar:instrument_mode"),
                    "polarizations": first_properties.get("sar:polarizations") or [],
                },
                "acquisitions": rows,
            }
        )
    except Exception as exc:
        report["collections"].append(
            {
                "collection": "sentinel-1-rtc",
                "status": "RASTER_READ_ERROR",
                "error": type(exc).__name__ + ": " + str(exc),
            }
        )

    # Sentinel-2: test every low-cloud candidate and skip a scene if any required
    # band does not cover the transformed point. Never clamp an outside point.
    try:
        items = search("sentinel-2-l2a", {"eo:cloud_cover": {"lt": 30}})
        items.sort(
            key=lambda i: (
                i.properties.get("eo:cloud_cover", 100),
                -(i.datetime.timestamp() if i.datetime else 0),
            )
        )
        selected, bands, failures = None, None, []
        for item in items:
            candidate = {}
            try:
                missing = [name for name in REQUIRED_S2_BANDS if name not in item.assets]
                if missing:
                    raise RuntimeError("Scene is missing required assets: " + ", ".join(missing))
                for name in REQUIRED_S2_BANDS:
                    candidate[name] = read_window(item.assets[name], name)
                selected, bands = item, candidate
                break
            except Exception as exc:
                failures.append(
                    {"item_id": item.id, "error": type(exc).__name__ + ": " + str(exc)}
                )
        if selected is None:
            raise RuntimeError(
                "No Sentinel-2 candidate had all required assets covering the transformed point; "
                + json.dumps(failures[:5], ensure_ascii=False)
            )
        report["collections"].append(
            {
                "collection": "sentinel-2-l2a",
                "status": "PIXEL_WINDOWS_READ",
                "item_id": selected.id,
                "datetime": selected.datetime.isoformat() if selected.datetime else None,
                "platform": selected.properties.get("platform"),
                "scene_cloud_cover_percent": selected.properties.get("eo:cloud_cover"),
                "bands": bands,
                "scl_note": (
                    "SCL categorical codes are raw samples; interpret using "
                    "Sentinel-2 L2A class definitions."
                ),
                "skipped_scenes": failures[:10],
            }
        )
    except Exception as exc:
        report["collections"].append(
            {
                "collection": "sentinel-2-l2a",
                "status": "RASTER_READ_ERROR",
                "error": type(exc).__name__ + ": " + str(exc),
            }
        )

    report["overall_status"] = (
        "PIXEL_QA_COMPLETED"
        if any(item.get("status") == "PIXEL_WINDOWS_READ" for item in report["collections"])
        else "NO_PIXEL_WINDOWS_READ"
    )
    with open(OUT, "w", encoding="utf-8") as output:
        json.dump(report, output, ensure_ascii=False, indent=2, allow_nan=False)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    return 0 if report["overall_status"] == "PIXEL_QA_COMPLETED" else 1


if __name__ == "__main__":
    sys.exit(main())
