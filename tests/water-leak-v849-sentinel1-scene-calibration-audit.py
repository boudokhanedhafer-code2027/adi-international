#!/usr/bin/env python3
"""V8.49: scene-specific Sentinel-1 RTC calibration provenance audit.
This audit inventories evidence; it never infers calibration from collection-level
documentation, a linear scale tag, or successful raster access alone.
"""
import json, re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

import rasterio

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1"
SIGN = "https://planetarycomputer.microsoft.com/api/sas/v1/sign"
SOURCE_REPORT = Path("v843-abobo-circular-radiometry-report.json")
OUT = Path("v849-sentinel1-scene-calibration-audit.json")

# Evidence keys are intentionally strict. Generic product/collection labels do not
# satisfy scene-specific processing provenance.
FIELD_PATTERNS = {
    "processing_software_and_version": [
        r"processing.*software", r"software.*version", r"processor.*version",
        r"processing.*version"
    ],
    "radiometric_calibration_method": [
        r"radiometric.*calibrat", r"calibration.*algorithm",
        r"calibration.*method", r"backscatter.*calibrat"
    ],
    "rtc_algorithm_or_version": [
        r"terrain.*correction.*version", r"rtc.*version",
        r"radiometric.*terrain.*correction.*algorithm"
    ],
    "dem_source_and_version": [
        r"(^|[:_])dem([:_]|$)", r"elevation.*model",
        r"dem.*source", r"dem.*version"
    ],
    "thermal_and_border_noise_handling": [
        r"thermal.*noise.*(remov|correct|flag)",
        r"border.*noise.*(remov|correct|flag)",
        r"noise.*correction.*status"
    ],
    "orbit_auxiliary_source": [
        r"orbit.*(file|source|type|auxiliary)",
        r"precise.*orbit", r"restituted.*orbit"
    ],
    "radiometric_quantity_and_reference": [
        r"gamma.?0", r"sigma.?0", r"beta.?0",
        r"backscatter.*quantity", r"radiometric.*quantity"
    ],
}

