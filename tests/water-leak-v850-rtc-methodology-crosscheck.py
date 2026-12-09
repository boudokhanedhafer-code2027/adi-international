#!/usr/bin/env python3
"""V8.50: cross-check RTC collection methodology against exact scene records.
Collection methodology is contextual evidence only, never a substitute for
immutable per-scene processing manifests or asset-level provenance.
"""
import json, re
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.request import Request, urlopen

STAC="https://planetarycomputer.microsoft.com/api/stac/v1"
METHODOLOGY_URL="https://sentinel-s1-rtc-indigo-docs.s3-us-west-2.amazonaws.com/methodology.html"
SOURCE=Path("v843-abobo-circular-radiometry-report.json")
V849=Path("v849-sentinel1-scene-calibration-audit.json")
OUT=Path("v850-rtc-methodology-crosscheck.json")

class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(); self.parts=[]
    def handle_data(self,data):
        value=" ".join(data.split())
        if value:self.parts.append(value)
    def text(self):return " ".join(self.parts)

def fetch(url,accept="application/json"):
    req=Request(url,headers={"User-Agent":"ADI-WLF-V8.50","Accept":accept})
    with urlopen(req,timeout=90) as r:
        return r.read(),dict(r.headers.items())

def get_json(url):
    raw,_=fetch(url)
    return json.loads(raw.decode("utf-8"))

def main():
    if not SOURCE.exists() or not V849.exists():
        raise RuntimeError("V8.43 and V8.49 reports are required; rebuild both source audits first")
    source=json.loads(SOURCE.read_text(encoding="utf-8"))
    v849=json.loads(V849.read_text(encoding="utf-8"))
    body,headers=fetch(METHODOLOGY_URL,"text/html")
    parser=TextExtractor();parser.feed(body.decode("utf-8",errors="replace"))
    doc=parser.text()
    checks={
      "sentinel_1_toolbox_version_7_0_2":bool(re.search(r"Sentinel-1 Toolbox.{0,80}7\.0\.2",doc,re.I)),
      "orbit_file_application_described":bool(re.search(r"apply the orbit file",doc,re.I)),
      "thermal_noise_removal_described":bool(re.search(r"thermal noise removal",doc,re.I)),
      "grd_border_noise_removal_described":bool(re.search(r"border noise removal",doc,re.I)),
      "product_calibration_described":bool(re.search(r"product calibration",doc,re.I)),
      "lee_sigma_filter_parameters_described":bool(re.search(r"Lee Sigma.{0,200}7.?x.?7",doc,re.I)),
      "srtm_1sec_dem_described":bool(re.search(r"SRTM 1Sec HGT",doc,re.I)),
      "terrain_flattening_and_correction_described":bool(re.search(r"terrain flattening",doc,re.I) and re.search(r"terrain correction",doc,re.I)),
      "mgrs_regridding_described":bool(re.search(r"MGRS",doc,re.I)),
      "scene_metadata_tags_described":bool(re.search(r"SCENE_\\[N\\]_METADATA",doc,re.I)),
    }
    collection=get_json(STAC+"/collections/sentinel-1-rtc")
    pair=source["pair"]
    exact_ids=[pair["scene_a"]["id"],pair["scene_b"]["id"]]
    found=[]
    for scene in v849.get("scenes",[]):
        found.append({
          "scene_id":scene.get("scene_id"),
          "datetime":scene.get("datetime"),
          "matches_v843_pair":scene.get("scene_id") in exact_ids,
          "scene_provenance_complete_in_v849":scene.get("scene_specific_provenance_complete"),
          "missing_scene_specific_evidence":scene.get("missing_scene_specific_evidence",[]),
          "asset_keys":sorted(scene.get("asset_inventory",{}).keys()),
          "raster_metadata_errors":scene.get("raster_metadata_errors",[])
        })
    report={
      "version":"V8.50",
      "generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "status":"V850_METHODOLOGY_CONTEXT_CROSSCHECK_COMPLETE",
      "exact_v843_scene_ids":exact_ids,
      "methodology_source":{
        "url":METHODOLOGY_URL,
        "retrieved_http_status":"200",
        "content_type":headers.get("Content-Type"),
        "last_modified":headers.get("Last-Modified"),
        "scope":"Published collection-level processing methodology, not scene-specific processing manifest",
        "documented_pipeline":{
          "sentinel_1_toolbox_version":"7.0.2 (as stated by methodology page)",
          "steps":[
            "Apply orbit file",
            "Thermal noise removal",
            "GRD border noise removal",
            "Product radiometric calibration",
            "Lee Sigma speckle filter (7x7 window, 5x5 target, 2 looks, sigma 0.9)",
            "Terrain flattening using SRTM 1Sec HGT DEM with bilinear interpolation",
            "Terrain correction using the same DEM",
            "Export to EPSG:4326 at approximately 20 m",
            "Regrid daily RTC scenes to Sentinel-2 MGRS 20 m grid",
            "Write scene metadata and product information tags"
          ],
          "text_checks":checks,
          "all_expected_methodology_statements_found":all(checks.values())
        },
        "collection_stac":{
          "id":collection.get("id"),
          "title":collection.get("title"),
          "description":collection.get("description"),
          "summaries":collection.get("summaries")
        }
      },
      "scene_level_crosscheck":found,
      "decision":{
        "methodology_context_available":bool(doc),
        "methodology_is_collection_level_only":True,
        "scene_specific_manifest_provided_by_methodology_page":False,
        "scene_specific_provenance_complete":all(s["scene_provenance_complete_in_v849"] for s in found),
        "methodology_pipeline_may_be_assumed_for_these_exact_2026_scenes":False,
        "calibration_comparability_certified":False,
        "candidate_re_ranking_performed":False,
        "existing_11_candidates_reclassified":False,
        "leaks_confirmed":0,
        "next_required_evidence":[
          "Immutable per-scene processing manifest or job/recipe identifier for each RTC asset",
          "Asset-level confirmation that the published pipeline version and all listed steps apply to these exact 2026 scenes",
          "Scene-specific orbit auxiliary identity and processing status",
          "Scene-specific DEM identity/version and resampling details",
          "Scene-specific calibration and noise-removal parameters",
          "Asset identifiers/ETags or checksums linked to the processing manifest"
        ]
      },
      "integrity":{
        "source_scene_ids_changed":False,
        "synthetic_data_used":False,
        "coordinates_fabricated":False,
        "candidate_re_ranking_performed":False,
        "main_modified":False,
        "commerce_modified":False,
        "production_deployed":False
      }
    }
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps({
      "status":report["status"],
      "methodology_checks":checks,
      "scene_count":len(found),
      "scene_provenance_complete":report["decision"]["scene_specific_provenance_complete"],
      "calibration_comparability_certified":False,
      "candidate_re_ranking_performed":False,
      "leaks_confirmed":0
    },indent=2,ensure_ascii=False))

if __name__=="__main__":main()

# Trigger isolated V8.50 methodology cross-check workflow.
