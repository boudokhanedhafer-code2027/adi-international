#!/usr/bin/env python3
"""V8.18 read-only cross-table traceability audit of the official OPERA CalVal archive."""
import csv, hashlib, io, json, re, tempfile, time, zipfile
from datetime import datetime, timezone
from pathlib import Path
import requests

URL="https://cumulus.asf.alaska.edu/PUBLIC/DATA/OPERA/OPERA_RTC_CalvalDatabase.zip"
OUT=Path("v818-calval-cross-table-traceability.json")
BURSTS={"T037-078371-IW2","T037-078370-IW2"}
DATES={"2026-11-11","2026-11-23"}
DATE_COMPACT={x.replace("-","") for x in DATES}
MAX_SAMPLES=40
MAX_FIELD_CHARS=500

def norm(s):
 return re.sub(r"[^a-z0-9]","",str(s).lower())

def download(path):
 err=None
 for attempt in range(3):
  h=hashlib.sha256(); size=0
  try:
   with requests.get(URL,stream=True,timeout=(30,300),headers={"User-Agent":"ADI-WLF-V8.18-read-only-CalVal-audit"}) as r:
    r.raise_for_status()
    with open(path,"wb") as f:
     first=True
     for chunk in r.iter_content(8*1024*1024):
      if not chunk: continue
      if first:
       first=False
       if not chunk.startswith(b"PK"): raise ValueError("Downloaded content is not ZIP")
      f.write(chunk); h.update(chunk); size+=len(chunk)
   return r.status_code,size,h.hexdigest(),None
  except Exception as e:
   Path(path).unlink(missing_ok=True); err=f"{type(e).__name__}: {e}"
   if attempt<2: time.sleep(5*(attempt+1))
 return None,0,None,err

def classify(headers,row):
 vals={str(k):("" if v is None else str(v)) for k,v in row.items() if k is not None}
 joined=" | ".join(vals.values())
 n=norm(joined)
 burst_hits=[b for b in BURSTS if norm(b) in n]
 date_hits=[d for d in DATES if d in joined or d.replace("-","") in norm(joined)]
 low=joined.lower()
 platform=any(x in low for x in ["sentinel-1c","sentinel 1c","sentinel1c","s1c"])
 orbit=bool(re.search(r"(?:relative\\s*)?orbit[^0-9]{0,12}0*37\\b",low)) or bool(re.search(r"(?<![0-9])37(?![0-9])",low))
 pol=any(re.search(r"(?<![a-z])"+p+r"(?![a-z])",low) for p in ("vv","vh"))
 link_fields={k:v[:MAX_FIELD_CHARS] for k,v in vals.items() if re.search(r"url|link|href|path|file|granule|product|scene|identifier|id$",k,re.I) and v}
 return vals,burst_hits,date_hits,platform,orbit,pol,link_fields

