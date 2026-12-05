#!/usr/bin/env python3
"""Read-only V8.13 radiometric metadata audit for the active Abobo Sentinel-1 RTC pair.
No candidate coordinates, leak classification, or production changes are produced."""
import json
import requests
import rasterio
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

API = "https://planetarycomputer.microsoft.com/api/stac/v1"
SIGN = "https://planetarycomputer.microsoft.com/api/sas/v1/sign"
PAIR = [
    "S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A_rtc",
    "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_rtc",
]
AREA = "Abobo pilot"
BBOX = [-4.10, 5.37, -3.95, 5.50]

session = requests.Session()
retry = Retry(total=5, connect=5, read=5, status=5, backoff_factor=1.5,
              status_forcelist=(429, 500, 502, 503, 504),
              allowed_methods=frozenset(["GET", "POST"]))
session.mount("https://", HTTPAdapter(max_retries=retry))

def get_json(url, **kwargs):
    response = session.get(url, timeout=90, **kwargs)
    response.raise_for_status()
    return response.json()

def signed_asset(href):
    result = get_json(SIGN, params={"href": href})
    signed = result.get("href")
    if not signed or not signed.startswith("https://"):
        raise RuntimeError("Per-asset SAS signer returned no valid HTTPS href")
    return signed

def main():
    collection = get_json(API + "/collections/sentinel-1-rtc")
    description = collection.get("description", "")
    items = {}
    for ident in PAIR:
        item = get_json(API + "/collections/sentinel-1-rtc/items/" + ident)
        if item.get("id") != ident:
            raise RuntimeError("STAC item identity mismatch: " + ident)
        items[ident] = item

    out = {
        "version": "V8.13-radiometric-metadata-audit-Abobo",
        "area": AREA,
        "bbox_wgs84": BBOX,
        "collection": {
            "id": collection.get("id"),
            "title": collection.get("title"),
            "description": description,
            "providers": collection.get("providers"),
            "official_collection_url": API + "/collections/sentinel-1-rtc",
            "mentions_radiometric_terrain_correction": "Radiometrically Terrain Corrected" in description,
            "mentions_gamma": "gamma" in description.lower(),
        },
        "acquisitions": [],
        "product_identity_gate": False,
        "cross_date_radiometric_consistency_gate": "NOT_PROVEN",
        "gps_candidates_enabled": False,
        "leak_diagnosis_enabled": False,
    }

    for ident in PAIR:
        item = items[ident]
        row = {
            "id": ident,
            "properties": item.get("properties", {}),
            "assets": {},
        }
        for pol in ("vv", "vh"):
            asset = item.get("assets", {}).get(pol)
            if not asset or not asset.get("href"):
                raise RuntimeError(ident + " missing " + pol + " asset")
            row["assets"][pol] = {
                "title": asset.get("title"),
                "description": asset.get("description"),
                "type": asset.get("type"),
                "roles": asset.get("roles"),
                "raster:bands": asset.get("raster:bands"),
                "file:size": asset.get("file:size"),
                "href_host": asset["href"].split("/")[2],
            }
            with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
                with rasterio.open(signed_asset(asset["href"])) as ds:
                    row["assets"][pol]["cog"] = {
                        "driver": ds.driver,
                        "dtype": ds.dtypes[0],
                        "nodata": ds.nodata,
                        "units": list(ds.units) if ds.units else None,
                        "scale": list(ds.scales),
                        "offset": list(ds.offsets),
                        "band_tags": ds.tags(1),
                        "dataset_tags": ds.tags(),
                        "image_structure_tags": ds.tags(ns="IMAGE_STRUCTURE"),
                        "crs": str(ds.crs),
                        "resolution": [abs(ds.transform.a), abs(ds.transform.e)],
                        "shape": [ds.height, ds.width],
                    }
        out["acquisitions"].append(row)

    a, b = out["acquisitions"]
    props_a, props_b = a["properties"], b["properties"]
    identity = {
        "same_platform": props_a.get("platform") == props_b.get("platform"),
        "same_relative_orbit": props_a.get("sat:relative_orbit") == props_b.get("sat:relative_orbit"),
        "same_orbit_state": props_a.get("sat:orbit_state") == props_b.get("sat:orbit_state"),
        "same_instrument_mode": props_a.get("sar:instrument_mode") == props_b.get("sar:instrument_mode"),
        "same_product_type": props_a.get("sar:product_type") == props_b.get("sar:product_type"),
        "same_polarizations": props_a.get("sar:polarizations") == props_b.get("sar:polarizations"),
    }
    asset_checks = {}
    for pol in ("vv", "vh"):
        ca, cb = a["assets"][pol]["cog"], b["assets"][pol]["cog"]
        ta, tb = ca["band_tags"], cb["band_tags"]
        asset_checks[pol] = {
            "same_dtype": ca["dtype"] == cb["dtype"],
            "same_nodata": ca["nodata"] == cb["nodata"],
            "same_scale_offset": ca["scale"] == cb["scale"] and ca["offset"] == cb["offset"],
            "same_processing_tags": ta == tb,
            "linear_intensity_tags_A": ta.get("Scale") == "linear" and ta.get("SARPixelContent") == "intensity",
            "linear_intensity_tags_B": tb.get("Scale") == "linear" and tb.get("SARPixelContent") == "intensity",
            "units_declared_both": bool(ca["units"]) and bool(cb["units"]) and
                all(x not in (None, "") for x in ca["units"] + cb["units"]),
            "same_crs": ca["crs"] == cb["crs"],
            "same_resolution": ca["resolution"] == cb["resolution"],
        }

    out["comparison"] = {"scene_identity": identity, "assets": asset_checks}
    out["product_identity_gate"] = bool(
        all(identity.values()) and all(
            x["same_dtype"] and x["same_nodata"] and x["same_scale_offset"] and
            x["same_processing_tags"] and x["linear_intensity_tags_A"] and
            x["linear_intensity_tags_B"] and x["same_crs"] and x["same_resolution"]
            for x in asset_checks.values()
        )
    )
    out["interpretation"] = (
        "This is a product-identity and metadata consistency audit, not independent calibration "
        "re-derivation. RTC collection documentation describes calibrated terrain-normalized "
        "gamma-nought backscatter. Missing explicit physical units and per-pixel normalization "
        "provenance in the COG metadata prevent certifying cross-date absolute radiometric "
        "consistency from these files alone. Matching storage tags do not prove equal acquisition "
        "geometry, terrain effects, or sub-pixel co-registration."
    )
    out["cross_date_radiometric_consistency_gate"] = "NOT_PROVEN"
    out["next_required"] = (
        "Review collection processing baseline and ancillary layover/shadow or local-incidence "
        "layers where available; compare stable targets after independent geometric validation; "
        "retain VV and VH results separately. No leak inference is authorized."
    )
    with open("v813-radiometric-audit.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps({
        "product_identity_gate": out["product_identity_gate"],
        "cross_date_radiometric_consistency_gate": out["cross_date_radiometric_consistency_gate"],
        "comparison": out["comparison"],
        "gps_candidates_enabled": False,
        "leak_diagnosis_enabled": False,
    }, ensure_ascii=False))

if __name__ == "__main__":
    main()
