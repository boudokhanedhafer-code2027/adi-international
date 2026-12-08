#!/usr/bin/env python3
"""V8.14 read-only CalVal table schema and alternate-key audit.
Self-contained: does not import the earlier raster QA chain or require numpy/rasterio.
The eight target acquisitions are the already-audited Sentinel-1C burst/date/polarization
combinations. This script only examines the official CalVal CSV tables.
"""
import csv, hashlib, json, re, tempfile, time, zipfile, io
from datetime import datetime, timezone
from pathlib import Path
import requests

OUT=Path("v814-calval-table-schema-audit.json")
URL="https://cumulus.asf.alaska.edu/PUBLIC/DATA/OPERA/OPERA_RTC_CalvalDatabase.zip"
TARGETS={"opera_rtc_table.csv","opera_rtc_static_table.csv"}
BURSTS=("T037-078371-IW2","T037-078370-IW2")
DATES=("2026-11-11","2026-11-23")
POLS=("VV","VH")
PRODUCTS=[
 {"product_key":f"Sentinel-1C|descending|37|{burst}|{date}|{pol}",
  "platform":"Sentinel-1C","orbit_direction":"DESCENDING","relative_orbit":"37",
  "burst_id":burst,"acquisition_date":date,"polarization":pol}
 for burst in BURSTS for date in DATES for pol in POLS
]

def download(path):
    h=hashlib.sha256(); total=0; status=None; last=None
    for attempt in range(3):
        try:
            with requests.get(URL,headers={"User-Agent":"ADI-Water-Leak-Finder-V8.14-read-only"},stream=True,timeout=(30,240)) as r:
                r.raise_for_status(); status=r.status_code; first=True
                with open(path,"wb") as f:
                    for chunk in r.iter_content(8*1024*1024):
                        if not chunk: continue
                        if first:
                            first=False
                            if not chunk.startswith(b"PK"): raise ValueError("Response is not a ZIP stream")
                        f.write(chunk); h.update(chunk); total+=len(chunk)
            return status,total,h.hexdigest(),None
        except Exception as e:
            last=f"{type(e).__name__}: {e}"
            Path(path).unlink(missing_ok=True); total=0; h=hashlib.sha256()
            if attempt<2: time.sleep(4*(attempt+1))
    return status,total,None,last

def norm(s):
    return re.sub(r"[^a-z0-9]","",str(s).lower())

def row_evidence(row, product):
    # Normalize column names so common CSV naming conventions are discoverable.
    values={norm(k):str(v or "") for k,v in row.items()}
    all_text=" | ".join(values.values())
    burst=product["burst_id"]
    date=product["acquisition_date"]
    pol=product["polarization"]
    # Search both normalized row content and individually labelled fields.
    burst_hit=norm(burst) in norm(all_text) or norm(burst.replace("-","_")) in norm(all_text)
    date_digits=re.sub(r"[^0-9]","",date)
    row_digits=re.sub(r"[^0-9]","",all_text)
    date_hit=bool(date_digits and date_digits in row_digits)
    platform_hit=any(x in norm(all_text) for x in ("sentinel1c","s1c","sentinel1"))
    pol_hit=bool(re.search(r"(?<![A-Za-z0-9])"+re.escape(pol)+r"(?![A-Za-z0-9])",all_text,re.I))
    # A full scene ID is not known in this table audit; never claim exact granule identity.
    return {"burst_match":burst_hit,"date_match":date_hit,"platform_match":platform_hit,
            "polarization_match":pol_hit,"row_excerpt":" | ".join(f"{k}={v}" for k,v in row.items())[:1600]}

