#!/usr/bin/env python3
"""V8.61 semantic audit of Sentinel-1 RTC ProcessingElevation tags.

Reopens the exact RTC VV/VH COGs, records raw tag values, attempts a conservative
timestamp/elevation parse, compares profiles across polarizations and dates, and
corrects the V8.60 DEM-provenance false-positive rule. No candidate data is changed.
"""
import json, re, hashlib
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlencode, urlparse, urlunparse
from urllib.error import HTTPError, URLError
import time

OUT = Path("v861-processing-elevation-semantics-audit.json")
V860 = Path("v860-rtc-cog-tag-provenance-audit.json")
V858 = Path("v858-derived-from-lineage-audit.json")
V845 = Path("v845-abobo-exploratory-change-report.json")
GEOJSON = Path("v845-abobo-exploratory-anomalies.geojson")
CSV = Path("v845-abobo-exploratory-anomalies.csv")
MAX_BYTES = 8 * 1024 * 1024
TS = re.compile(r"(?<!\\d)(20\\d{2}-\\d{2}-\\d{2}[T ]\\d{2}:\\d{2}:\\d{2}(?:\\.\\d+)?(?:Z|[+-]\\d{2}:?\\d{2})?)(?!\\d)")
NUM = re.compile(r"(?<![A-Za-z0-9_.])[-+]?(?:\\d+\\.\\d*|\\.\\d+|\\d+)(?:[eE][-+]?\\d+)?")

def get_json(url):
    req=Request(url,headers={"User-Agent":"ADI-WLF-V8.61-semantic-audit","Accept":"application/geo+json, application/json"})
    with urlopen(req,timeout=60) as r:
        raw=r.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES: raise RuntimeError("JSON response exceeds safety limit")
    return json.loads(raw.decode("utf-8"))

def sign(href):
    obj=get_json("https://planetarycomputer.microsoft.com/api/sas/v1/sign?"+urlencode({"href":href}))
    if not obj.get("href"): raise RuntimeError("SAS signing returned no href")
    return obj["href"]

def redact(url):
    p=urlparse(url)
    return urlunparse((p.scheme,p.netloc,p.path,"","",""))

def parse_profile(raw):
    """Parse only explicit timestamp/value pairs; never infer values by position alone."""
    s=str(raw)
    timestamps=list(TS.finditer(s))
    rows=[]
    for i,m in enumerate(timestamps):
        end=timestamps[i+1].start() if i+1<len(timestamps) else len(s)
        segment=s[m.end():end]
        # Strip common XML/JSON punctuation, then use first numeric token after timestamp.
        n=NUM.search(segment)
        if not n:
            rows.append({"timestamp_raw":m.group(1),"value":None,"parse_status":"NO_NUMERIC_VALUE_AFTER_TIMESTAMP"})
            continue
        try: val=float(n.group(0))
        except Exception: val=None
        rows.append({"timestamp_raw":m.group(1),"value":val,"parse_status":"PARSED_FIRST_NUMERIC_TOKEN"})
    parsed=[x for x in rows if x["value"] is not None]
    unique_ts=len({x["timestamp_raw"] for x in parsed})==len(parsed)
    increasing=False
    try:
        ds=[datetime.fromisoformat(x["timestamp_raw"].replace("Z","+00:00")) for x in parsed]
        increasing=all(a<b for a,b in zip(ds,ds[1:]))
    except Exception:
        pass
    vals=[x["value"] for x in parsed]
    return {
        "raw_value":s[:12000],
        "raw_sha256":hashlib.sha256(s.encode("utf-8","replace")).hexdigest(),
        "raw_truncated":len(s)>12000,
        "timestamp_count":len(timestamps),
        "parsed_pair_count":len(parsed),
        "rows":rows[:500],
        "unique_timestamps":unique_ts,
        "timestamps_strictly_increasing":increasing,
        "numeric_min":min(vals) if vals else None,
        "numeric_max":max(vals) if vals else None,
        "numeric_mean":sum(vals)/len(vals) if vals else None,
        "parser_caveat":"Heuristic parse of the first numeric token following each timestamp. This is not accepted as a definitive schema until the tag specification/provider confirms delimiters and units."
    }

def inspect(scene_id, collection):
    try:
        import rasterio
    except Exception as e: raise RuntimeError("rasterio unavailable: "+type(e).__name__)
    item=get_json("https://planetarycomputer.microsoft.com/api/stac/v1/collections/"+collection+"/items/"+scene_id)
    result={"scene_id":scene_id,"item_id":item.get("id"),"datetime":item.get("properties",{}).get("datetime"),"assets":[]}
    for key,a in item.get("assets",{}).items():
        if key.lower() not in ("vv","vh"): continue
        row={"asset_key":key,"href_redacted":redact(a.get("href","")),"opened":False}
        try:
            signed=sign(a["href"])
            with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",GDAL_HTTP_MAX_RETRY="4",GDAL_HTTP_RETRY_DELAY="2",GDAL_HTTP_MULTIRANGE="YES"):
                with rasterio.open(signed) as ds:
                    tags=ds.tags()
                    matches=[(k,v) for k,v in tags.items() if k.lower()=="processingelevation"]
                    # Search all metadata domains and band tags as well.
                    for ns in ds.tag_namespaces():
                        if ns:
                            for k,v in ds.tags(ns=ns).items():
                                if k.lower()=="processingelevation": matches.append((ns+":"+k,v))
                    for band in range(1,min(ds.count,4)+1):
                        for k,v in ds.tags(band).items():
                            if k.lower()=="processingelevation": matches.append(("band"+str(band)+":"+k,v))
                    row.update({"opened":True,"crs":str(ds.crs) if ds.crs else None,"width":ds.width,"height":ds.height,"tag_namespaces":list(ds.tag_namespaces()),"processing_elevation_tags":[{"key":k,**parse_profile(v)} for k,v in matches],"all_tag_keys":sorted(tags.keys())})
        except Exception as e: row["error"]=type(e).__name__+": "+str(e)[:300]
        result["assets"].append(row)
    return result

