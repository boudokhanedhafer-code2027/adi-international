#!/usr/bin/env python3
"""Read-only Sentinel-2 L2A and Landsat C2 L2 asset preflight for Abobo.

Only inspects signed COG assets and small pilot-centre windows. It does not
perform cross-sensor arithmetic, calibration, co-registration, resampling,
leak inference, or GPS candidate generation.
"""
from __future__ import annotations
import json
from datetime import datetime, timezone
import numpy as np
import planetary_computer
import rasterio
import requests
from pystac import Item
from rasterio.windows import Window
from rasterio.transform import Affine
from rasterio.warp import Resampling, reproject, transform as transform_coords

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1"
LON, LAT = -4.020, 5.416
COLLECTION_CONFIG = {
    "sentinel-2-l2a": {
        "assets": ["B04", "B08", "B11", "SCL"],
        "expected_resolution_m": {"B04": 10, "B08": 10, "B11": 20, "SCL": 20},
        "max_cloud_cover": 35,
        "max_scenes": 4,
    },
    "landsat-c2-l2": {
        "assets": ["red", "nir08", "lwir11", "qa_pixel", "qa_radsat"],
        "expected_resolution_m": {},
        "max_cloud_cover": 60,
        "max_scenes": 4,
    },
}
DATE_START = "2025-01-01T00:00:00Z"
DATE_END = "2026-12-08T23:59:59Z"
PILOT_BBOX = [-4.05, 5.35, -3.95, 5.45]
WINDOW_SIZE = 64
def sample_asset(href: str, name: str) -> dict:
    result = {"asset": name, "status": "NOT_CHECKED"}
    try:
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
            with rasterio.open(href) as ds:
                xx, yy = transform_coords("EPSG:4326", ds.crs, [LON], [LAT])
                row, col = ds.index(xx[0], yy[0])
                if not (0 <= row < ds.height and 0 <= col < ds.width):
                    return {**result, "status": "PILOT_CENTRE_OUTSIDE_ASSET"}
                width, height = min(WINDOW_SIZE, ds.width), min(WINDOW_SIZE, ds.height)
                c0 = max(0, min(col - width // 2, ds.width - width))
                r0 = max(0, min(row - height // 2, ds.height - height))
                arr = ds.read(1, window=Window(c0, r0, width, height), masked=True)
                values = np.asarray(arr.compressed())
                unique_values, unique_counts = np.unique(values, return_counts=True)
                value_histogram = {str(int(v)): int(c) for v, c in zip(unique_values, unique_counts)}
                qa_interpretation = None
                if name == "SCL":
                    scl_names = {
                        0: "no_data", 1: "saturated_or_defective", 2: "dark_area_pixels",
                        3: "cloud_shadows", 4: "vegetation", 5: "bare_soils",
                        6: "water", 7: "cloud_low_probability_or_unclassified",
                        8: "cloud_medium_probability", 9: "cloud_high_probability",
                        10: "thin_cirrus", 11: "snow_or_ice"
                    }
                    qa_interpretation = {
                        scl_names.get(int(v), f"class_{int(v)}"): int(c)
                        for v, c in zip(unique_values, unique_counts)
                    }
                elif name == "qa_pixel":
                    bit_names = {
                        "dilated_cloud": 1, "cirrus": 2, "cloud": 3,
                        "cloud_shadow": 4, "snow": 5, "clear": 6, "water": 7
                    }
                    qa_interpretation = {
                        flag: int(np.count_nonzero((values.astype(np.uint16) & (1 << bit)) != 0))
                        for flag, bit in bit_names.items()
                    }
                elif name == "qa_radsat":
                    qa_interpretation = {"nonzero_saturated_pixels": int(np.count_nonzero(values != 0))}
                result.update({
                    "status": "OPEN_AND_READ_OK",
                    "driver": ds.driver,
                    "crs": str(ds.crs) if ds.crs else None,
                    "width": ds.width, "height": ds.height,
                    "dtype": ds.dtypes[0] if ds.count else None,
                    "nodata": ds.nodata,
                    "transform": list(ds.transform)[:6],
                    "pixel_size": [abs(ds.transform.a), abs(ds.transform.e)],
                    "pilot_pixel": {"row": row, "col": col},
                    "sample_shape": [height, width],
                    "valid_sample_pixels": int(values.size),
                    "sample_unique_values": [int(v) for v in unique_values[:32]] if name == "SCL" or name.startswith("qa_") else None,
                    "sample_value_histogram": value_histogram if name == "SCL" or name.startswith("qa_") else None,
                    "qa_interpretation_counts": qa_interpretation,
                    "sample_min": float(values.min()) if values.size else None,
                    "sample_max": float(values.max()) if values.size else None,
                    "scale": ds.scales[0] if ds.scales else None,
                    "offset": ds.offsets[0] if ds.offsets else None,
                })
    except Exception as exc:
        result.update({"status": "OPEN_FAILED", "error": f"{type(exc).__name__}: {exc}"})
    return result

def inspect_product_metadata(item, collection: str) -> dict:
    asset_name = "product-metadata" if collection == "sentinel-2-l2a" else "mtl.json"
    asset = item.assets.get(asset_name)
    if asset is None:
        return {"status": "METADATA_ASSET_MISSING", "asset": asset_name}
    try:
        response = requests.get(asset.href, timeout=60)
        response.raise_for_status()
        if collection == "landsat-c2-l2":
            payload = response.json()
            found = {}
            wanted = (
                "REFLECTANCE_MULT", "REFLECTANCE_ADD",
                "TEMPERATURE_MULT", "TEMPERATURE_ADD",
                "K1_CONSTANT", "K2_CONSTANT",
                "SUN_ELEVATION", "DATE_ACQUIRED",
                "PROCESSING_LEVEL", "COLLECTION_NUMBER",
                "LANDSAT_PRODUCT_ID", "SPACECRAFT_ID"
            )
            def walk(obj, prefix=""):
                if isinstance(obj, dict):
                    for key, value in obj.items():
                        key_text = str(key)
                        path = f"{prefix}.{key_text}" if prefix else key_text
                        if any(term in key_text.upper() for term in wanted):
                            found[path] = value
                        walk(value, path)
                elif isinstance(obj, list):
                    for i, value in enumerate(obj):
                        walk(value, f"{prefix}[{i}]")
            walk(payload)
            return {"status": "READ_OK", "asset": asset_name, "selected_metadata": found}
        import xml.etree.ElementTree as ET
        root = ET.fromstring(response.content)
        selected = {}
        boa_offsets = []
        for node in root.iter():
            tag = node.tag.rsplit("}", 1)[-1]
            if tag == "BOA_ADD_OFFSET":
                boa_offsets.append({
                    "band_id": node.attrib.get("band_id"),
                    "value": (node.text or "").strip()
                })
            elif any(term in tag.upper() for term in ("QUANTIFICATION_VALUE", "RADIO_ADD_OFFSET", "PROCESSING_BASELINE", "PRODUCT_START_TIME")):
                selected[tag] = (node.text or "").strip()
        selected["BOA_ADD_OFFSET_ENTRIES"] = boa_offsets
        return {"status": "READ_OK", "asset": asset_name, "selected_metadata": selected}
    except Exception as exc:
        return {"status": "READ_FAILED", "asset": asset_name, "error": f"{type(exc).__name__}: {exc}"}

def evaluate_radiometry_metadata(collection: str, metadata_result: dict) -> dict:
    if metadata_result.get("status") != "READ_OK":
        return {"status": "NOT_AVAILABLE", "validated": False}
    values = metadata_result.get("selected_metadata", {})
    if collection == "sentinel-2-l2a":
        try:
            quant = float(values.get("BOA_QUANTIFICATION_VALUE"))
            offsets = values.get("BOA_ADD_OFFSET_ENTRIES", [])
            offset_by_band = {
                str(x.get("band_id")): float(x["value"])
                for x in offsets
                if x.get("band_id") is not None and x.get("value") not in (None, "")
            }
            required_band_offsets = {band: offset_by_band.get(band) for band in ("3", "7")}
            offset_values = [float(x["value"]) for x in offsets if x.get("value") not in (None, "")]
            ok = (
                abs(quant - 10000.0) < 1e-9
                and all(v is not None and abs(v + 1000.0) < 1e-9
                        for v in required_band_offsets.values())
                and bool(values.get("PROCESSING_BASELINE"))
            )
            return {
                "status": "EXPECTED_METADATA_PARAMETERS_PRESENT" if ok else "METADATA_PARAMETERS_REQUIRE_REVIEW",
                "validated": False,
                "metadata_consistent_with_expected_baseline": ok,
                "processing_baseline": values.get("PROCESSING_BASELINE"),
                "boa_quantification_value": quant,
                "boa_add_offset_values_found": offset_values,
                "required_band_offsets_B04_B08": required_band_offsets,
                "note": "Metadata parameter presence/consistency only; no independent radiometric validation performed."
            }
        except Exception as exc:
            return {"status": "METADATA_PARSE_INCOMPLETE", "validated": False, "error": str(exc)}
    try:
        selected = values
        reflectance_mult = [
            float(v) for k, v in selected.items()
            if "LEVEL2_SURFACE_REFLECTANCE_PARAMETERS.REFLECTANCE_MULT_BAND_" in k
        ]
        reflectance_add = [
            float(v) for k, v in selected.items()
            if "LEVEL2_SURFACE_REFLECTANCE_PARAMETERS.REFLECTANCE_ADD_BAND_" in k
        ]
        thermal_mult = [
            float(v) for k, v in selected.items()
            if "LEVEL2_SURFACE_TEMPERATURE_PARAMETERS.TEMPERATURE_MULT_BAND_ST_B10" in k
        ]
        thermal_add = [
            float(v) for k, v in selected.items()
            if "LEVEL2_SURFACE_TEMPERATURE_PARAMETERS.TEMPERATURE_ADD_BAND_ST_B10" in k
        ]
        ok = (
            len(reflectance_mult) == 7 and all(abs(x - 0.0000275) < 1e-12 for x in reflectance_mult)
            and len(reflectance_add) == 7 and all(abs(x + 0.2) < 1e-12 for x in reflectance_add)
            and thermal_mult == [0.00341802] and thermal_add == [149.0]
        )
        return {
            "status": "EXPECTED_METADATA_PARAMETERS_PRESENT" if ok else "METADATA_PARAMETERS_REQUIRE_REVIEW",
            "validated": False,
            "metadata_consistent_with_expected_c2_l2_values": ok,
            "surface_reflectance_multipliers": reflectance_mult,
            "surface_reflectance_additive_offsets": reflectance_add,
            "surface_temperature_multiplier": thermal_mult,
            "surface_temperature_additive_offset_kelvin": thermal_add,
            "note": "Metadata parameter presence/consistency only; no independent radiometric validation performed."
        }
    except Exception as exc:
        return {"status": "METADATA_PARSE_INCOMPLETE", "validated": False, "error": str(exc)}


def _read_native_window(href: str):
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
        with rasterio.open(href) as ds:
            xx, yy = transform_coords("EPSG:4326", ds.crs, [LON], [LAT])
            row, col = ds.index(xx[0], yy[0])
            if not (0 <= row < ds.height and 0 <= col < ds.width):
                raise ValueError("pilot centre outside asset")
            width, height = min(WINDOW_SIZE, ds.width), min(WINDOW_SIZE, ds.height)
            c0 = max(0, min(col - width // 2, ds.width - width))
            r0 = max(0, min(row - height // 2, ds.height - height))
            win = Window(c0, r0, width, height)
            data = ds.read(1, window=win, masked=True)
            return data, {"crs": str(ds.crs), "transform": list(ds.window_transform(win))[:6],
                          "shape": [height, width], "dtype": ds.dtypes[0], "nodata": ds.nodata}

def _stats(values: np.ndarray) -> dict:
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return {"count": 0, "min": None, "max": None, "mean": None}
    return {"count": int(finite.size), "min": float(finite.min()),
            "max": float(finite.max()), "mean": float(finite.mean())}


def _read_scl_on_band_window(item, band_grid: dict) -> np.ndarray:
    """Nearest-neighbour SCL QA lookup on a spectral band's native window grid.

    Only the categorical mask is mapped to the 10 m grid. Reflectance data are
    never resampled. The operation uses both assets' CRS and affine transforms.
    """
    asset = item.assets.get("SCL")
    if asset is None:
        raise ValueError("missing Sentinel-2 SCL asset")
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
        with rasterio.open(asset.href) as ds:
            xx, yy = transform_coords("EPSG:4326", ds.crs, [LON], [LAT])
            row, col = ds.index(xx[0], yy[0])
            if not (0 <= row < ds.height and 0 <= col < ds.width):
                raise ValueError("pilot centre outside SCL asset")
            width, height = min(WINDOW_SIZE, ds.width), min(WINDOW_SIZE, ds.height)
            c0 = max(0, min(col - width // 2, ds.width - width))
            r0 = max(0, min(row - height // 2, ds.height - height))
            win = Window(c0, r0, width, height)
            source = ds.read(1, window=win, masked=True)
            source_data = np.asarray(source.filled(0), dtype=np.uint8)
            aligned = np.zeros(tuple(band_grid["shape"]), dtype=np.uint8)
            reproject(
                source=source_data,
                destination=aligned,
                src_transform=ds.window_transform(win),
                src_crs=ds.crs,
                src_nodata=0,
                dst_transform=Affine(*band_grid["transform"]),
                dst_crs=band_grid["crs"],
                dst_nodata=0,
                resampling=Resampling.nearest,
            )
            return aligned


def scaled_value_qa(item, collection: str, metadata_result: dict | None = None) -> dict:
    """Apply acquisition metadata scale/offset to small native samples; never mix sensors."""
    try:
        metadata = (metadata_result or {}).get("selected_metadata", {})
        if (metadata_result or {}).get("status") != "READ_OK":
            return {"status": "SCALED_SAMPLE_VALUES_NOT_COMPUTED_METADATA_UNAVAILABLE",
                    "radiometric_validation": "NOT_VALIDATED"}
        if collection == "sentinel-2-l2a":
            quant = float(metadata.get("BOA_QUANTIFICATION_VALUE"))
            offsets = {
                str(x.get("band_id")): float(x["value"])
                for x in metadata.get("BOA_ADD_OFFSET_ENTRIES", [])
                if x.get("band_id") is not None and x.get("value") not in (None, "")
            }
            band_ids = {"B04": "3", "B08": "7"}
            if quant <= 0 or any(band_ids[b] not in offsets for b in band_ids):
                return {"status": "SCALED_SAMPLE_VALUES_NOT_COMPUTED_METADATA_INCOMPLETE",
                        "required_band_ids": band_ids, "available_offset_band_ids": sorted(offsets),
                        "radiometric_validation": "NOT_VALIDATED"}
            out = {"status": "SCALED_SAMPLE_VALUES_COMPUTED", "sensor": "Sentinel-2 L2A",
                   "quantification_value": quant,
                   "metadata_band_offsets": {band: offsets[bid] for band, bid in band_ids.items()}}
            for band in ("B04", "B08"):
                asset = item.assets.get(band)
                if asset is None:
                    raise ValueError(f"missing asset {band}")
                raw, grid = _read_native_window(asset.href)
                dn = np.asarray(raw.filled(0), dtype=np.float64)
                valid = (~np.ma.getmaskarray(raw)) & (dn != 0)
                offset = offsets[band_ids[band]]
                reflectance = (dn + offset) / quant
                scl_on_grid = _read_scl_on_band_window(item, grid)
                # Keep only SCL surface classes: vegetation, bare soil, water.
                # All cloud, shadow, cirrus, snow, defective, dark and no-data
                # categories are conservatively excluded from this local QA.
                scl_clear = np.isin(scl_on_grid, (4, 5, 6))
                qa_valid = valid & scl_clear & np.isfinite(reflectance)
                out[band] = {
                    "native_grid": grid,
                    "formula": f"(DN + {offset}) / {quant}",
                    "valid_nonfill_sample_pixels": int(valid.sum()),
                    "raw_dn_stats_before_scl_mask": _stats(dn[valid]),
                    "scl_aligned_surface_pixels": int(scl_clear.sum()),
                    "scl_masked_valid_pixels": int(qa_valid.sum()),
                    "scl_masked_fraction_of_valid_pixels": (
                        float(qa_valid.sum() / valid.sum()) if valid.sum() else None
                    ),
                    "scaled_surface_reflectance_unmasked": _stats(reflectance[valid]),
                    "scaled_surface_reflectance_scl_masked": _stats(reflectance[qa_valid]),
                    "scl_masked_reflectance_gt_1_fraction": (
                        float(np.count_nonzero(reflectance[qa_valid] > 1.0) / qa_valid.sum())
                        if qa_valid.any() else None
                    ),
                    "scl_masking_status": "CATEGORICAL_QA_MASK_APPLIED_NEAREST_NEIGHBOUR",
                }
            out["mask_note"] = (
                "SCL classes 4/5/6 mapped to each 10 m band's native sample grid "
                "with CRS/affine-aware nearest-neighbour lookup; only the categorical "
                "mask is mapped, never reflectance. Cloud/shadow/cirrus/snow/dark/"
                "defective/no-data classes excluded. Local QA only, not scene-wide validation."
            )
            out["radiometric_validation"] = "NOT_VALIDATED"
            return out
        def metadata_number(suffix: str) -> float:
            # Landsat MTL JSON contains both Level-1 and Level-2 parameter
            # groups. Select only the Level-2 group appropriate to the band;
            # suffix-only matching can incorrectly count both generations.
            suffix = suffix.upper()
            parameter_group = (
                "LEVEL2_SURFACE_REFLECTANCE_PARAMETERS."
                if suffix.startswith("REFLECTANCE_")
                else "LEVEL2_SURFACE_TEMPERATURE_PARAMETERS."
            )
            matches = [
                value for key, value in metadata.items()
                if parameter_group in str(key).upper()
                and str(key).upper().endswith(suffix)
            ]
            if len(matches) != 1:
                raise ValueError(
                    f"expected one Level-2 MTL metadata value in {parameter_group} "
                    f"ending with {suffix}; found {len(matches)}"
                )
            return float(matches[0])
        factors = {
            "red": (metadata_number("REFLECTANCE_MULT_BAND_4"), metadata_number("REFLECTANCE_ADD_BAND_4"), "surface_reflectance"),
            "nir08": (metadata_number("REFLECTANCE_MULT_BAND_5"), metadata_number("REFLECTANCE_ADD_BAND_5"), "surface_reflectance"),
            "lwir11": (metadata_number("TEMPERATURE_MULT_BAND_ST_B10"), metadata_number("TEMPERATURE_ADD_BAND_ST_B10"), "kelvin"),
        }
        names = ("red", "nir08", "lwir11", "qa_pixel", "qa_radsat")
        arrays, grids = {}, {}
        for name in names:
            asset = item.assets.get(name)
            if asset is None:
                raise ValueError(f"missing asset {name}")
            arrays[name], grids[name] = _read_native_window(asset.href)
        same_grid = all(grids[n]["crs"] == grids["red"]["crs"] and
                        grids[n]["transform"] == grids["red"]["transform"] and
                        grids[n]["shape"] == grids["red"]["shape"] for n in names)
        if not same_grid:
            return {"status": "NATIVE_GRID_MISMATCH_NO_COMBINED_MASK",
                    "native_grids": grids, "radiometric_validation": "NOT_VALIDATED"}
        raw = {n: np.asarray(arrays[n].filled(0), dtype=np.float64) for n in names}
        qa, sat = raw["qa_pixel"].astype(np.uint16), raw["qa_radsat"].astype(np.uint16)
        reject = sum(1 << bit for bit in (1, 2, 3, 4, 5))
        qa_clear = ((qa & (1 << 6)) != 0) & ((qa & reject) == 0) & (sat == 0)
        out = {"status": "SCALED_SAMPLE_VALUES_COMPUTED", "sensor": "Landsat Collection 2 Level-2",
               "native_grid": grids["red"], "qa_clear_unsaturated_pixels": int(qa_clear.sum()),
               "qa_mask": "QA_PIXEL bit 6 set; bits 1-5 clear; QA_RADSAT zero; DN fill zero excluded",
               "metadata_scale_factors_used": factors}
        for band in ("red", "nir08", "lwir11"):
            mult, offset, units = factors[band]
            valid = qa_clear & (~np.ma.getmaskarray(arrays[band])) & (raw[band] != 0)
            out[band] = {"formula": f"DN * {mult} + {offset}", "units": units,
                         "valid_qa_clear_nonfill_pixels": int(valid.sum()),
                         "scaled_values": _stats(raw[band][valid] * mult + offset)}
        common = (qa_clear & (~np.ma.getmaskarray(arrays["red"])) &
                  (~np.ma.getmaskarray(arrays["nir08"])) &
                  (raw["red"] != 0) & (raw["nir08"] != 0))
        red_mult, red_add, _ = factors["red"]
        nir_mult, nir_add, _ = factors["nir08"]
        red = raw["red"][common] * red_mult + red_add
        nir = raw["nir08"][common] * nir_mult + nir_add
        denom = nir + red
        good = np.isfinite(denom) & (np.abs(denom) > 1e-12)
        ndvi = (nir[good] - red[good]) / denom[good]
        out["ndvi"] = {"status": "WITHIN_THIS_LANDSAT_SCENE_ONLY",
                       "common_valid_pixels": int(common.sum()),
                       "finite_nonzero_denominator_pixels": int(good.sum()), "values": _stats(ndvi)}
        out["radiometric_validation"] = "NOT_VALIDATED"
        return out
    except Exception as exc:
        return {"status": "SCALED_SAMPLE_QA_FAILED",
                "error": f"{type(exc).__name__}: {exc}", "radiometric_validation": "NOT_VALIDATED"}


def inspect_native_grids(item, collection: str) -> dict:
    """Inspect native asset grids; this is not geometric co-registration."""
    names = ("B04", "B08", "B11", "SCL") if collection == "sentinel-2-l2a" else ("red", "nir08", "lwir11", "qa_pixel", "qa_radsat")
    grids = {}
    for name in names:
        asset = item.assets.get(name)
        if asset is None:
            grids[name] = {"status": "MISSING"}
            continue
        try:
            with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
                with rasterio.open(asset.href) as ds:
                    grids[name] = {"status": "OPEN_OK", "crs": str(ds.crs), "width": ds.width, "height": ds.height, "transform": list(ds.transform)[:6], "pixel_size": [abs(ds.transform.a), abs(ds.transform.e)], "bounds": [ds.bounds.left, ds.bounds.bottom, ds.bounds.right, ds.bounds.top]}
        except Exception as exc:
            grids[name] = {"status": "OPEN_FAILED", "error": f"{type(exc).__name__}: {exc}"}
    valid = {k: v for k, v in grids.items() if v.get("status") == "OPEN_OK"}
    comparisons = []
    keys = list(valid)
    for i, a_name in enumerate(keys):
        for b_name in keys[i + 1:]:
            a, b = valid[a_name], valid[b_name]
            comparisons.append({"assets": [a_name, b_name], "same_native_grid": a["crs"] == b["crs"] and a["transform"] == b["transform"] and a["width"] == b["width"] and a["height"] == b["height"]})
    notes = {"B04_B08": "10 m; B11 and SCL are 20 m and remain separate."} if collection == "sentinel-2-l2a" else {"thermal": "Landsat ST_B10 is delivered on a 30 m product grid but derives from 100 m thermal measurements; do not claim 30 m native thermal detail."}
    return {"status": "GRID_METADATA_INSPECTED" if valid else "NO_GRID_METADATA", "assets": grids, "within_product_asset_grid_comparisons": comparisons, "resolution_notes": notes, "co_registration_status": "NOT_VALIDATED", "note": "Grid agreement is not proof of image co-registration or ground positional accuracy."}


def compare_acquisition_grids(results: list[dict]) -> dict:
    """Compare same-sensor acquisition grids without pixel arithmetic."""
    out = {}
    for collection in COLLECTION_CONFIG:
        scenes = [r for r in results if r.get("collection") == collection]
        pairs = []
        for i, left in enumerate(scenes):
            for right in scenes[i + 1:]:
                lg = left.get("native_grid_qa", {}).get("assets", {})
                rg = right.get("native_grid_qa", {}).get("assets", {})
                for name in sorted(set(lg) & set(rg)):
                    a, b = lg[name], rg[name]
                    if a.get("status") != "OPEN_OK" or b.get("status") != "OPEN_OK":
                        continue
                    same_crs = a["crs"] == b["crs"]
                    same_res = a["pixel_size"] == b["pixel_size"]
                    offset = None
                    lattice = False
                    if same_crs and same_res and a["pixel_size"][0] and a["pixel_size"][1]:
                        dx = (b["transform"][2] - a["transform"][2]) / a["pixel_size"][0]
                        dy = (b["transform"][5] - a["transform"][5]) / a["pixel_size"][1]
                        lattice = abs(dx - round(dx)) < 1e-6 and abs(dy - round(dy)) < 1e-6
                        offset = {"columns": round(dx, 6), "rows": round(dy, 6)}
                    pairs.append({"scene_ids": [left.get("item_id"), right.get("item_id")], "asset": name, "same_crs": same_crs, "same_pixel_size": same_res, "same_affine_transform": a["transform"] == b["transform"], "integer_pixel_lattice_offset": lattice, "offset_pixels": offset, "same_dimensions": a["width"] == b["width"] and a["height"] == b["height"], "co_registration": "NOT_VALIDATED", "pixel_comparison_allowed": False})
        out[collection] = {"scene_pair_grid_checks": pairs, "co_registration_status": "NOT_VALIDATED", "note": "Integer lattice offsets are not proof of image co-registration; no image matching, warping, or pixel differencing was performed."}
    return out

def search_collection(collection: str, config: dict) -> list[dict]:
    # Use the configured Abobo pilot centre, not a broad bbox intersection.
    # STAC intersects returns scenes whose footprint contains this point.
    body = {
        "collections": [collection],
        "intersects": {"type": "Point", "coordinates": [LON, LAT]},
        "datetime": f"{DATE_START}/{DATE_END}",
        "limit": 100,
    }
    response = requests.post(f"{STAC}/search", json=body, timeout=60)
    response.raise_for_status()
    features = response.json().get("features", [])
    def cloud(item):
        value = item.get("properties", {}).get("eo:cloud_cover")
        return float(value) if value is not None else 999.0
    # Enforce the configured scene-wide cloud ceiling, then rank clearest first.
    features = [item for item in features if cloud(item) <= config["max_cloud_cover"]]
    features.sort(key=lambda item: (cloud(item), item.get("properties", {}).get("datetime", "")))
    return features[:config["max_scenes"]]

def inspect_item(collection: str, config: dict, raw: dict, rank: int) -> dict:
    out = {
        "collection": collection,
        "item_id": raw.get("id"),
        "catalogue_status": "OK",
        "scene_rank_by_catalogue_cloud": rank,
        "assets": {},
        "available_asset_keys": [],
    }
    try:
        item = planetary_computer.sign(Item.from_dict(raw))
        out["available_asset_keys"] = sorted(item.assets.keys())
        out["product_radiometry_metadata"] = inspect_product_metadata(item, collection)
        out["radiometry_metadata_gate"] = evaluate_radiometry_metadata(
            collection, out["product_radiometry_metadata"]
        )
        out["scaled_value_qa"] = scaled_value_qa(item, collection, out["product_radiometry_metadata"])
        out["native_grid_qa"] = inspect_native_grids(item, collection)
        props = raw.get("properties", {})
        out["metadata"] = {
            "datetime": props.get("datetime"),
            "platform": props.get("platform"),
            "instruments": props.get("instruments"),
            "eo_cloud_cover": props.get("eo:cloud_cover"),
            "landsat_collection_category": props.get("landsat:collection_category"),
            "landsat_processing_level": props.get("landsat:processing_level"),
            "s2_tile_id": props.get("s2:mgrs_tile"),
            "s2_processing_baseline": props.get("s2:processing_baseline"),
            "bbox": raw.get("bbox"),
        }
        for name in config["assets"]:
            asset = item.assets.get(name)
            if asset is None:
                out["assets"][name] = {"asset": name, "status": "MISSING"}
            else:
                out["assets"][name] = sample_asset(asset.href, name)
                expected = config["expected_resolution_m"].get(name)
                if expected and out["assets"][name].get("pixel_size"):
                    out["assets"][name]["expected_resolution_m"] = expected
                    out["assets"][name]["resolution_matches_expectation"] = all(
                        abs(v - expected) <= 0.05 for v in out["assets"][name]["pixel_size"]
                    )
        if collection == "sentinel-2-l2a":
            scl_counts = out["assets"].get("SCL", {}).get("qa_interpretation_counts") or {}
            total_scl = sum(scl_counts.values())
            surface_classes = sum(
                scl_counts.get(k, 0) for k in ("vegetation", "bare_soils", "water")
            )
            cloud_shadow_classes = sum(
                scl_counts.get(k, 0) for k in (
                    "cloud_shadows", "cloud_low_probability_or_unclassified",
                    "cloud_medium_probability", "cloud_high_probability", "thin_cirrus"
                )
            )
            surface_fraction = surface_classes / total_scl if total_scl else None
            cloud_shadow_fraction = cloud_shadow_classes / total_scl if total_scl else None
            if surface_fraction is None:
                local_status = "SCL_SAMPLE_UNAVAILABLE"
            elif surface_fraction >= 0.70 and cloud_shadow_fraction <= 0.10:
                local_status = "SURFACE_DOMINANT_LOCAL_SAMPLE"
            elif cloud_shadow_fraction >= 0.50:
                local_status = "CLOUD_SHADOW_DOMINATED_LOCAL_SAMPLE"
            else:
                local_status = "MIXED_OR_LOW_CONFIDENCE_LOCAL_SAMPLE"
            out["local_scl_context"] = {
                "sample_pixels": total_scl,
                "surface_classes_4_5_6_pixels": surface_classes,
                "surface_classes_4_5_6_fraction": surface_fraction,
                "cloud_shadow_class_pixels": cloud_shadow_classes,
                "cloud_shadow_class_fraction": cloud_shadow_fraction,
                "local_screening_status": local_status,
                "screening_thresholds_are_heuristic": True,
                "spectral_samples_cloud_masked": all(
                    out.get("scaled_value_qa", {}).get(band, {}).get("scl_masking_status")
                    == "CATEGORICAL_QA_MASK_APPLIED_NEAREST_NEIGHBOUR"
                    for band in ("B04", "B08")
                ),
                "spectral_masking_summary": {
                    band: {
                        "valid_surface_pixels": out.get("scaled_value_qa", {}).get(band, {}).get("scl_masked_valid_pixels"),
                        "fraction_of_valid_band_sample": out.get("scaled_value_qa", {}).get(band, {}).get("scl_masked_fraction_of_valid_pixels"),
                        "masked_reflectance_mean": out.get("scaled_value_qa", {}).get(band, {}).get("scaled_surface_reflectance_scl_masked", {}).get("mean"),
                    }
                    for band in ("B04", "B08")
                },
                "note": (
                    "Local SCL classes 4/5/6 are mapped to each 10 m band sample "
                    "grid using CRS/affine-aware nearest-neighbour lookup. Reflectance "
                    "is not resampled. This local mask does not validate radiometry "
                    "or establish scene-wide cloud conditions."
                )
            }
    except Exception as exc:
        out["catalogue_status"] = "ERROR"
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out
def main() -> int:
    results = []
    search_summary = {}
    for collection, config in COLLECTION_CONFIG.items():
        try:
            items = search_collection(collection, config)
            search_summary[collection] = {
                "search_status": "OK",
                "items_returned_covering_pilot_centre_and_period": len(items),
                "catalogue_footprint_filter": "STAC intersects Point at configured pilot centre",
                "max_scenes_inspected": config["max_scenes"],
                "catalogue_cloud_threshold_pct": config["max_cloud_cover"],
            }
            for rank, raw in enumerate(items, start=1):
                results.append(inspect_item(collection, config, raw, rank))
        except Exception as exc:
            search_summary[collection] = {
                "search_status": "ERROR",
                "error": f"{type(exc).__name__}: {exc}",
                "items_returned_covering_pilot_centre_and_period": 0,
            }
    same_sensor_grid_comparison = compare_acquisition_grids(results)
    checks = {}
    for collection in COLLECTION_CONFIG:
        scenes = [r for r in results if r["collection"] == collection]
        checks[collection] = {
            "catalogue_search_ok": search_summary.get(collection, {}).get("search_status") == "OK",
            "scenes_inspected": len(scenes),
            "scenes_with_all_assets_opened": sum(
                bool(r.get("assets")) and all(a.get("status") == "OPEN_AND_READ_OK" for a in r["assets"].values())
                for r in scenes
            ),
            "scenes_with_valid_pilot_samples": sum(
                bool(r.get("assets")) and all(a.get("valid_sample_pixels", 0) > 0 for a in r["assets"].values())
                for r in scenes
            ),
        }
    report = {
        "project": "ADI WATER LEAK FINDER V8.13",
        "stage": "PILOT_CENTRE_FILTERED_SENSOR_SPECIFIC_SCALED_NATIVE_PIXEL_QA",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "READ_ONLY_SENSOR_SPECIFIC_SCALED_NATIVE_PIXEL_QA_NO_CROSS_SENSOR_ARITHMETIC",
        "pilot_centre_wgs84": [LON, LAT],
        "pilot_bbox_wgs84": PILOT_BBOX,
        "acquisition_period_utc": [DATE_START, DATE_END],
        "search_summary": search_summary,
        "results": results,
        "same_sensor_acquisition_grid_comparison": same_sensor_grid_comparison,
        "checks": checks,
        "radiometric_status": "NOT_VALIDATED",
        "geometric_status": "GRID_METADATA_ONLY_CO_REGISTRATION_NOT_VALIDATED",
        "cross_sensor_comparison_status": "CONTEXT_ONLY_NOT_COMPUTED",
        "gps_candidates_enabled": False,
        "leak_inference_enabled": False,
        "decision": "SCALED_SAMPLE_VALUES_COMPUTED_FULL_RADIOMETRIC_AND_GEOMETRIC_QA_STILL_REQUIRED",
        "limitations": [
            "A maximum of four candidates per collection were inspected after STAC footprint intersection with the configured pilot centre and the collection-specific cloud ceiling.",
            "STAC footprint intersection confirms scene geometry covers the pilot centre. Only the first STAC response page (limit 100) was ranked; archive-wide cloud ranking is not established.",
            "Scene-wide cloud metadata is only a filter/ranking aid. Sentinel-2 categorical SCL QA classes are mapped to each 10 m sample grid by CRS/affine-aware nearest-neighbour lookup; reflectance is not resampled and the local mask is not scene-wide validation.",
            "Only small native asset windows were sampled; full-scene validity is not established.",
            "Asset access and valid pixels do not validate radiometric calibration or atmospheric correction.",
            "Scaled values use metadata factors on small native pilot windows only; this is not full-scene or independent radiometric validation.",
            "Sentinel-2 SCL categorical classes are nearest-neighbour mapped to the local 10 m QA grid using explicit CRS/affine transforms; reflectance values remain on their native 10 m grid and are not resampled.",
            "Landsat NDVI is calculated only within one scene after exact native-grid equality and QA/fill masking.",
            "Sentinel-2 and Landsat raw values are never directly subtracted or averaged.",
            "Native grid CRS, affine transforms, dimensions, bounds, and pixel sizes were inspected. Same-sensor acquisition grids were compared for pixel-lattice compatibility only; no image matching, control-point validation, resampling, or warping was performed.",
            "Landsat ST_B10 is distributed on a 30 m product grid but derives from 100 m thermal measurements; no 30 m native thermal detail is claimed.",
            "No leak, pipe, valve, drain or buried-metal inference is made.",
            "No GPS suspect points are generated."
        ]
    }
    with open("v813-optical-asset-preflight.json", "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    for collection, summary in search_summary.items():
        print(f"{collection}: search={summary['search_status']}, items inspected={summary.get('items_returned_covering_pilot_centre_and_period', 0)}")
    for r in results:
        print(f"{r['collection']} / {r['item_id']}: {r['catalogue_status']} cloud={r.get('metadata', {}).get('eo_cloud_cover')}")
        for name, asset in r.get("assets", {}).items():
            print(f"  {name}: {asset['status']}; valid sample pixels={asset.get('valid_sample_pixels')}; QA={asset.get('qa_interpretation_counts')}")
    print("Radiometry: NOT_VALIDATED; geometry: NOT_VALIDATED; cross-sensor pixel fusion: DISABLED; GPS: DISABLED")
    asset_gate_ok = all(
        checks[collection]["scenes_inspected"] > 0
        and checks[collection]["scenes_with_all_assets_opened"] > 0
        and checks[collection]["scenes_with_valid_pilot_samples"] > 0
        for collection in COLLECTION_CONFIG
    )
    return 0 if all(v.get("search_status") == "OK" for v in search_summary.values()) and asset_gate_ok else 1

if __name__ == "__main__":
    raise SystemExit(main())
