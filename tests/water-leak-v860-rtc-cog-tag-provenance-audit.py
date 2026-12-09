#!/usr/bin/env python3
"""V8.60: inspect exact Sentinel-1 RTC COG tags for scene-linked processing provenance.

This audit reads only metadata headers/tags from the exact VV/VH RTC assets.
It does not alter candidate coordinates, rank, or leak status.
"""
import json, re, time, hashlib
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlencode, urlparse, urlunparse
from urllib.error import HTTPError, URLError
from email.utils import parsedate_to_datetime

SRC = Path("v858-derived-from-lineage-audit.json")
OUT = Path("v860-rtc-cog-tag-provenance-audit.json")
MAX_JSON = 8 * 1024 * 1024
KEY_RE = re.compile(
    r"(scene|product.?info|metadata|processing|processor|software|version|"
    r"calibrat|noise|thermal|border|terrain|dem|orbit|radiometric|backscatter|"
    r"gamma.?0|sigma.?0|beta.?0|algorithm|facility|instrument|mission)",
    re.I,
)
VALUE_RE = re.compile(
    r"(sentinel.?1.?toolbox|snap|gpt|isce|hyp3|rtc|radiometric|terrain|"
    r"srtm|copernicus.?dem|thermal.?noise|border.?noise|calibrat|lee.?sigma|"
    r"gamma.?0|sigma.?0|beta.?0|processor|software|version)",
    re.I,
)
DOCS = [
    {
        "id": "sentinel_s1_rtc_indigo_methodology",
        "url": "https://sentinel-s1-rtc-indigo-docs.s3-us-west-2.amazonaws.com/methodology.html",
        "scope": "Sentinel-1 RTC Indigo dataset methodology",
        "known_documented_method": [
            "Sentinel-1 Toolbox version 7.0.2",
            "orbit-file application",
            "thermal-noise removal",
            "GRD border-noise removal",
            "product calibration",
            "Lee Sigma speckle filtering",
            "SRTM 1Sec HGT DEM for terrain flattening and terrain correction",
            "EPSG:4326 export at approximately 20 m",
            "MGRS tile regridding",
            "GeoTIFF tags may include SCENE_[N]_METADATA and SCENE_[N]_PRODUCT_INFO",
        ],
        "mapping_to_microsoft_planetary_computer_exact_rtc_items": "NOT_ESTABLISHED_BY_THIS_DOCUMENT_ALONE",
    },
    {
        "id": "microsoft_planetary_computer_sentinel_1_rtc_collection",
        "url": "https://planetarycomputer.microsoft.com/api/stac/v1/collections/sentinel-1-rtc",
        "scope": "Exact Microsoft Planetary Computer STAC collection metadata",
        "mapping_to_exact_scene_processing_steps": "Must be established from item/asset metadata; collection membership alone is insufficient",
    },
]

def wait_seconds(headers, attempt):
    value = headers.get("Retry-After") if headers else None
    if value:
        try:
            return min(60.0, max(1.0, float(value)))
        except Exception:
            try:
                dt = parsedate_to_datetime(value)
                return min(60.0, max(1.0, (dt - datetime.now(timezone.utc)).total_seconds()))
            except Exception:
                pass
    return min(30.0, 2.0 ** attempt * 2.0)

def get_bytes(url, accept="application/geo+json, application/json, */*", label="request"):
    last = None
    for attempt in range(5):
        try:
            req = Request(url, headers={"User-Agent": "ADI-WLF-V8.60-RTC-COG-audit", "Accept": accept})
            with urlopen(req, timeout=75) as response:
                data = response.read(MAX_JSON + 1)
                if len(data) > MAX_JSON:
                    raise RuntimeError(label + " exceeds 8 MiB safety limit")
                return data, response.headers.get("Content-Type", ""), response.geturl()
        except HTTPError as exc:
            last = RuntimeError(label + " HTTP " + str(exc.code))
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 4:
                break
            time.sleep(wait_seconds(exc.headers, attempt))
        except (URLError, TimeoutError) as exc:
            last = RuntimeError(label + " network " + type(exc).__name__)
            if attempt < 4:
                time.sleep(wait_seconds({}, attempt))
    raise last or RuntimeError(label + " failed")

def get_json(url, label):
    raw, _, final = get_bytes(url, label=label)
    return json.loads(raw.decode("utf-8")), final

def safe_url(url):
    if not url:
        return None
    p = urlparse(url)
    return urlunparse((p.scheme, p.netloc, p.path, "", "", ""))

def sign_asset(href):
    sign_url = "https://planetarycomputer.microsoft.com/api/sas/v1/sign?" + urlencode({"href": href})
    obj, _ = get_json(sign_url, "Planetary Computer SAS signing")
    if not obj.get("href"):
        raise RuntimeError("SAS signing endpoint returned no href")
    return obj["href"]