def get_json(url, body=None):
    data = None if body is None else json.dumps(body).encode()
    headers = {"Accept":"application/geo+json, application/json",
               "User-Agent":"ADI-WLF-V8.49"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    with urlopen(Request(url, data=data, headers=headers), timeout=90) as response:
        return json.loads(response.read().decode("utf-8"))

def safe_host(href):
    try:
        return urlparse(href).netloc
    except Exception:
        return None

def signed_href(href):
    result = get_json(SIGN + "?" + urlencode({"href":href}))
    if not result.get("href"):
        raise RuntimeError("Planetary Computer SAS signing failed")
    return result["href"]

def flatten_metadata(source, prefix=""):
    found = {}
    if isinstance(source, dict):
        for key, value in source.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if isinstance(value, (dict, list)):
                found.update(flatten_metadata(value, path))
            elif value is not None:
                found[path] = value
    elif isinstance(source, list):
        for i, value in enumerate(source):
            found.update(flatten_metadata(value, f"{prefix}[{i}]"))
    return found

def find_evidence(flat):
    result = {}
    for field, patterns in FIELD_PATTERNS.items():
        matches = []
        for key, value in flat.items():
            text = f"{key} {value}".lower()
            if any(re.search(pattern, text, re.I) for pattern in patterns):
                matches.append({"key":key, "value":value})
        result[field] = matches
    return result

def audit_scene(scene_id, expected_datetime, feature):
    props = feature.get("properties", {})
    assets = feature.get("assets", {})
    flat = flatten_metadata({"properties":props, "assets":{
        name:{k:v for k,v in asset.items() if k != "href"}
        for name,asset in assets.items()
    }})
    evidence = find_evidence(flat)
    raster_assets = {}
    raster_errors = []
    for pol in ("vv", "vh"):
        asset = assets.get(pol)
        if not asset or not asset.get("href"):
            raster_errors.append(f"Missing {pol.upper()} asset or href")
            continue
        try:
            with rasterio.open(signed_href(asset["href"])) as ds:
                raster_assets[pol] = {
                    "asset_key":pol,
                    "href_host":safe_host(asset["href"]),
                    "crs":str(ds.crs) if ds.crs else None,
                    "width":ds.width, "height":ds.height,
                    "count":ds.count, "dtype":list(ds.dtypes),
                    "nodata":ds.nodata,
                    "transform":[float(x) for x in ds.transform[:6]],
                    "dataset_tags":ds.tags(),
                    "band_1_tags":ds.tags(1),
                    "scales":list(ds.scales),
                    "offsets":list(ds.offsets),
                    "units":list(ds.units),
                    "descriptions":list(ds.descriptions),
                }
        except Exception as exc:
            raster_errors.append(f"{pol.upper()} raster metadata read failed: {type(exc).__name__}: {exc}")

    # Merge raster tags into evidence search while retaining their provenance.
    raster_flat = flatten_metadata({"raster_assets":raster_assets})
    combined = dict(flat)
    combined.update(raster_flat)
    evidence = find_evidence(combined)
    required = {
        "processing_software_and_version": "Explicit scene-level processor/software and version",
        "radiometric_calibration_method": "Explicit scene-level radiometric calibration method/algorithm",
        "rtc_algorithm_or_version": "Explicit RTC algorithm/version",
        "dem_source_and_version": "Scene-level DEM source/version used by RTC",
        "thermal_and_border_noise_handling": "Scene-level thermal/border-noise handling evidence",
        "orbit_auxiliary_source": "Scene-level orbit auxiliary source/type",
        "radiometric_quantity_and_reference": "Explicit calibrated backscatter quantity/reference (e.g. gamma0)",
    }
    field_results = {}
    for key, description in required.items():
        matches = evidence[key]
        field_results[key] = {
            "description":description,
            "found":bool(matches),
            "matches":matches[:12]
        }
    missing = [key for key,value in field_results.items() if not value["found"]]
    return {
        "scene_id":scene_id,
        "datetime":props.get("datetime"),
        "expected_datetime_from_v843":expected_datetime,
        "datetime_matches_v843":props.get("datetime")==expected_datetime,
        "platform":props.get("platform"),
        "orbit_state":props.get("sat:orbit_state"),
        "relative_orbit":props.get("sat:relative_orbit"),
        "product_type":props.get("sar:product_type"),
        "collection_scene_properties":props,
        "asset_inventory":{
            key:{
                "title":value.get("title"),
                "type":value.get("type"),
                "roles":value.get("roles"),
                "description":value.get("description"),
                "href_host":safe_host(value.get("href",""))
            } for key,value in assets.items()
        },
        "vv_vh_raster_metadata":raster_assets,
        "raster_metadata_errors":raster_errors,
        "evidence_fields":field_results,
        "missing_scene_specific_evidence":missing,
        "scene_specific_provenance_complete":not missing and not raster_errors
    }

def main():
    if not SOURCE_REPORT.exists():
        raise RuntimeError("V8.43 source report missing; run the existing V8.43 ingestion first")
    source=json.loads(SOURCE_REPORT.read_text(encoding="utf-8"))
    pair=source["pair"]
    expected=[pair["scene_a"],pair["scene_b"]]
    ids=[item["id"] for item in expected]
    search=get_json(STAC+"/search",{
        "collections":["sentinel-1-rtc"],
        "ids":ids,
        "limit":10
    })
    features={item.get("id"):item for item in search.get("features",[])}
    missing_ids=[scene_id for scene_id in ids if scene_id not in features]
    if missing_ids:
        raise RuntimeError("Could not re-resolve exact V8.43 scene IDs in STAC: "+", ".join(missing_ids))
    scenes=[audit_scene(item["id"],item["datetime"],features[item["id"]]) for item in expected]

    # Product-level references are recorded as context only, never as scene proof.
    collection=get_json(STAC+"/collections/sentinel-1-rtc")
    collection_context={
        "id":collection.get("id"),
        "title":collection.get("title"),
        "description":collection.get("description"),
        "license":collection.get("license"),
        "summaries":collection.get("summaries"),
        "links":[{"rel":link.get("rel"),"type":link.get("type"),
                  "title":link.get("title"),"href_host":safe_host(link.get("href",""))}
                 for link in collection.get("links",[])]
    }
    complete=all(scene["scene_specific_provenance_complete"] for scene in scenes)
    report={
        "version":"V8.49",
        "generated_at_utc":datetime.now(timezone.utc).isoformat(),
        "status":"V849_SCENE_SPECIFIC_PROVENANCE_COMPLETE" if complete else "V849_SCENE_SPECIFIC_PROVENANCE_INCOMPLETE",
        "source":"Microsoft Planetary Computer STAC sentinel-1-rtc; exact V8.43 scene IDs",
        "pair":pair,
        "collection_context_only":collection_context,
        "scenes":scenes,
        "decision":{
            "scene_specific_provenance_complete":complete,
            "scene_count":len(scenes),
            "scenes_with_complete_provenance":sum(s["scene_specific_provenance_complete"] for s in scenes),
            "scenes_incomplete":sum(not s["scene_specific_provenance_complete"] for s in scenes),
            "missing_evidence_by_scene":{
                s["scene_id"]:s["missing_scene_specific_evidence"] for s in scenes
            },
            "linear_scale_tag_is_not_calibration_proof":True,
            "collection_documentation_is_not_scene_specific_proof":True,
            "raster_access_success_is_not_calibration_proof":True,
            "candidate_re_ranking_performed":False,
            "existing_11_candidates_reclassified":False,
            "leaks_confirmed":0,
            "next_gate":"Obtain authoritative per-scene RTC processing/calibration provenance; retain current candidate ranking as exploratory only."
        },
        "integrity":{
            "synthetic_data_used":False,
            "scene_ids_changed":False,
            "coordinates_fabricated":False,
            "main_modified":False,
            "commerce_modified":False,
            "production_deployed":False
        }
    }
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps({
        "status":report["status"],
        "scene_count":report["decision"]["scene_count"],
        "scenes_with_complete_provenance":report["decision"]["scenes_with_complete_provenance"],
        "scenes_incomplete":report["decision"]["scenes_incomplete"],
        "missing_evidence_by_scene":report["decision"]["missing_evidence_by_scene"],
        "candidate_re_ranking_performed":False,
        "leaks_confirmed":0
    },indent=2,ensure_ascii=False))

if __name__=="__main__":
    main()

# V8.49 isolated branch trigger confirmation.
