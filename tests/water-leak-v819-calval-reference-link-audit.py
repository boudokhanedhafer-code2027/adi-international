#!/usr/bin/env python3
"""V8.19 read-only audit of CalVal archive references, CSV links and PDF hyperlinks."""
import csv, hashlib, io, json, re, tempfile, time, zipfile
from datetime import datetime, timezone
from pathlib import Path
import requests
from pypdf import PdfReader

URL="https://cumulus.asf.alaska.edu/PUBLIC/DATA/OPERA/OPERA_RTC_CalvalDatabase.zip"
OUT=Path("v819-calval-reference-link-audit.json")
TARGET_BURSTS=("T037-078371-IW2","T037-078370-IW2")
TARGET_DATES=("2026-11-11","2026-11-23")
MAX_LINKS=250
MAX_TEXT_HITS=100

def download(path):
    last=None
    for attempt in range(3):
        h=hashlib.sha256(); size=0
        try:
            with requests.get(URL,stream=True,timeout=(30,300),headers={"User-Agent":"ADI-WLF-V8.19-read-only-reference-audit"}) as r:
                r.raise_for_status()
                with open(path,"wb") as f:
                    first=True
                    for chunk in r.iter_content(8*1024*1024):
                        if not chunk: continue
                        if first:
                            first=False
                            if not chunk.startswith(b"PK"): raise ValueError("Response is not a ZIP archive")
                        f.write(chunk); h.update(chunk); size+=len(chunk)
                return r.status_code,size,h.hexdigest(),None
        except Exception as e:
            Path(path).unlink(missing_ok=True); last=f"{type(e).__name__}: {e}"
            if attempt<2: time.sleep(5*(attempt+1))
    return None,0,None,last