def selected_tags(tags):
    result = []
    for key, value in (tags or {}).items():
        sval = str(value)
        if KEY_RE.search(str(key)) or VALUE_RE.search(sval):
            result.append({
                "key": str(key),
                "value": sval[:6000],
                "value_sha256": hashlib.sha256(sval.encode("utf-8", "replace")).hexdigest(),
                "value_truncated": len(sval) > 6000,
            })
    return result[:250]

def nested_facts(selected):
    facts = []
    for tag in selected:
        value = tag["value"]
        if len(value) > 6000:
            continue
        try:
            obj = json.loads(value)
        except Exception:
            continue
        def walk(node, path):
            if isinstance(node, dict):
                for k, v in node.items():
                    p = path + "." + str(k) if path else str(k)
                    if isinstance(v, (dict, list)):
                        walk(v, p)
                    elif v is not None and (KEY_RE.search(p) or VALUE_RE.search(str(v))):
                        facts.append({"source_tag": tag["key"], "field": p, "value": str(v)[:1000]})
            elif isinstance(node, list):
                for i, v in enumerate(node[:100]):
                    walk(v, path + "[" + str(i) + "]")
        walk(obj, tag["key"])
    return facts[:500]

def inspect_cog(href, asset_key, scene_id):
    try:
        import rasterio
    except Exception as exc:
        raise RuntimeError("rasterio unavailable: " + type(exc).__name__)
    signed = sign_asset(href)
    result = {
        "asset_key": asset_key,
        "scene_id": scene_id,
        "asset_href_redacted": safe_url(href),
        "signed_url_not_recorded": True,
        "opened": False,
    }
    with rasterio.Env(
        GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
        GDAL_HTTP_MAX_RETRY="4",
        GDAL_HTTP_RETRY_DELAY="2",
        GDAL_HTTP_MULTIRANGE="YES",
        CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.tiff",
    ):
        last = None
        for candidate in (signed, "/vsicurl/" + signed):
            try:
                with rasterio.open(candidate) as ds:
                    result.update({
                        "opened": True,
                        "driver": ds.driver,
                        "width": ds.width,
                        "height": ds.height,
                        "count": ds.count,
                        "dtypes": list(ds.dtypes),
                        "crs": str(ds.crs) if ds.crs else None,
                        "transform": list(ds.transform)[:6],
                        "bounds": list(ds.bounds),
                        "nodata": ds.nodata,
                        "tag_namespaces": list(ds.tag_namespaces()),
                        "dataset_tags": selected_tags(ds.tags()),
                        "band_tags": [
                            {"band": i, "tags": selected_tags(ds.tags(i))}
                            for i in range(1, min(ds.count, 4) + 1)
                        ],
                    })
                    for domain in ds.tag_namespaces():
                        if domain:
                            try:
                                result.setdefault("domain_tags", []).append({
                                    "domain": domain,
                                    "tags": selected_tags(ds.tags(ns=domain)),
                                })
                            except Exception:
                                pass
                    result["nested_json_facts"] = nested_facts(
                        result["dataset_tags"]
                        + [tag for band in result["band_tags"] for tag in band["tags"]]
                        + [tag for domain in result.get("domain_tags", []) for tag in domain["tags"]]
                    )
                    break
            except Exception as exc:
                last = exc
        if not result["opened"]:
            raise RuntimeError("COG header/tag read failed: " + type(last).__name__ + ": " + str(last)[:220])
    return result

