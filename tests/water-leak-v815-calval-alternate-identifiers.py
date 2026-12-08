#!/usr/bin/env python3
"""V8.15 read-only deep audit of OPERA CalVal alternate identifiers and linked product references."""
import csv, hashlib, io, json, re, tempfile, time, zipfile
from datetime import datetime, timezone
from pathlib import Path
import requests

URL = "https://cumulus.asf.alaska.edu/PUBLIC/DATA/OPERA/OPERA_RTC_CalvalDatabase.zip"
OUT = Path("v815-calval-alternate-identifiers.json")
TARGETS = [
    {"burst":"T037-078371-IW2","date":"2026-11-11","date_compact":"20261111","platform":"S1C","polarizations":["VV","VH"]},
    {"burst":"T037-078371-IW2","date":"2026-11-23","date_compact":"20261123","platform":"S1C","polarizations":["VV","VH"]},
    {"burst":"T037-078370-IW2","date":"2026-11-11","date_compact":"20261111","platform":"S1C","polarizations":["VV","VH"]},
    {"burst":"T037-078370-IW2","date":"2026-11-23","date_compact":"20261123","platform":"S1C","polarizations":["VV","VH"]},
]
TABLE_NAMES = {"opera_rtc_table.csv", "opera_rtc_static_table.csv"}

def norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s).lower())

def download(path):
    digest=hashlib.sha256(); size=0; status=None; err=None
    for attempt in range(3):
        try:
            with requests.get(URL, stream=True, timeout=(30,300), headers={"User-Agent":"ADI-WLF-V8.15-read-only-audit"}) as r:
                r.raise_for_status(); status=r.status_code
                with open(path,"wb") as f:
                    first=True
                    for chunk in r.iter_content(8*1024*1024):
                        if not chunk: continue
                        if first:
                            first=False
                            if not chunk.startswith(b"PK"): raise ValueError("Downloaded response is not a ZIP archive")
                        f.write(chunk); digest.update(chunk); size+=len(chunk)
            return status,size,digest.hexdigest(),None
        except Exception as e:
            err=f"{type(e).__name__}: {e}"
            Path(path).unlink(missing_ok=True); size=0; digest=hashlib.sha256()
            if attempt<2: time.sleep(5*(attempt+1))
    return status,size,None,err

def field_matches(row, target):
    hits=[]
    burst_norm=norm(target["burst"])
    date=target["date"]
    compact=target["date_compact"]
    for key,value in row.items():
        value=str(value or "")
        if not value: continue
        vnorm=norm(value)
        reasons=[]
        if burst_norm in vnorm: reasons.append("burst_identifier")
        if date in value or compact in re.sub(r"[^0-9]","",value): reasons.append("acquisition_date")
        if target["platform"].lower() in value.lower() or "sentinel-1c" in value.lower(): reasons.append("platform")
        if re.search(r"(?<![A-Za-z0-9])(?:VV|VH)(?![A-Za-z0-9])",value,re.I):
            # Polarization is reported as a generic field hit; it is not enough to identify a target product.
            reasons.append("polarization_token")
        if reasons:
            hits.append({"column":key,"reasons":reasons,"value_excerpt":value[:1200]})
    return hits