def main():
 report={"version":"V8.18-calval-cross-table-traceability-1.0",
  "generated_at_utc":datetime.now(timezone.utc).isoformat(),
  "mode":"READ_ONLY_STREAMING_CSV_INVENTORY_AND_ROW_LEVEL_IDENTIFIER_SEARCH",
  "source":URL,"archive_retrieved":False,"http_status":None,"archive_size_bytes":None,
  "archive_sha256":None,"download_error":None,"archive_member_count":0,
  "csv_members_found":0,"csv_members_scanned":0,"csv_scan_errors":[],
  "tables":[],"row_match_summary":{"rows_with_target_burst":0,"rows_with_target_date":0,
   "rows_with_burst_and_date_same_row":0,"rows_with_date_platform_orbit_polarization":0,
   "rows_with_burst_date_platform_orbit_polarization":0},
  "decision":"AUDIT_NOT_COMPLETED",
  "safety_gates":{"source_rasters_modified":False,"resampling":"NONE","gps_candidates_enabled":False,
   "leak_diagnosis_enabled":False,"production_deployment":False,"main_branch_modified":False,
   "adi_international_commerce_modified":False}}
 with tempfile.TemporaryDirectory() as td:
  zp=Path(td)/"calval.zip"
  status,size,digest,error=download(zp)
  report.update(http_status=status,archive_size_bytes=size,archive_sha256=digest,
   archive_retrieved=error is None,download_error=error)
  if error is None:
   with zipfile.ZipFile(zp) as z:
    infos=[i for i in z.infolist() if not i.is_dir()]
    report["archive_member_count"]=len(infos)
    csvs=[i for i in infos if i.filename.lower().endswith(".csv")]
    report["csv_members_found"]=len(csvs)
    for info in csvs:
     table={"archive_path":info.filename,"uncompressed_size":info.file_size,
      "rows_scanned":0,"headers":[],"rows_with_target_burst":0,"rows_with_target_date":0,
      "rows_with_burst_and_date_same_row":0,"rows_with_date_platform_orbit_polarization":0,
      "rows_with_burst_date_platform_orbit_polarization":0,"samples":[],"error":None}
     try:
      with z.open(info) as raw:
       text=io.TextIOWrapper(raw,encoding="utf-8-sig",errors="replace",newline="")
       reader=csv.DictReader(text)
       table["headers"]=(reader.fieldnames or [])[:250]
       for row in reader:
        table["rows_scanned"]+=1
        vals,bursts,dates,platform,orbit,pol,links=classify(table["headers"],row)
        if bursts:
         table["rows_with_target_burst"]+=1
         report["row_match_summary"]["rows_with_target_burst"]+=1
        if dates:
         table["rows_with_target_date"]+=1
         report["row_match_summary"]["rows_with_target_date"]+=1
        if bursts and dates:
         table["rows_with_burst_and_date_same_row"]+=1
         report["row_match_summary"]["rows_with_burst_and_date_same_row"]+=1
        date_combo=bool(dates and platform and orbit and pol)
        full_combo=bool(bursts and dates and platform and orbit and pol)
        if date_combo:
         table["rows_with_date_platform_orbit_polarization"]+=1
         report["row_match_summary"]["rows_with_date_platform_orbit_polarization"]+=1
        if full_combo:
         table["rows_with_burst_date_platform_orbit_polarization"]+=1
         report["row_match_summary"]["rows_with_burst_date_platform_orbit_polarization"]+=1
        if (bursts or dates) and len(table["samples"])<MAX_SAMPLES:
         selected={}
         for k,v in vals.items():
          if re.search(r"date|time|burst|track|orbit|polar|platform|sensor|product|granule|scene|file|url|link|calval|valid|site|id",k,re.I):
           selected[k]=v[:MAX_FIELD_CHARS]
         table["samples"].append({"burst_hits":bursts,"date_hits":dates,
          "platform_hint":platform,"relative_orbit_37_hint":orbit,"vv_vh_hint":pol,
          "selected_fields":selected,"link_like_fields":links,
          "same_row_cooccurrence_only":True})
      report["csv_members_scanned"]+=1
     except Exception as e:
      table["error"]=f"{type(e).__name__}: {e}"
      report["csv_scan_errors"].append({"file":info.filename,"error":table["error"]})
     report["tables"].append(table)
 report["summary"]={"csv_members_found":report["csv_members_found"],
  "csv_members_scanned":report["csv_members_scanned"],
  "csv_scan_errors":len(report["csv_scan_errors"]),
  "rows_with_target_burst":report["row_match_summary"]["rows_with_target_burst"],
  "rows_with_target_date":report["row_match_summary"]["rows_with_target_date"],
  "rows_with_burst_and_date_same_row":report["row_match_summary"]["rows_with_burst_and_date_same_row"],
  "rows_with_date_platform_orbit_polarization":report["row_match_summary"]["rows_with_date_platform_orbit_polarization"],
  "rows_with_burst_date_platform_orbit_polarization":report["row_match_summary"]["rows_with_burst_date_platform_orbit_polarization"],
  "scene_specific_validation_certified":False,
  "interpretation":"Row-level matches are discovery clues only. Even a same-row burst/date/platform/orbit/polarization match is not a scene-specific validation certificate unless the source table's documented semantics explicitly establish that relationship."}
 report["limitations"]=[
  "Only CSV members in the official archive are scanned; PDF/image and TIFF contents are not interpreted in this version.",
  "Text fields may contain identifiers or dates in formats not recognized by this search.",
  "A row co-occurrence or linked URL is not by itself proof of calibration or geolocation validation.",
  "No inference of units, independent radiometric calibration, or absolute AOI accuracy is made.",
  "No coordinates, leak findings, or GPS candidates are generated."
 ]
 report["decision"]="FULL_CSV_CROSS_TABLE_TRACEABILITY_AUDIT_COMPLETED_REVIEW_REQUIRED" if report["archive_retrieved"] and report["csv_members_scanned"] else "CSV_AUDIT_INCOMPLETE_OR_DOWNLOAD_FAILED"
 OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
 print(json.dumps({"decision":report["decision"],"summary":report["summary"],
  "row_match_summary":report["row_match_summary"],"errors":report["csv_scan_errors"],
  "archive_sha256":report["archive_sha256"]},indent=2,ensure_ascii=False))
 return 0 if report["archive_retrieved"] and report["csv_members_scanned"] else 2

if __name__=="__main__": raise SystemExit(main())