def main():
    out={"version":"V8.14-calval-table-schema-audit-1.1",
      "generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "mode":"READ_ONLY_CALVAL_TABLE_SCHEMA_AND_ALTERNATE_KEY_AUDIT",
      "source":URL,"archive_retrieved":False,"http_status":None,"archive_size_bytes":None,
      "archive_sha256":None,"download_error":None,"table_files_found":[],"table_schemas":[],
      "table_date_ranges":[],"acquisitions_checked":len(PRODUCTS),"per_acquisition_evidence":[],
      "decision":"CALVAL_TABLE_AUDIT_NOT_COMPLETED",
      "safety_gates":{"source_rasters_modified":False,"resampling":"NONE","gps_candidates_enabled":False,
      "leak_diagnosis_enabled":False,"production_deployment":False,"main_branch_modified":False,
      "adi_international_commerce_modified":False}}
    with tempfile.TemporaryDirectory() as td:
        archive=Path(td)/"calval.zip"
        status,size,digest,error=download(archive)
        out.update(http_status=status,archive_size_bytes=size,archive_sha256=digest,
                   archive_retrieved=error is None,download_error=error)
        if error is None:
            with zipfile.ZipFile(archive) as z:
                targets=[i.filename for i in z.infolist() if not i.is_dir() and Path(i.filename).name.lower() in TARGETS]
                out["table_files_found"]=targets
                tables=[]
                for name in targets:
                    with z.open(name) as raw:
                        reader=csv.DictReader(io.TextIOWrapper(raw,encoding="utf-8-sig",errors="replace",newline=""))
                        fields=reader.fieldnames or []
                        rows=list(reader)
                    tables.append((name,rows))
                    datecols=[k for k in fields if re.search(r"date|time|acq",k,re.I)]
                    datevals=[str(row.get(k,"")) for row in rows for k in datecols if row.get(k)]
                    out["table_schemas"].append({"path":name,"columns":fields,"row_count":len(rows),
                                                  "sample_rows":rows[:2]})
                    out["table_date_ranges"].append({"path":name,"date_like_columns":datecols,
                        "date_like_value_samples":datevals[:30],"date_like_value_count":len(datevals)})
                for product in PRODUCTS:
                    evidence=[]
                    for table,rows in tables:
                        for idx,row in enumerate(rows):
                            ev=row_evidence(row,product)
                            # Include a row if it matches at least two independent target dimensions.
                            score=sum(bool(ev[k]) for k in ("burst_match","date_match","platform_match","polarization_match"))
                            if score>=2:
                                evidence.append({"table":table,"row_number":idx+2,**ev})
                    out["per_acquisition_evidence"].append({**product,"candidate_table_rows":evidence,
                        "burst_and_date_context_found":any(x["burst_match"] and x["date_match"] for x in evidence),
                        "all_four_dimensions_cooccur":any(all(x[k] for k in
                            ("burst_match","date_match","platform_match","polarization_match")) for x in evidence),
                        "exact_granule_validation_certificate_established":False})
    out["summary"]={"tables_found":len(out["table_files_found"]),
      "rows_checked":sum(x["row_count"] for x in out["table_schemas"]),
      "acquisitions_with_any_candidate_row":sum(bool(x["candidate_table_rows"]) for x in out["per_acquisition_evidence"]),
      "acquisitions_with_burst_date_context":sum(x["burst_and_date_context_found"] for x in out["per_acquisition_evidence"]),
      "acquisitions_with_all_four_dimensions_cooccurring":sum(x["all_four_dimensions_cooccur"] for x in out["per_acquisition_evidence"]),
      "scene_specific_validation_certified":False}
    out["decision"]=("CALVAL_TABLES_PARSED_CANDIDATE_ROWS_REVIEW_REQUIRED" if out["archive_retrieved"]
                    else "CALVAL_TABLE_DOWNLOAD_FAILED")
    out["interpretation"]=[
      "The audit is self-contained and does not import earlier raster scripts or require numpy/rasterio.",
      "Burst/date/platform/polarization row co-occurrence is discovery evidence only, not a granule-level validation certificate.",
      "The static lookup table is not treated as acquisition-level validation evidence without schema review.",
      "No match does not prove absence of validation; alternate identifiers or separate linked reports may be used.",
      "No radiometric calibration or absolute geolocation certification is asserted for the Abobo acquisitions."]
    OUT.write_text(json.dumps(out,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps(out,indent=2,ensure_ascii=False))
    return 0 if out["archive_retrieved"] else 2

if __name__=="__main__": raise SystemExit(main())
