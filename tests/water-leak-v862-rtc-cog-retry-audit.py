#!/usr/bin/env python3
"""V8.62: bounded, sequential retry audit for exact Sentinel-1 RTC VV/VH COG headers.
Retries 429/5xx with exponential backoff and a freshly signed asset URL per attempt.
Does not read pixel arrays, change candidates, or certify RTC processing provenance.
"""
import json, re, time, hashlib
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlencode, urlparse, urlunparse
from urllib.error import HTTPError, URLError

SRC = Path("v860-rtc-cog-tag-provenance-audit.json")
V858 = Path("v858-derived-from-lineage-audit.json")
V845 = Path("v845-abobo-exploratory-change-report.json")
GEOJSON = Path("v845-abobo-exploratory-anomalies.geojson")
CSV = Path("v845-abobo-exploratory-anomalies.csv")
OUT = Path("v862-rtc-cog-retry-audit.json")
MAX_JSON = 8 * 1024 * 1024
MAX_ATTEMPTS = 6
BACKOFF = [3, 6, 12, 24, 40]

TS = re.compile(r"(?<!\d)(20\d{2}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)(?!\d)")
NUM = re.compile(r"(?<![A-Za-z0-9_.])[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?")

def get_json(url, label):
    req = Request(url, headers={"User-Agent":"ADI-WLF-V8.62-retry-audit","Accept":"application/json, application/geo+json"})
    with urlopen(req, timeout=60) as r:
        raw = r.read(MAX_JSON + 1)
    if len(raw) > MAX_JSON:
        raise RuntimeError(label + ": JSON exceeds 8 MiB")
    return json.loads(raw.decode("utf-8"))

def sign(href):
    url = "https://planetarycomputer.microsoft.com/api/sas/v1/sign?" + urlencode({"href":href})
    obj = get_json(url, "SAS signing")
    if not obj.get("href"):
        raise RuntimeError("SAS signing returned no href")
    return obj["href"]

def redact(url):
    p = urlparse(url)
    return urlunparse((p.scheme,p.netloc,p.path,"","",""))

def parse_profile(raw):
    s = str(raw)
    matches = list(TS.finditer(s))
    rows = []
    for i,m in enumerate(matches):
        end = matches[i+1].start() if i+1 < len(matches) else len(s)
        n = NUM.search(s[m.end():end])
        value = float(n.group(0)) if n else None
        rows.append({"timestamp_raw":m.group(1),"value":value,
                     "parse_status":"PARSED_FIRST_NUMERIC_TOKEN" if n else "NO_NUMERIC_VALUE_AFTER_TIMESTAMP"})
    parsed = [x for x in rows if x["value"] is not None]
    return {
        "raw_sha256":hashlib.sha256(s.encode("utf-8","replace")).hexdigest(),
        "raw_value":s[:12000],"raw_truncated":len(s)>12000,
        "timestamp_count":len(matches),"parsed_pair_count":len(parsed),
        "rows":rows[:500],
        "numeric_min":min((x["value"] for x in parsed),default=None),
        "numeric_max":max((x["value"] for x in parsed),default=None),
        "numeric_mean":(sum(x["value"] for x in parsed)/len(parsed)) if parsed else None,
        "parser_caveat":"Heuristic first numeric token after each timestamp; delimiter and units are not provider-validated."
    }

def inspect_asset(scene_id, collection, key, asset):
    import rasterio
    href = asset.get("href")
    result = {"scene_id":scene_id,"asset_key":key,"href_redacted":redact(href or ""),
              "opened":False,"attempts":[],"processing_elevation_tags":[]}
    if not href:
        result["error"] = "STAC asset href missing"
        return result
    last_error = None
    for attempt in range(1, MAX_ATTEMPTS+1):
        try:
            signed = sign(href)  # Fresh short-lived SAS token for every attempt.
            with rasterio.Env(
                GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                GDAL_HTTP_MAX_RETRY="2",
                GDAL_HTTP_RETRY_DELAY="1",
                GDAL_HTTP_MULTIRANGE="YES",
                CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.tiff",
            ):
                with rasterio.open(signed) as ds:
                    tags = ds.tags()
                    found = [(k,v) for k,v in tags.items() if k.lower()=="processingelevation"]
                    for domain in ds.tag_namespaces():
                        if domain:
                            for k,v in ds.tags(ns=domain).items():
                                if k.lower()=="processingelevation":
                                    found.append((domain+":"+k,v))
                    for band in range(1,min(ds.count,4)+1):
                        for k,v in ds.tags(band).items():
                            if k.lower()=="processingelevation":
                                found.append(("band"+str(band)+":"+k,v))
                    result.update({
                        "opened":True,"attempts":result["attempts"]+[{"attempt":attempt,"status":"success"}],
                        "driver":ds.driver,"crs":str(ds.crs) if ds.crs else None,
                        "width":ds.width,"height":ds.height,"band_count":ds.count,
                        "transform":list(ds.transform)[:6],
                        "tag_namespaces":list(ds.tag_namespaces()),
                        "all_tag_keys":sorted(tags.keys()),
                        "processing_elevation_tags":[{"key":k,**parse_profile(v)} for k,v in found]
                    })
                    return result
        except Exception as exc:
            last_error = type(exc).__name__ + ": " + str(exc)[:350]
            retryable = any(x in last_error.lower() for x in ("429","too many requests","500","502","503","504","timed out","timeout","temporarily unavailable","connection reset"))
            result["attempts"].append({"attempt":attempt,"status":"retryable_error" if retryable else "error","error":last_error})
            if not retryable or attempt == MAX_ATTEMPTS:
                break
            delay = BACKOFF[min(attempt-1,len(BACKOFF)-1)]
            result["attempts"][-1]["backoff_seconds"] = delay
            time.sleep(delay)
    result["error"] = last_error or "COG open failed"
    return result

