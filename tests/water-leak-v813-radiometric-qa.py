#!/usr/bin/env python3
"""V8.13 independent Sentinel-1 RTC radiometric metadata and value QA.

Read-only diagnostic. It does not recalibrate data, detect leaks, infer buried
assets, create GPS candidates, publish, or modify ADI INTERNATIONAL.
"""
from __future__ import annotations
import json, math, os, sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import numpy as np
import rasterio
import planetary_computer
import requests
from rasterio.warp import transform_bounds
from rasterio.windows import from_bounds
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ROOT = "https://planetarycomputer.microsoft.com/api/stac/v1"
COLLECTION = "sentinel-1-rtc"
BBOX = [-4.10, 5.37, -3.95, 5.50]
ITEMS = [
    "S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A_rtc",
    "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_rtc",
]
OUT = Path(os.environ.get("ADI_REPORT_PATH", "v813-radiometric-qa-report.json"))
SESSION = requests.Session()
SESSION.mount("https://", HTTPAdapter(max_retries=Retry(
    total=4, connect=4, read=3, status=4, backoff_factor=1.2,
    status_forcelist=(429,500,502,503,504), allowed_methods=frozenset(["GET"]),
    respect_retry_after_header=True)))

def get_item(item_id):
    r=SESSION.get(f"{ROOT}/collections/{COLLECTION}/items/{item_id}",timeout=(20,90))
    r.raise_for_status()
    return r.json()

def sign_href(href):
    # Official SDK: per-storage-container SAS signing, token cache and retries.
    # This avoids depending on a single collection-token endpoint request.
    return planetary_computer.sign(href)

def stats(values):
    x=np.asarray(values,dtype="float64")
    x=x[np.isfinite(x)]
    if not x.size: return {"valid_pixels":0}
    q=np.percentile(x,[1,5,25,50,75,95,99])
    return {"valid_pixels":int(x.size),"min":float(x.min()),"p01":float(q[0]),
      "p05":float(q[1]),"p25":float(q[2]),"median":float(q[3]),
      "p75":float(q[4]),"p95":float(q[5]),"p99":float(q[6]),"max":float(x.max()),
      "mean":float(x.mean()),"std":float(x.std()),
      "negative_fraction":float(np.mean(x<0)),"zero_fraction":float(np.mean(x==0))}

def _numeric_tag(tags, *names):
    lookup={str(k).lower():v for k,v in (tags or {}).items()}
    for name in names:
        value=lookup.get(name.lower())
        if value not in (None, ""):
            try:
                number=float(value)
                if math.isfinite(number):
                    return number
            except (TypeError, ValueError):
                pass
    return None

def compare_raster_dimensions(width, height, dataset_tags):
    """Compare optional dimension tags with actual raster dimensions."""
    lookup={str(k).lower():v for k,v in (dataset_tags or {}).items()}
    def parse(name):
        value=lookup.get(name)
        try:
            return int(value) if value not in (None, "") else None
        except (TypeError, ValueError):
            return None
    columns=parse("columncount")
    rows=parse("rowcount")
    return {
      "column_count_tag":columns,"row_count_tag":rows,
      "raster_width":int(width),"raster_height":int(height),
      "column_count_matches":None if columns is None else columns==int(width),
      "row_count_matches":None if rows is None else rows==int(height)
    }

def classify_value_encoding(band_tags, dataset_tags=None):
    """Describe storage encoding without confusing it with a numeric transform."""
    merged={str(k).lower():v for source in (dataset_tags or {}, band_tags or {})
            for k,v in source.items()}
    scale_label=str(merged.get("scale") or "").strip().lower()
    pixel_content=str(merged.get("sarpixelcontent") or "").strip().lower()
    encoding=None
    if scale_label in ("linear","log","logarithmic","db"):
        encoding=scale_label
    return {"value_encoding":encoding,
            "value_encoding_source":"GeoTIFF Scale tag" if encoding else None,
            "sar_pixel_content":pixel_content or None,
            "sar_pixel_content_source":"GeoTIFF SARPixelContent tag" if pixel_content else None}

