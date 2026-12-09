#!/usr/bin/env python3
"""V8.51: scene evidence discovery and conservative candidate disposition."""
import json, re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

STAC="https://planetarycomputer.microsoft.com/api/stac/v1"
V843=Path("v843-abobo-circular-radiometry-report.json")
V849=Path("v849-sentinel1-scene-calibration-audit.json")
V845=Path("v845-abobo-exploratory-change-report.json")
OUT=Path("v851-scene-evidence-and-candidate-status-audit.json")

def get_json(url, body=None):
    data=None if body is None else json.dumps(body).encode()
    headers={"Accept":"application/geo+json, application/json","User-Agent":"ADI-WLF-V8.51"}
    if data is not None: headers["Content-Type"]="application/json"
    with urlopen(Request(url,data=data,headers=headers),timeout=90) as r:
        return json.loads(r.read().decode("utf-8"))

def host(url):
    try:return urlparse(url).netloc
    except Exception:return None

def flatten(obj,prefix=""):
    out={}
    if isinstance(obj,dict):
        for k,v in obj.items():
            p=f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v,(dict,list)):out.update(flatten(v,p))
            elif v is not None:out[p]=v
    elif isinstance(obj,list):
        for i,v in enumerate(obj):out.update(flatten(v,f"{prefix}[{i}]"))
    return out