def main():
    if not V860.exists() or not V858.exists(): raise RuntimeError("Required V8.60/V8.58 reports missing")
    old=json.loads(V860.read_text(encoding="utf-8"))
    lineage=json.loads(V858.read_text(encoding="utf-8"))
    scenes=[]
    for s in old.get("scenes",[]):
        sid=s.get("rtc_scene_id")
        if not sid: continue
        scenes.append(inspect(sid,s.get("rtc_collection") or "sentinel-1-rtc"))
    profiles=[]
    for s in scenes:
        for a in s["assets"]:
            for t in a.get("processing_elevation_tags",[]):
                profiles.append({"scene_id":s["scene_id"],"asset_key":a["asset_key"],"tag_key":t["key"],"profile":t})
    comparisons=[]
    by={(p["scene_id"],p["asset_key"].lower()):p["profile"] for p in profiles}
    for s in scenes:
        vv=by.get((s["scene_id"],"vv")); vh=by.get((s["scene_id"],"vh"))
        if vv and vh:
            comparisons.append({"scene_id":s["scene_id"],"vv_parsed_pair_count":vv["parsed_pair_count"],"vh_parsed_pair_count":vh["parsed_pair_count"],"same_raw_sha256":vv["raw_sha256"]==vh["raw_sha256"],"same_numeric_summary":(vv["numeric_min"],vv["numeric_max"],vv["numeric_mean"])==(vh["numeric_min"],vh["numeric_max"],vh["numeric_mean"]),"comparison_interpretation":"Descriptive metadata comparison only; not evidence of calibration, DEM identity, terrain correction, or radiometric equivalence."})
    # Corrected classification: elevation profiles are not DEM-source identifiers.
    all_keys_and_values=[]
    for s in scenes:
        for a in s["assets"]:
            for t in a.get("processing_elevation_tags",[]):
                all_keys_and_values.append(t["key"]+" "+t["raw_value"])
    joined=" ".join(all_keys_and_values)
    dem_source=bool(re.search(r"(?i)(SRTM|Copernicus\\s*DEM|AW3D|NASADEM|DEM[_ -]?(source|product|version)|elevation[_ -]?(model|source|product|version))",joined))
    elevation_profile=bool(re.search(r"(?i)ProcessingElevation",joined))
    summary={
        "rtc_scenes_reopened":len(scenes),
        "vv_vh_assets_examined":sum(len(s["assets"]) for s in scenes),
        "cog_assets_opened":sum(bool(a.get("opened")) for s in scenes for a in s["assets"]),
        "processing_elevation_tags_found":len(profiles),
        "profiles_with_any_parsed_pairs":sum(p["profile"]["parsed_pair_count"]>0 for p in profiles),
        "dem_source_or_version_tag_found":dem_source,
        "elevation_profile_tag_found":elevation_profile,
        "rtc_processing_provenance_certified":False,
        "exact_v858_lineage_matches":lineage.get("summary",{}).get("exact_v852_grd_item_id_matches"),
        "candidate_count_preserved":None,
        "candidate_ranking_modified":False,
        "candidate_coordinates_modified":False,
        "leaks_confirmed":0
    }
    candidate_count=None
    if V845.exists():
        r=json.loads(V845.read_text(encoding="utf-8"))
        candidate_count=r.get("summary",{}).get("candidate_count")
        if candidate_count is None: candidate_count=r.get("candidate_count")
    summary["candidate_count_preserved"]=candidate_count
    report={
        "version":"V8.61",
        "generated_at_utc":datetime.now(timezone.utc).isoformat(),
        "status":"V861_PROCESSING_ELEVATION_SEMANTICS_AUDIT_COMPLETE",
        "scenes":scenes,
        "vv_vh_comparisons":comparisons,
        "corrected_v860_classification":{
            "dem_source_or_version_tag_found":dem_source,
            "elevation_profile_tag_found":elevation_profile,
            "rule":"ProcessingElevation alone is an elevation-profile tag, not a DEM source/version identifier. It must never set dem_source_or_version_tag_found=true.",
            "false_positive_corrected":True
        },
        "summary":summary,
        "decision":{
            "rtc_provenance_promoted":False,
            "candidate_ranking_modified":False,
            "candidate_coordinates_modified":False,
            "exploratory_candidates_preserved":True,
            "leaks_confirmed":0,
            "next_gate":"Obtain a provider-defined schema/units for ProcessingElevation and scene-specific RTC processing manifest. Do not infer DEM, calibration, noise-removal or terrain-correction operations from this profile."
        },
        "integrity":{
            "synthetic_data_used":False,
            "coordinates_fabricated":False,
            "candidate_geojson_preserved":GEOJSON.exists(),
            "candidate_csv_preserved":CSV.exists(),
            "main_modified":False,
            "commerce_modified":False,
            "production_deployed":False
        }
    }
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps({"status":report["status"],"summary":summary,"comparisons":comparisons,"integrity":report["integrity"]},indent=2,ensure_ascii=False))

if __name__=="__main__": main()