def resolve_value_transform(stac_scale, stac_offset, band_tags, raster_scale, raster_offset):
    """Resolve only explicit numeric metadata; never promote Rasterio defaults."""
    tag_scale=_numeric_tag(band_tags, "scale")
    tag_offset=_numeric_tag(band_tags, "offset")
    stac_scale_num=float(stac_scale) if stac_scale is not None else None
    stac_offset_num=float(stac_offset) if stac_offset is not None else None
    # STAC values take precedence, then explicit GeoTIFF tags, then non-identity
    # GDAL/Rasterio values (identity defaults are not evidence of explicit metadata).
    scale_source=("STAC raster:bands" if stac_scale_num is not None else
                  "GeoTIFF band tag" if tag_scale is not None else
                  "GDAL/Rasterio non-identity value" if float(raster_scale) != 1.0 else None)
    offset_source=("STAC raster:bands" if stac_offset_num is not None else
                   "GeoTIFF band tag" if tag_offset is not None else
                   "GDAL/Rasterio non-identity value" if float(raster_offset) != 0.0 else None)
    scale=stac_scale_num if stac_scale_num is not None else tag_scale
    offset=stac_offset_num if stac_offset_num is not None else tag_offset
    if scale is None and float(raster_scale) != 1.0:
        scale=float(raster_scale)
    if offset is None and float(raster_offset) != 0.0:
        offset=float(raster_offset)
    scale=1.0 if scale is None else scale
    offset=0.0 if offset is None else offset
    return {"scale":scale,"offset":offset,
            "scale_explicit":scale_source is not None,
            "offset_explicit":offset_source is not None,
            "scale_source":scale_source,"offset_source":offset_source,
            "transform_source":scale_source or offset_source}

def inspect_asset(item,pol):
    asset=item.get("assets",{}).get(pol)
    if not asset: raise RuntimeError(f"STAC asset {pol} absent")
    href=sign_href(asset["href"])
    # Preserve STAC raster-band metadata separately from GeoTIFF tags:
    # a missing GeoTIFF unit tag must not hide a STAC unit, and vice versa.
    stac_bands=asset.get("raster:bands") or []
    stac_band=stac_bands[0] if stac_bands else {}
    stac_unit=stac_band.get("unit")
    stac_scale=stac_band.get("scale")
    stac_offset=stac_band.get("offset")
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                      GDAL_HTTP_MAX_RETRY="3",GDAL_HTTP_RETRY_DELAY="1"):
      with rasterio.open(href) as ds:
        if ds.crs is None: raise RuntimeError("Raster CRS missing")
        bounds=transform_bounds("EPSG:4326",ds.crs,*BBOX,densify_pts=21)
        win=from_bounds(*bounds,transform=ds.transform)
        c0=max(0,math.floor(win.col_off)); r0=max(0,math.floor(win.row_off))
        c1=min(ds.width,math.ceil(win.col_off+win.width)); r1=min(ds.height,math.ceil(win.row_off+win.height))
        if c1<=c0 or r1<=r0: raise RuntimeError("AOI does not intersect raster")
        arr=ds.read(1,window=((r0,r1),(c0,c1)),masked=True)
        raw=np.asarray(arr.filled(np.nan),dtype="float64")
        finite=np.isfinite(raw)
        if ds.nodata is not None: finite &= raw!=ds.nodata
        raster_scale=float(ds.scales[0]) if ds.scales else 1.0
        raster_offset=float(ds.offsets[0]) if ds.offsets else 0.0
        description=asset.get("description")
        title=asset.get("title")
        tags=ds.tags(1); dataset_tags=ds.tags()
        transform=resolve_value_transform(stac_scale,stac_offset,tags,raster_scale,raster_offset)
        encoding=classify_value_encoding(tags,dataset_tags)
        transformed=raw[finite]*transform["scale"]+transform["offset"]
        tag_dimension_checks=compare_raster_dimensions(ds.width,ds.height,dataset_tags)
        transform_applied=bool(transform["scale_explicit"] or transform["offset_explicit"])
        unit=(list(ds.units)[0] if ds.units else None)
        text_blob=" ".join(str(v or "") for v in (description,title,unit,
                       tags.get("UNITTYPE"),tags.get("CALIBRATION"),tags.get("PROCESSING_LEVEL"))).lower()
        # Provider asset descriptions use the spelling "gamma naught". Recognize
        # both naught/nought spellings and coefficient notation without treating
        # a generic RTC label as proof of calibration.
        convention=None
        if any(k in text_blob for k in ("gamma0","gamma 0","gamma naught","gamma nought")):
            convention="gamma0"
        elif any(k in text_blob for k in ("sigma0","sigma 0","sigma naught","sigma nought")):
            convention="sigma0"
        elif any(k in text_blob for k in ("beta0","beta 0","beta naught","beta nought")):
            convention="beta0"
        explicit_coeff=convention is not None
        return {
          "asset_key":pol,"title":title,"description":description,"roles":asset.get("roles"),
          "coefficient_convention":convention,
          "coefficient_evidence":"STAC asset description/title or raster unit/calibration tags" if explicit_coeff else None,
          "media_type":asset.get("type"),"asset_extra_fields":{k:v for k,v in asset.items()
              if k not in ("href","title","description","roles","type")},
          "raster":{"crs":str(ds.crs),"size":[ds.width,ds.height],"dtype":ds.dtypes[0],
              "resolution":list(ds.res),"nodata":ds.nodata,
              "geotiff_unit":unit,"stac_unit":stac_unit,
              "unit":unit or stac_unit,
              "unit_source":"GeoTIFF" if unit not in (None,"") else ("STAC raster:bands" if stac_unit not in (None,"") else None),
              "stac_raster_band":stac_band,
              "scale":transform["scale"],"offset":transform["offset"],
              "scale_offset_explicit":bool(transform["scale_explicit"] and transform["offset_explicit"]),
              "scale_explicit":transform["scale_explicit"],"offset_explicit":transform["offset_explicit"],
              "scale_source":transform["scale_source"],"offset_source":transform["offset_source"],
              "scale_offset_metadata":{"stac_scale":stac_scale,"stac_offset":stac_offset,
                  "rasterio_scale":raster_scale,"rasterio_offset":raster_offset},
              "value_transform_applied":transform_applied,
              "value_transform_source":transform["transform_source"],
              "band_tags":tags,"dataset_tags":dataset_tags,
              "value_encoding":encoding["value_encoding"],
              "value_encoding_source":encoding["value_encoding_source"],
              "sar_pixel_content":encoding["sar_pixel_content"],
              "sar_pixel_content_source":encoding["sar_pixel_content_source"],
              "tag_dimension_checks":tag_dimension_checks,
              "aoi_window":[c0,r0,c1-c0,r1-r0],
              "aoi_valid_fraction":float(finite.mean()),
              "raw_pixel_stats":stats(raw[finite]),
              "transformed_value_stats":stats(transformed) if transform_applied else None},
          "coefficient_convention_explicit":explicit_coeff,
          "interpretation":"Raster values are descriptive observations only. No independent calibration certificate inferred."
        }