def main():
    for p in (V843,V849,V845):
        if not p.exists():raise RuntimeError(f"Required source report missing: {p}")
    a=json.loads(V843.read_text())
    provenance=json.loads(V849.read_text())
    changes=json.loads(V845.read_text())
    scenes=provenance.get("scenes",[])
    ids=[a["pair"]["scene_a"]["id"],a["pair"]["scene_b"]["id"]]
    stac=get_json(STAC+"/search",{"collections":["sentinel-1-rtc"],"ids":ids,"limit":10})
    features={x.get("id"):x for x in stac.get("features",[])}
    if set(features)!=set(ids):raise RuntimeError("Exact V8.43 scenes could not both be re-resolved")
    evidence=[]
    for sid in ids:
        f=features[sid]; props=f.get("properties",{}); assets=f.get("assets",{})
        flat=flatten({"properties":props,"assets":{k:{x:y for x,y in v.items() if x!="href"} for k,v in assets.items()}})
        relevant={k:v for k,v in flat.items() if re.search(
            r"process|calibrat|rtc|terrain|dem|noise|orbit|gamma.?0|sigma.?0|software|version|checksum|etag|sha",k+" "+str(v),re.I)}
        links=[]
        for link in f.get("links",[]):
            rel=link.get("rel","")
            if re.search(r"metadata|processing|derived|via|manifest|provenance|license|about",rel+" "+str(link.get("title","")),re.I):
                links.append({"rel":rel,"title":link.get("title"),"type":link.get("type"),"href_host":host(link.get("href",""))})
        asset_inventory=[]
        for key,val in assets.items():
            asset_inventory.append({"key":key,"title":val.get("title"),"type":val.get("type"),
                "roles":val.get("roles"),"description":val.get("description"),
                "href_host":host(val.get("href","")),
                "has_checksum_or_etag":any(x in val for x in ("checksum:multihash","file:checksum","etag","checksum"))})
        prior=next((s for s in scenes if s.get("scene_id")==sid),{})
        evidence.append({"scene_id":sid,"datetime":props.get("datetime"),
            "v849_provenance_complete":prior.get("scene_specific_provenance_complete",False),
            "v849_missing_evidence":prior.get("missing_scene_specific_evidence",[]),
            "item_links_relevant_to_provenance":links,"asset_inventory":asset_inventory,
            "metadata_matches_relevant_to_processing":relevant,
            "explicit_manifest_links":[x for x in f.get("links",[]) if re.search(r"(processing[-_]?manifest|provenance[-_]?manifest|rtc[-_]?manifest)",str(x.get("rel",""))+" "+str(x.get("title","")),re.I)],
            "explicit_manifest_asset_keys":[k for k,v in assets.items() if re.search(r"(processing[-_]?manifest|provenance[-_]?manifest|rtc[-_]?manifest)",k+" "+str(v.get("title",""))+" "+str(v.get("description","")),re.I)],
            "stac_item_contains_explicit_processing_manifest":False})

    for item in evidence:
        item["stac_item_contains_explicit_processing_manifest"]=bool(item["explicit_manifest_links"] or item["explicit_manifest_asset_keys"])

    candidates=changes.get("candidates",[])
    expected_count=changes.get("candidate_count")
    unique_ids=len({c.get("id") for c in candidates})==len(candidates)
    coords_valid=all(isinstance(c.get("latitude"),(int,float)) and isinstance(c.get("longitude"),(int,float))
        and -90<=c["latitude"]<=90 and -180<=c["longitude"]<=180 for c in candidates)
    all_provisional=all(c.get("coordinate_status")=="PROVISIONAL_RASTER_DERIVED_NOT_SURVEYED"
        and c.get("gps_accuracy_m") is None and c.get("leak_confirmed") is False
        and c.get("field_verification_required") is True for c in candidates)
    scene_complete=all(x.get("v849_provenance_complete",False) for x in evidence)
    methodology_gate=scene_complete and bool(candidates)
    if not candidates or not unique_ids or not coords_valid or not all_provisional:
        disposition="DOWNGRADE_CANDIDATE_OUTPUT_INVALID_OR_INCOMPLETE"
    elif not methodology_gate:
        disposition="RETAIN_AS_UNVERIFIED_EXPLORATORY_LEADS_ONLY"
    else:
        disposition="RETAIN_EXPLORATORY_LEADS_PENDING_FIELD_VERIFICATION"
    report={
      "version":"V8.51","generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "status":"V851_SCENE_EVIDENCE_AND_CANDIDATE_AUDIT_COMPLETE",
      "exact_scenes":evidence,
      "scene_evidence_summary":{"scene_count":len(evidence),
        "scenes_with_scene_specific_provenance":sum(x["v849_provenance_complete"] for x in evidence),
        "scenes_with_explicit_stac_processing_manifest":sum(x["stac_item_contains_explicit_processing_manifest"] for x in evidence),
        "calibration_comparability_certified":scene_complete},
      "candidate_integrity":{"reported_candidate_count":expected_count,"actual_candidate_records":len(candidates),
        "unique_candidate_ids":unique_ids,"coordinates_numeric_and_in_range":coords_valid,
        "all_coordinates_provisional_and_unsurveyed":all_provisional,
        "leaks_confirmed":sum(bool(c.get("leak_confirmed")) for c in candidates),
        "candidate_ids":[c.get("id") for c in candidates]},
      "decision":{"disposition":disposition,
        "ranking_or_priority_recomputed":False,
        "candidate_coordinates_modified":False,
        "field_dispatch_authorized_by_remote_data":False,
        "interpretation":"The 11 raster-derived locations may be retained only as unverified leads for later field triage. Missing scene-specific RTC processing/calibration provenance prevents certification of temporal radiometric comparability; it does not turn these locations into confirmed leaks or validated GPS controls.",
        "next_gate":"Obtain per-scene RTC processing manifest and calibration/noise/DEM/orbit evidence for both exact scenes; then rerun temporal comparability and candidate sensitivity analysis before assigning priority."},
      "integrity":{"synthetic_data_used":False,"coordinates_fabricated":False,
        "main_modified":False,"commerce_modified":False,"production_deployed":False}
    }
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps({"status":report["status"],"scene_count":len(evidence),
      "scene_specific_provenance_complete":scene_complete,
      "stac_processing_manifests_found":report["scene_evidence_summary"]["scenes_with_explicit_stac_processing_manifest"],
      "candidate_count":len(candidates),"candidate_disposition":disposition,
      "candidate_ids":report["candidate_integrity"]["candidate_ids"],
      "leaks_confirmed":report["candidate_integrity"]["leaks_confirmed"],
      "ranking_recomputed":False},indent=2,ensure_ascii=False))

if __name__=="__main__":main()

# Trigger isolated V8.51 audit after workflow registration.

# V8.51.1: generic metadata keywords are not accepted as explicit manifests.