def main():
    if not SRC.exists():
        raise RuntimeError("V8.60 RTC COG inventory missing")
    prior = json.loads(SRC.read_text(encoding="utf-8"))
    scenes = []
    for old in prior.get("scenes",[]):
        sid = old.get("rtc_scene_id")
        if not sid:
            continue
        collection = old.get("rtc_collection") or "sentinel-1-rtc"
        item_url = "https://planetarycomputer.microsoft.com/api/stac/v1/collections/"+collection+"/items/"+sid
        item = get_json(item_url,"Exact RTC STAC item")
        row = {"scene_id":sid,"item_id":item.get("id"),"datetime":item.get("properties",{}).get("datetime"),"assets":[]}
        for key,asset in item.get("assets",{}).items():
            if str(key).lower() in ("vv","vh"):
                row["assets"].append(inspect_asset(sid,collection,key,asset))
        scenes.append(row)

    profiles = []
    for scene in scenes:
        for asset in scene["assets"]:
            for tag in asset.get("processing_elevation_tags",[]):
                profiles.append({"scene_id":scene["scene_id"],"asset_key":asset["asset_key"],"tag":tag})
    by_key = {(p["scene_id"],p["asset_key"].lower()):p["tag"] for p in profiles}
    comparisons = []
    for scene in scenes:
        vv = by_key.get((scene["scene_id"],"vv"))
        vh = by_key.get((scene["scene_id"],"vh"))
        if vv and vh:
            comparisons.append({
                "scene_id":scene["scene_id"],
                "vv_parsed_pair_count":vv["parsed_pair_count"],
                "vh_parsed_pair_count":vh["parsed_pair_count"],
                "raw_tag_hash_equal":vv["raw_sha256"]==vh["raw_sha256"],
                "numeric_summary_equal":(vv["numeric_min"],vv["numeric_max"],vv["numeric_mean"])==(vh["numeric_min"],vh["numeric_max"],vh["numeric_mean"]),
                "meaning":"Descriptive tag comparison only; not calibration or processing proof."
            })

    tag_text = " ".join(tag["key"]+" "+tag["raw_value"] for p in profiles for tag in [p["tag"]])
    elevation_profile = bool(re.search(r"(?i)ProcessingElevation",tag_text))
    dem_source = bool(re.search(r"(?i)(SRTM|Copernicus\s*DEM|AW3D|NASADEM|DEM[_ -]?(source|product|version)|elevation[_ -]?(model|source|product|version))",tag_text))
    opened = sum(a["opened"] for s in scenes for a in s["assets"])
    attempts = sum(len(a["attempts"]) for s in scenes for a in s["assets"])
    retry_successes = sum(a["opened"] and len(a["attempts"])>1 for s in scenes for a in s["assets"])
    v845 = json.loads(V845.read_text(encoding="utf-8")) if V845.exists() else {}
    candidate_count = v845.get("candidate_count")
    if candidate_count is None:
        candidate_count = len(v845.get("candidates",[]))
    geo_count = None
    if GEOJSON.exists():
        geo_count = len(json.loads(GEOJSON.read_text(encoding="utf-8")).get("features",[]))
    summary = {
        "rtc_scenes_reopened":len(scenes),"vv_vh_assets_examined":sum(len(s["assets"]) for s in scenes),
        "cog_assets_opened":opened,"total_open_attempts":attempts,
        "assets_recovered_after_retry":retry_successes,
        "processing_elevation_tags_found":len(profiles),
        "profiles_with_parsed_pairs":sum(p["tag"]["parsed_pair_count"]>0 for p in profiles),
        "elevation_profile_tag_found":elevation_profile,
        "dem_source_or_version_tag_found":dem_source,
        "rtc_processing_provenance_certified":False,
        "candidate_count_report":candidate_count,"candidate_geojson_feature_count":geo_count,
        "candidate_ranking_modified":False,"candidate_coordinates_modified":False,"leaks_confirmed":0
    }
    report = {
        "version":"V8.62","generated_at_utc":datetime.now(timezone.utc).isoformat(),
        "status":"V862_RTC_COG_RETRY_AUDIT_COMPLETE","scenes":scenes,
        "vv_vh_comparisons":comparisons,"summary":summary,
        "interpretation":{
            "retry_policy":"Sequential per-asset attempts; fresh SAS URL each attempt; exponential backoff 3, 6, 12, 24, 40 seconds; retries only for transient HTTP/network errors.",
            "ProcessingElevation":"An elevation-profile tag only. It is not a DEM-source or DEM-version identifier.",
            "provenance":"No RTC provenance certification unless an authoritative scene-specific processing manifest is linked to the exact item IDs.",
            "candidate_status":"Exploratory anomaly leads only; field verification required."
        },
        "integrity":{
            "synthetic_data_used":False,"coordinates_fabricated":False,
            "candidate_geojson_present":GEOJSON.exists(),"candidate_csv_present":CSV.exists(),
            "candidate_count_consistent":geo_count==candidate_count if geo_count is not None and candidate_count is not None else None,
            "candidate_ranking_modified":False,"candidate_coordinates_modified":False,
            "main_modified":False,"commerce_modified":False,"production_deployed":False
        }
    }
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps({"status":report["status"],"summary":summary,"integrity":report["integrity"],"comparisons":comparisons},indent=2,ensure_ascii=False))

if __name__=="__main__":
    main()
