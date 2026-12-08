#!/usr/bin/env python3
import csv, hashlib, importlib.util, json, re, tempfile, time, zipfile, io
from datetime import datetime, timezone
from pathlib import Path
import requests

BASE_SCRIPT=Path("tests/water-leak-v8138-acquisition-validation-applicability.py")
OUT=Path("v814-calval-table-schema-audit.json")
URL="https://cumulus.asf.alaska.edu/PUBLIC/DATA/OPERA/OPERA_RTC_CalvalDatabase.zip"
TARGETS={"opera_rtc_table.csv","opera_rtc_static_table.csv"}

def get_inventory():
    spec=importlib.util.spec_from_file_location("v8138_base",BASE_SCRIPT)
    mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); mod.main()
    p=Path("v8138-acquisition-validation-applicability.json")
    if not p.exists(): raise RuntimeError("V8.13.8 inventory missing")
    return json.loads(p.read_text(encoding="utf-8"))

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

def norm(s): return re.sub(r"[^a-z0-9]","",str(s).lower())
def main():
    base=get_inventory(); products=base.get("acquisition_level_checks",[])
    out={"version":"V8.14-calval-table-schema-audit-1.0","generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "mode":"READ_ONLY_CALVAL_TABLE_SCHEMA_AND_ACQUISITION_KEY_AUDIT","source":URL,"archive_retrieved":False,
      "http_status":None,"archive_size_bytes":None,"archive_sha256":None,"download_error":None,
      "table_files_found":[],"table_schemas":[],"table_date_ranges":[],"acquisitions_checked":len(products),
      "per_acquisition_evidence":[],"decision":"CALVAL_TABLE_AUDIT_NOT_COMPLETED",
      "safety_gates":{"source_rasters_modified":False,"resampling":"NONE","gps_candidates_enabled":False,
      "leak_diagnosis_enabled":False,"production_deployment":False,"main_branch_modified":False,
      "adi_international_commerce_modified":False}}
    with tempfile.TemporaryDirectory() as td:
        archive=Path(td)/"calval.zip"
        status,size,digest,error=download(archive)
        out.update(http_status=status,archive_size_bytes=size,archive_sha256=digest,archive_retrieved=error is None,download_error=error)
        if error is None:
            with zipfile.ZipFile(archive) as z:
                targets=[i.filename for i in z.infolist() if not i.is_dir() and Path(i.filename).name.lower() in TARGETS]
                out["table_files_found"]=targets; tables=[]
                for name in targets:
                    with z.open(name) as raw:
                        reader=csv.DictReader(io.TextIOWrapper(raw,encoding="utf-8-sig",errors="replace",newline=""))
                        fields=reader.fieldnames or []; rows=list(reader)
                    tables.append((name,rows))
                    datecols=[k for k in fields if re.search(r"date|time|acq",k,re.I)]
                    datevals=[str(row.get(k,"")) for row in rows for k in datecols if row.get(k)]
                    out["table_schemas"].append({"path":name,"columns":fields,"row_count":len(rows),"sample_rows":rows[:2]})
                    out["table_date_ranges"].append({"path":name,"date_like_columns":datecols,"date_like_value_samples":datevals[:30],"date_like_value_count":len(datevals)})
                for p in products:
                    pname=str(p.get("product_name","")); burst=str(p.get("burst_id",""))
                    date=str(p.get("acquisition_date","")); compact=date.replace("-","")
                    platform=str(p.get("platform","")).replace("Sentinel-","S"); pol=str(p.get("polarization",""))
                    ev=[]
                    for tname,rows in tables:
                        for idx,row in enumerate(rows):
                            txt=" | ".join(str(v) for v in row.values() if v is not None)
                            nt=norm(txt)
                            bh=bool(burst and norm(burst) in nt)
                            dh=bool(compact and compact in re.sub(r"[^0-9]","",txt))
                            ph=bool(platform and norm(platform) in nt)
                            poh=bool(pol and re.search(r"(?<![A-Za-z0-9])"+re.escape(pol)+r"(?![A-Za-z0-9])",txt,re.I))
                            ih=bool(pname and norm(pname) in nt)
                            if ih or (bh and dh) or (dh and ph and poh):
                                ev.append({"table":tname,"row_number":idx+2,"product_identifier_match":ih,
                                  "burst_match":bh,"date_match":dh,"platform_match":ph,"polarization_match":poh,"row_excerpt":txt[:1600]})
                    out["per_acquisition_evidence"].append({"product_name":pname,"burst_id":burst,"acquisition_date":date,
                      "platform":p.get("platform"),"polarization":pol,"candidate_table_rows":ev,
                      "exact_product_identifier_found":any(x["product_identifier_match"] for x in ev),
                      "burst_and_date_context_found":any(x["burst_match"] and x["date_match"] for x in ev),
                      "scene_specific_validation_certificate_established":False})
    out["decision"]="CALVAL_TABLES_PARSED_CANDIDATE_ROWS_REVIEW_REQUIRED" if out["archive_retrieved"] else "CALVAL_TABLE_DOWNLOAD_FAILED"
    out["interpretation"]=["Table row matches are discovery evidence, not automatically a scene-specific validation certificate.",
      "Burst/date/platform/polarization co-occurrence requires review against the table schema and linked validation report.",
      "Static lookup tables are not treated as acquisition-level validation records.",
      "No match does not prove absence of validation if alternate identifiers are used.",
      "No radiometric calibration or absolute geolocation certification is asserted for Abobo acquisitions."]
    OUT.write_text(json.dumps(out,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps(out,indent=2,ensure_ascii=False))
    return 0
if __name__=="__main__": raise SystemExit(main())