def main():
    if not SRC.exists():
        raise RuntimeError("V8.58 exact-lineage report missing")
    prior = json.loads(SRC.read_text(encoding="utf-8"))
    scenes = []
    for old in prior.get("scenes", []):
        scene_id = old.get("rtc_scene_id")
        collection = old.get("rtc_collection") or "sentinel-1-rtc"
        item_url = (
            "https://planetarycomputer.microsoft.com/api/stac/v1/collections/"
            + collection + "/items/" + scene_id
        )
        item, final_url = get_json(item_url, "Exact RTC STAC item " + str(scene_id))
        assets = []
        for key, asset in item.get("assets", {}).items():
            if str(key).lower() not in ("vv", "vh"):
                continue
            href = asset.get("href")
            row = {
                "asset_key": key,
                "title": asset.get("title"),
                "type": asset.get("type"),
                "roles": asset.get("roles", []),
            }
            if not href:
                row["error"] = "Asset href missing"
            else:
                try:
                    row.update(inspect_cog(href, key, scene_id))
                except Exception as exc:
                    row["error"] = type(exc).__name__ + ": " + str(exc)[:350]
            assets.append(row)
        all_tags = []
        all_facts = []
        for asset in assets:
            all_tags.extend(asset.get("dataset_tags", []))
            for band in asset.get("band_tags", []):
                all_tags.extend(band.get("tags", []))
            for domain in asset.get("domain_tags", []):
                all_tags.extend(domain.get("tags", []))
            all_facts.extend(asset.get("nested_json_facts", []))
        joined = " ".join(x.get("key", "") + " " + x.get("value", "") for x in all_tags)
        fields = {
            "processor_or_software_version_tag_found": bool(re.search(r"(software|processor|version|snap|toolbox)", joined, re.I)),
            "dem_source_or_version_tag_found": bool(re.search(r"(dem|srtm|copernicus.?dem|elevation)", joined, re.I)),
            "calibration_applied_tag_found": bool(re.search(r"(calibrat|gamma.?0|sigma.?0|beta.?0)", joined, re.I)),
            "thermal_or_border_noise_tag_found": bool(re.search(r"(thermal.?noise|border.?noise|noise.?remov)", joined, re.I)),
            "rtc_algorithm_or_generation_tag_found": bool(re.search(r"(rtc.?algorithm|radiometric.?terrain|terrain.?flatten|terrain.?correct)", joined, re.I)),
            "radiometric_quantity_tag_found": bool(re.search(r"(gamma.?0|sigma.?0|beta.?0|backscatter)", joined, re.I)),
            "scene_metadata_tag_found": bool(re.search(r"SCENE_\\d+_METADATA|SCENE_\\d+_PRODUCT_INFO", joined, re.I)),
        }
        scenes.append({
            "rtc_scene_id": scene_id,
            "rtc_item_id": item.get("id"),
            "rtc_item_id_matches_requested": item.get("id") == scene_id,
            "rtc_collection": collection,
            "rtc_datetime": item.get("properties", {}).get("datetime"),
            "rtc_platform": item.get("properties", {}).get("platform"),
            "rtc_providers": item.get("properties", {}).get("providers"),
            "rtc_processing_level": item.get("properties", {}).get("processing:level"),
            "rtc_item_url_redacted": safe_url(final_url),
            "asset_count_examined": len(assets),
            "assets": assets,
            "processing_field_presence": fields,
            "nested_json_fact_count": len(all_facts),
            "nested_json_facts": all_facts,
            "scene_specific_tag_evidence_found": bool(all_tags),
            "interpretation": "GeoTIFF tags are scene/asset-linked observations. A tag's presence is not automatically proof that the named operation was applied; semantics and provider identity must be checked.",
        })
    docs_crosswalk = {
        "documents": DOCS,
        "methodology_page_claims": {
            "sentinel_1_toolbox_version": "7.0.2",
            "orbit_file": True,
            "thermal_noise_removal": True,
            "grd_border_noise_removal": True,
            "product_calibration": True,
            "lee_sigma_speckle_filter": True,
            "dem": "SRTM 1Sec HGT",
            "terrain_flattening_and_correction": True,
            "export": "EPSG:4326, approximately 20 m",
            "scene_level_geotiff_tags": ["SCENE_[N]_METADATA", "SCENE_[N]_PRODUCT_INFO"],
        },
        "methodology_is_directly_attributed_to_exact_mpc_rtc_scene_ids": False,
        "reason": "The public methodology page describes the Sentinel-1 RTC Indigo dataset. This audit does not assume it is the processing manifest for the exact Microsoft Planetary Computer items unless exact asset tags or provider metadata establish that mapping.",
    }
    total_open = sum(bool(a.get("opened")) for s in scenes for a in s.get("assets", []))
    tag_scene_count = sum(s["scene_specific_tag_evidence_found"] for s in scenes)
    report = {
        "version": "V8.60",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "V860_RTC_COG_TAG_PROVENANCE_AUDIT_COMPLETE",
        "scenes": scenes,
        "documentation_crosswalk": docs_crosswalk,
        "summary": {
            "rtc_scenes_examined": len(scenes),
            "rtc_vv_vh_assets_examined": sum(s["asset_count_examined"] for s in scenes),
            "cog_assets_opened": total_open,
            "scenes_with_scene_specific_tag_evidence": tag_scene_count,
            "rtc_processing_provenance_certified": False,
            "exact_v858_lineage_matches": prior.get("summary", {}).get("exact_v852_grd_item_id_matches", 0),
        },
        "decision": {
            "rtc_provenance_promoted": False,
            "candidate_re_ranking_performed": False,
            "candidate_coordinates_modified": False,
            "exploratory_candidates_preserved": True,
            "leaks_confirmed": 0,
            "next_gate": "If scene-linked COG tags contain processor/DEM/calibration/noise fields, validate their semantics and provider attribution. If not, request processor-generated per-scene metadata or an authoritative provider statement explicitly tied to these exact RTC item IDs.",
        },
        "integrity": {
            "synthetic_data_used": False,
            "coordinates_fabricated": False,
            "candidate_coordinates_modified": False,
            "main_modified": False,
            "commerce_modified": False,
            "production_deployed": False,
            "signed_asset_urls_written_to_report": False,
        },
    }
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({
        "status": report["status"],
        **report["summary"],
        "candidate_re_ranking_performed": False,
        "candidate_coordinates_modified": False,
        "leaks_confirmed": 0,
    }, indent=2, ensure_ascii=False))

if __name__ == "__main__":
    main()