def main():
    report={
      "version":"V8.15-calval-alternate-identifiers-1.0",
      "generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "mode":"READ_ONLY_FIELD_LEVEL_ALTERNATE_IDENTIFIER_AND_LINKED_REFERENCE_AUDIT",
      "source":URL,"archive_retrieved":False,"http_status":None,"archive_size_bytes":None,
      "archive_sha256":None,"download_error":None,"tables":[],"targets":[],
      "decision":"CALVAL_ALTERNATE_IDENTIFIER_AUDIT_NOT_COMPLETED",
      "safety_gates":{"source_rasters_modified":False,"resampling":"NONE","gps_candidates_enabled":False,
        "leak_diagnosis_enabled":False,"production_deployment":False,"main_branch_modified":False,
        "adi_international_commerce_modified":False}
    }
    with tempfile.TemporaryDirectory() as td:
        zp=Path(td)/"calval.zip"
        status,size,digest,error=download(zp)
        report.update(http_status=status,archive_size_bytes=size,archive_sha256=digest,
                      archive_retrieved=error is None,download_error=error)
        if error is None:
            with zipfile.ZipFile(zp) as z:
                members=[x for x in z.infolist() if not x.is_dir() and Path(x.filename).name.lower() in TABLE_NAMES]
                for info in members:
                    table={"path":info.filename,"row_count":0,"columns":[],"column_nonempty_counts":{},
                           "column_identifier_examples":{},"candidate_rows":[]}
                    target_rows={t["burst"]+"|"+t["date"]:[] for t in TARGETS}
                    with z.open(info) as raw:
                        reader=csv.DictReader(io.TextIOWrapper(raw,encoding="utf-8-sig",errors="replace",newline=""))
                        table["columns"]=reader.fieldnames or []
                        for rownum,row in enumerate(reader,start=2):
                            table["row_count"]+=1
                            for k,v in row.items():
                                if v:
                                    table["column_nonempty_counts"][k]=table["column_nonempty_counts"].get(k,0)+1
                                    if re.search(r"OPERA_L2_RTC|S1[A-D]_IW_|https?://",str(v),re.I):
                                        examples=table["column_identifier_examples"].setdefault(k,[])
                                        if len(examples)<3 and str(v) not in examples: examples.append(str(v)[:1200])
                            row_hits=[]
                            for t in TARGETS:
                                hits=field_matches(row,t)
                                reasons=sorted({reason for h in hits for reason in h["reasons"]})
                                if "burst_identifier" in reasons or "acquisition_date" in reasons:
                                    entry={"burst":t["burst"],"date":t["date"],"field_hits":hits,
                                           "reason_dimensions":reasons,"row_number":rownum}
                                    target_rows[t["burst"]+"|"+t["date"]].append(entry)
                                    row_hits.append(entry)
                            if row_hits and len(table["candidate_rows"])<200:
                                table["candidate_rows"].append({"row_number":rownum,"matches":row_hits})
                    table["candidate_row_count"]=sum(len(v) for v in target_rows.values())
                    table["per_target_counts"]=[{"burst":k.split("|")[0],"date":k.split("|")[1],"candidate_rows":len(v),
                      "burst_and_date_same_row":any("burst_identifier" in e["reason_dimensions"] and "acquisition_date" in e["reason_dimensions"] for e in v),
                      "exact_granule_validation_certificate_established":False} for k,v in target_rows.items()]
                    table["linked_reference_fields"]=[k for k in table["columns"] if re.search(r"url|scene|opera|product|granule|id",k,re.I)]
                    report["tables"].append(table)
    total_rows=sum(t["row_count"] for t in report["tables"])
    total_candidates=sum(t["candidate_row_count"] for t in report["tables"])
    exact_context=sum(1 for t in report["tables"] for x in t["per_target_counts"] if x["burst_and_date_same_row"])
    report["summary"]={"tables_found":len(report["tables"]),"rows_checked":total_rows,
      "candidate_rows_containing_burst_or_date":total_candidates,
      "target_burst_date_pairs_with_same_row_context":exact_context,
      "scene_specific_validation_certified":False,
      "interpretation":"Field-level identifiers and linked URLs are discovery evidence only. A row-level match is not a validation certificate for a specific RTC granule or acquisition."}
    report["decision"]="ALTERNATE_IDENTIFIER_AND_LINK_AUDIT_COMPLETED_REVIEW_REQUIRED" if report["archive_retrieved"] else "CALVAL_ALTERNATE_IDENTIFIER_DOWNLOAD_FAILED"
    report["limitations"]=[
      "The four target burst/date pairs are derived from the prior V8.13 acquisition inventory.",
      "Exact Sentinel-1 SLC scene IDs for the target acquisitions were not supplied to this audit and are not inferred.",
      "A burst/date or platform/polarization text match does not certify calibration or geolocation for a specific granule.",
      "A missing match does not prove absence of validation in external reports or other databases.",
      "No coordinates, leak claims, or GPS candidates are generated."
    ]
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps(report,indent=2,ensure_ascii=False))
    return 0 if report["archive_retrieved"] else 2

if __name__=="__main__":
    raise SystemExit(main())