def main():
    report={"version":"V8.13-independent-S1-RTC-radiometric-QA-1.1",
      "generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "access_method":"official planetary-computer Python SDK; per-container SAS signing with SDK retries/cache",
      "provider":"Microsoft Planetary Computer","collection":COLLECTION,
      "area":"Abobo pilot, Abidjan, Côte d’Ivoire","aoi_bbox_wgs84":BBOX,
      "acquisitions":[],"radiometric_calibration":"NOT_VALIDATED",
      "radiometric_gate_pass":False,"gps_candidates_enabled":False,
      "decision":"INCOMPLETE_NO_SCIENTIFIC_CONCLUSION"}
    try:
      for item_id in ITEMS:
        item=get_item(item_id); props=item.get("properties",{})
        # Archive the exact per-item STAC evidence used by this run. Keep asset
        # metadata and raster:bands, but omit hrefs so signed URLs/tokens can
        # never enter the report artifact.
        stac_asset_metadata={
          key:{k:v for k,v in value.items() if k!="href"}
          for key,value in item.get("assets",{}).items()
        }
        row={"id":item_id,"collection":item.get("collection"),
          "stac_version":item.get("stac_version"),"bbox":item.get("bbox"),
          "geometry":item.get("geometry"),"datetime":props.get("datetime"),
          "item_properties_raw":props,
          "item_asset_metadata":stac_asset_metadata,
          "platform":props.get("platform"),"instrument_mode":props.get("sar:instrument_mode"),
          "orbit_state":props.get("sat:orbit_state"),"relative_orbit":props.get("sat:relative_orbit"),
          "polarizations":props.get("sar:polarizations"),"providers":props.get("providers"),
          "processing:facility":props.get("processing:facility"),
          "processing:software":props.get("processing:software"),
          "processing:version":props.get("processing:version"),
          "assets":{}}
        for pol in ("vv","vh"):
          row["assets"][pol]=inspect_asset(item,pol)
        report["acquisitions"].append(row)
      # RTC collection membership and value distributions are not, by themselves,
      # enough to identify a specific calibrated coefficient convention.
      asset_rows=[a for item in report["acquisitions"] for a in item["assets"].values()]
      conventions=[a.get("coefficient_convention") for a in asset_rows]
      units=[a["raster"]["unit"] for a in asset_rows]
      geotiff_units=[a["raster"]["geotiff_unit"] for a in asset_rows]
      stac_units=[a["raster"]["stac_unit"] for a in asset_rows]
      dimension_checks=[a["raster"]["tag_dimension_checks"]
                        for item in report["acquisitions"] for a in item["assets"].values()]
      report["metadata_checks"]={
        "all_assets_read":True,
        "value_encodings_observed":[a["raster"]["value_encoding"] for a in asset_rows],
        "sar_pixel_content_observed":[a["raster"]["sar_pixel_content"] for a in asset_rows],
        "numeric_scale_offset_kept_separate_from_encoding":True,
        "dimension_tag_checks":dimension_checks,
        "dimension_tag_mismatches":[d for d in dimension_checks
          if d["column_count_matches"] is False or d["row_count_matches"] is False],
        "all_coefficient_conventions_explicit":bool(conventions) and all(c is not None for c in conventions),
        "coefficient_conventions_observed":conventions,
        "all_units_present":bool(units) and all(u not in (None,"") for u in units),
        "units_observed":units,
        "all_geotiff_units_present":bool(geotiff_units) and all(u not in (None,"") for u in geotiff_units),
        "geotiff_units_observed":geotiff_units,
        "all_stac_raster_band_units_present":bool(stac_units) and all(u not in (None,"") for u in stac_units),
        "stac_raster_band_units_observed":stac_units,
        "all_scale_offset_metadata_explicit":bool(asset_rows) and all(
          a["raster"]["scale_offset_explicit"] for a in asset_rows),
        "all_value_transforms_applied_from_explicit_metadata":bool(asset_rows) and all(
          a["raster"]["value_transform_applied"] for a in asset_rows),
        "scale_offset_metadata_note":"STAC scale/offset and explicit GeoTIFF tags are applied; Rasterio identity defaults are not treated as explicit metadata. Raw pixel statistics are always retained; transformed statistics are emitted only when explicit transform metadata exists.",
        "processing_lineage_complete":all(
          item.get("processing:facility") and item.get("processing:software") and item.get("processing:version")
          for item in report["acquisitions"]),
        "note":"An RTC collection label and plausible pixel statistics do not establish physical calibration. STAC scale/offset are now applied when present; transformed statistics are withheld when no explicit transform metadata exists. Provider processing lineage and coefficient semantics still require independent evidence."
      }
      report["execution_status"]="COMPLETED"
      report["decision"]="RADIOMETRIC_OBSERVATIONS_CAPTURED_CALIBRATION_UNVERIFIED"
      report["next_blocker"]="Physical units and complete provider processing lineage remain unverified; gamma0 is identified from asset descriptions but calibration remains unverified."
    except Exception as exc:
      report.update({"execution_status":"INCOMPLETE","decision":"RADIOMETRIC_QA_INCOMPLETE",
        "error":{"type":type(exc).__name__,"message":str(exc)[:1200]}})
    finally:
      report["radiometric_calibration"]="NOT_VALIDATED"
      report["radiometric_gate_pass"]=False
      report["gps_candidates_enabled"]=False
      OUT.parent.mkdir(parents=True,exist_ok=True)
      OUT.write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
      print(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False))
      print("REPORT_WRITTEN:",OUT)
      print("RADIOMETRIC_GATE_PASS: false")
      print("GPS_CANDIDATES_ENABLED: false")
    return 0 if report["execution_status"]=="COMPLETED" else 2

if __name__=="__main__":
    sys.exit(main())
