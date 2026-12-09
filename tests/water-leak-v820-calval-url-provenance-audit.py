#!/usr/bin/env python3
"""V8.20 read-only CalVal URL provenance and identifier traceability audit."""
import csv, hashlib, io, json, re, tempfile, time, zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
import requests

URL="https://cumulus.asf.alaska.edu/PUBLIC/DATA/OPERA/OPERA_RTC_CalValDatabase.zip"
OUT=Path("v820-calval-url-provenance-audit.json")
TARGETS=("T037-078371-IW2","T037-078370-IW2","2026-11-11","2026-11-23","20261111","20261123")
MAX_URLS=500
MAX_SAMPLES=100
KNOWN_HOST_SUFFIXES=("asf.alaska.edu","earthdata.nasa.gov","nasa.gov","jpl.nasa.gov","caltech.edu","esa.int","copernicus.eu","github.com","githubusercontent.com")

def download(path):
    last=None
    for attempt in range(3):
        h=hashlib.sha256(); size=0
        try:
            with requests.get(URL,stream=True,timeout=(30,300),headers={"User-Agent":"ADI-WLF-V8.20-read-only-provenance-audit"}) as r:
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
            Path(path).unlink(missing_ok=True)
            last=f"{type(e).__name__}: {e}"
            if attempt<2: time.sleep(5*(attempt+1))
    return None,0,None,last

def classify_url(raw):
    raw=raw.strip().rstrip(".,);]}")
    try:
        p=urlsplit(raw)
        host=(p.hostname or "").lower().rstrip(".")
        valid=bool(p.scheme and p.netloc and host)
        https=p.scheme.lower()=="https"
        no_userinfo=p.username is None and p.password is None
        normal_port=p.port in (None,443) if p.port is not None or p.scheme else False
        known=any(host==d or host.endswith("."+d) for d in KNOWN_HOST_SUFFIXES)
        return {"url":raw[:1500],"scheme":p.scheme.lower(),"host":host,
          "syntactically_valid":valid,"https":https,"no_userinfo":no_userinfo,
          "standard_port":normal_port,"recognized_domain_suffix":known,
          "target_terms":[t for t in TARGETS if t.lower() in raw.lower()],
          "fragment_present":bool(p.fragment)}
    except Exception as e:
        return {"url":raw[:1500],"syntactically_valid":False,"parse_error":type(e).__name__,
          "target_terms":[t for t in TARGETS if t.lower() in raw.lower()]}

def main():
    report={"version":"V8.20-calval-url-provenance-audit-1.0",
      "generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "mode":"READ_ONLY_URL_SYNTAX_DOMAIN_PROVENANCE_AND_TARGET_TERM_AUDIT",
      "source_archive":URL,"archive_retrieved":False,"http_status":None,
      "archive_size_bytes":0,"archive_sha256":None,"download_error":None,
      "csv_members_found":0,"csv_members_scanned":0,"csv_errors":[],
      "url_fields_scanned":0,"unique_urls_found":0,"urls":[],
      "target_term_url_hits":[],"decision":"AUDIT_NOT_COMPLETED",
      "safety_gates":{"source_rasters_modified":False,"resampling":"NONE",
       "gps_candidates_enabled":False,"leak_diagnosis_enabled":False,
       "production_deployment":False,"main_branch_modified":False,
       "adi_international_commerce_modified":False}}
    with tempfile.TemporaryDirectory() as td:
        zp=Path(td)/"calval.zip"
        status,size,digest,error=download(zp)
        report.update(http_status=status,archive_size_bytes=size,archive_sha256=digest,
          archive_retrieved=error is None,download_error=error)
        if error is None:
            with zipfile.ZipFile(zp) as z:
                csvs=[i for i in z.infolist() if not i.is_dir() and i.filename.lower().endswith(".csv")]
                report["csv_members_found"]=len(csvs)
                url_map={}
                for info in csvs:
                    try:
                        with z.open(info) as raw:
                            reader=csv.DictReader(io.TextIOWrapper(raw,encoding="utf-8-sig",errors="replace",newline=""))
                            for rownum,row in enumerate(reader,start=2):
                                for key,val in row.items():
                                    if key is None or val is None: continue
                                    value=str(val).strip()
                                    if not value: continue
                                    matches=re.findall(r"https?://[^\s\"'<>]+",value,re.I)
                                    if re.search(r"url|uri|href|link|download|http",key,re.I) and not matches:
                                        report["url_fields_scanned"]+=1
                                    for rawurl in matches:
                                        report["url_fields_scanned"]+=1
                                        clean=rawurl.rstrip(".,);]}")
                                        rec=url_map.setdefault(clean,{"first_seen_in":{"archive_path":info.filename,"row":rownum,"column":key},"occurrences":0})
                                        rec["occurrences"]+=1
                                        if any(t.lower() in clean.lower() for t in TARGETS) and len(report["target_term_url_hits"])<MAX_SAMPLES:
                                            report["target_term_url_hits"].append({"archive_path":info.filename,"row":rownum,"column":key,"url":clean[:1500]})
                        report["csv_members_scanned"]+=1
                    except Exception as e:
                        report["csv_errors"].append({"archive_path":info.filename,"error":f"{type(e).__name__}: {e}"})
                report["unique_urls_found"]=len(url_map)
                classified=[]
                for u,meta in sorted(url_map.items()):
                    classified.append({**classify_url(u),**meta})
                report["urls"]=classified[:MAX_URLS]
    urls=report["urls"]
    report["summary"]={"csv_members_found":report["csv_members_found"],
      "csv_members_scanned":report["csv_members_scanned"],"csv_errors":len(report["csv_errors"]),
      "url_fields_scanned":report["url_fields_scanned"],"unique_urls_found":report["unique_urls_found"],
      "urls_retained_in_report":len(urls),
      "syntactically_valid_urls":sum(bool(x.get("syntactically_valid")) for x in urls),
      "https_urls":sum(bool(x.get("https")) for x in urls),
      "recognized_domain_suffix_urls":sum(bool(x.get("recognized_domain_suffix")) for x in urls),
      "urls_with_target_terms":len(report["target_term_url_hits"]),
      "scene_specific_validation_certified":False,
      "external_links_fetched":False}
    report["limitations"]=[
      "This audit validates URL syntax and records host provenance only; it does not fetch external links.",
      "Recognized domain suffixes are a heuristic allowlist, not proof of ownership, authenticity, or current availability.",
      "A URL containing a target burst/date term is a discovery lead, not proof of acquisition-specific CalVal coverage.",
      "No radiometric calibration, geometric accuracy, or scene-level validation is certified.",
      "No coordinates, leak findings, or GPS candidates are generated."
    ]
    report["decision"]="URL_PROVENANCE_AUDIT_COMPLETED_REVIEW_REQUIRED" if report["archive_retrieved"] and report["csv_members_scanned"] else "URL_PROVENANCE_AUDIT_INCOMPLETE"
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps({"decision":report["decision"],"summary":report["summary"],
      "download_error":report["download_error"],"archive_sha256":report["archive_sha256"]},indent=2,ensure_ascii=False))
    return 0 if report["decision"]=="URL_PROVENANCE_AUDIT_COMPLETED_REVIEW_REQUIRED" else 2

if __name__=="__main__":
    raise SystemExit(main())