def main():
    report={
      "version":"V8.19-calval-reference-link-audit-1.0",
      "generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "mode":"READ_ONLY_ARCHIVE_PATH_CSV_LINK_AND_PDF_HYPERLINK_AUDIT",
      "source":URL,"archive_retrieved":False,"http_status":None,
      "archive_size_bytes":None,"archive_sha256":None,"download_error":None,
      "archive_member_count":0,"member_path_target_hits":[],
      "csv_members_found":0,"csv_members_scanned":0,"csv_scan_errors":[],
      "csv_link_field_count":0,"csv_unique_links":[],"csv_target_identifier_link_hits":[],
      "pdf_members_found":0,"pdf_members_scanned":0,"pdf_scan_errors":[],
      "pdf_pages_scanned":0,"pdf_uri_annotations":[],"pdf_text_url_hits":[],
      "pdf_target_term_hits":[],"decision":"AUDIT_NOT_COMPLETED",
      "safety_gates":{"source_rasters_modified":False,"resampling":"NONE",
       "gps_candidates_enabled":False,"leak_diagnosis_enabled":False,
       "production_deployment":False,"main_branch_modified":False,
       "adi_international_commerce_modified":False}
    }
    with tempfile.TemporaryDirectory() as td:
        zp=Path(td)/"calval.zip"
        status,size,digest,error=download(zp)
        report.update(http_status=status,archive_size_bytes=size,archive_sha256=digest,
                      archive_retrieved=error is None,download_error=error)
        if error is None:
            with zipfile.ZipFile(zp) as z:
                files=[i for i in z.infolist() if not i.is_dir()]
                report["archive_member_count"]=len(files)
                for info in files:
                    low=info.filename.lower()
                    hits=[x for x in TARGET_BURSTS if x.lower() in low]
                    hits += [x for x in TARGET_DATES if x in info.filename]
                    if hits:
                        report["member_path_target_hits"].append({"path":info.filename,"hits":hits})
                csvs=[i for i in files if i.filename.lower().endswith(".csv")]
                pdfs=[i for i in files if i.filename.lower().endswith(".pdf")]
                report["csv_members_found"]=len(csvs); report["pdf_members_found"]=len(pdfs)
                link_set=set()
                for info in csvs:
                    try:
                        with z.open(info) as raw:
                            reader=csv.DictReader(io.TextIOWrapper(raw,encoding="utf-8-sig",errors="replace",newline=""))
                            for row in reader:
                                for key,val in row.items():
                                    if key is None or val is None: continue
                                    value=str(val).strip()
                                    if not value: continue
                                    if re.search(r"url|uri|href|link|download|http",key,re.I) or re.search(r"https?://",value,re.I):
                                        report["csv_link_field_count"]+=1
                                        if re.search(r"https?://",value,re.I):
                                            for u in re.findall(r"https?://[^\s\"'<>]+",value):
                                                link_set.add(u.rstrip(".,);]"))
                                                if any(t.lower() in u.lower() for t in TARGET_BURSTS+TARGET_DATES):
                                                    report["csv_target_identifier_link_hits"].append({"archive_path":info.filename,"field":key,"url":u[:1000]})
                        report["csv_members_scanned"]+=1
                    except Exception as e:
                        report["csv_scan_errors"].append({"file":info.filename,"error":f"{type(e).__name__}: {e}"})
                report["csv_unique_links"]=sorted(link_set)[:MAX_LINKS]
                for info in pdfs:
                    try:
                        dest=Path(td)/("pdf_"+str(report["pdf_members_scanned"])+".pdf")
                        with z.open(info) as src, open(dest,"wb") as dst:
                            while True:
                                chunk=src.read(4*1024*1024)
                                if not chunk: break
                                dst.write(chunk)
                        reader=PdfReader(str(dest),strict=False)
                        page_hits=[]
                        for idx,page in enumerate(reader.pages):
                            report["pdf_pages_scanned"]+=1
                            txt=page.extract_text() or ""
                            terms=[t for t in TARGET_BURSTS+TARGET_DATES if t.lower() in txt.lower()]
                            urls=re.findall(r"https?://[^\s\"'<>]+",txt,re.I)
                            if terms and len(report["pdf_target_term_hits"])<MAX_TEXT_HITS:
                                page_hits.append({"page":idx+1,"terms":terms,"text_excerpt":txt[:1200]})
                            for u in urls:
                                if len(report["pdf_text_url_hits"])<MAX_LINKS:
                                    report["pdf_text_url_hits"].append({"pdf":info.filename,"page":idx+1,"url":u.rstrip(".,);]")[:1000]})
                            try:
                                for annot in page.get("/Annots",[]):
                                    obj=annot.get_object()
                                    action=obj.get("/A")
                                    if action and action.get("/URI"):
                                        uri=str(action.get("/URI"))
                                        if len(report["pdf_uri_annotations"])<MAX_LINKS:
                                            report["pdf_uri_annotations"].append({"pdf":info.filename,"page":idx+1,"uri":uri[:1000]})
                            except Exception:
                                pass
                        report["pdf_target_term_hits"].extend([{"pdf":info.filename,**x} for x in page_hits])
                        report["pdf_members_scanned"]+=1
                    except Exception as e:
                        report["pdf_scan_errors"].append({"file":info.filename,"error":f"{type(e).__name__}: {e}"})
    report["summary"]={
      "archive_members":report["archive_member_count"],
      "csv_members_found":report["csv_members_found"],"csv_members_scanned":report["csv_members_scanned"],
      "csv_scan_errors":len(report["csv_scan_errors"]),"csv_link_field_count":report["csv_link_field_count"],
      "unique_csv_urls_captured":len(report["csv_unique_links"]),
      "pdf_members_found":report["pdf_members_found"],"pdf_members_scanned":report["pdf_members_scanned"],
      "pdf_pages_scanned":report["pdf_pages_scanned"],"pdf_scan_errors":len(report["pdf_scan_errors"]),
      "pdf_uri_annotations_found":len(report["pdf_uri_annotations"]),
      "pdf_text_urls_found":len(report["pdf_text_url_hits"]),
      "archive_member_paths_with_target_identifiers":len(report["member_path_target_hits"]),
      "target_identifier_urls_found":len(report["csv_target_identifier_link_hits"]),
      "scene_specific_validation_certified":False
    }
    report["limitations"]=[
      "URLs and hyperlinks are catalogued as leads only; no external URL is automatically opened or trusted.",
      "A linked reference is not itself proof that the eight target acquisitions were included in validation.",
      "PDF text extraction and annotations may omit scanned images, embedded objects, or dynamically linked records.",
      "No independent radiometric calibration, geolocation accuracy, or acquisition-specific validation is certified.",
      "No coordinates, leak findings, or GPS candidates are generated."
    ]
    report["decision"]="ARCHIVE_REFERENCE_AND_LINK_AUDIT_COMPLETED_REVIEW_REQUIRED" if report["archive_retrieved"] and report["csv_members_scanned"] and report["pdf_members_scanned"] else "REFERENCE_AUDIT_INCOMPLETE"
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps({"decision":report["decision"],"summary":report["summary"],
      "member_path_target_hits":report["member_path_target_hits"],
      "pdf_target_term_hits":report["pdf_target_term_hits"][:10],
      "pdf_uri_annotations":report["pdf_uri_annotations"][:10],
      "csv_target_identifier_link_hits":report["csv_target_identifier_link_hits"][:10],
      "archive_sha256":report["archive_sha256"]},indent=2,ensure_ascii=False))
    return 0 if report["decision"]=="ARCHIVE_REFERENCE_AND_LINK_AUDIT_COMPLETED_REVIEW_REQUIRED" else 2

if __name__=="__main__":
    raise SystemExit(main())
