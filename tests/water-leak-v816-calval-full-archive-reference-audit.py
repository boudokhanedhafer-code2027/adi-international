#!/usr/bin/env python3
"""V8.16 read-only inventory and text-reference audit of the official OPERA CalVal archive."""
import csv, hashlib, io, json, re, tempfile, time, zipfile
from datetime import datetime, timezone
from pathlib import Path
import requests

URL = "https://cumulus.asf.alaska.edu/PUBLIC/DATA/OPERA/OPERA_RTC_CalvalDatabase.zip"
OUT = Path("v816-calval-full-archive-reference-audit.json")
TARGETS = [
    ("T037-078371-IW2", "2026-11-11", "20261111"),
    ("T037-078371-IW2", "2026-11-23", "20261123"),
    ("T037-078370-IW2", "2026-11-11", "20261111"),
    ("T037-078370-IW2", "2026-11-23", "20261123"),
]
TEXT_EXT = {".csv", ".tsv", ".txt", ".json", ".xml", ".html", ".htm", ".md", ".yaml", ".yml", ".kml"}
MAX_MEMBER = 128 * 1024 * 1024

def download(path):
    for attempt in range(3):
        digest, size = hashlib.sha256(), 0
        try:
            with requests.get(URL, stream=True, timeout=(30, 300), headers={"User-Agent":"ADI-WLF-V8.16-read-only-audit"}) as r:
                r.raise_for_status()
                with open(path, "wb") as f:
                    first = True
                    for chunk in r.iter_content(8 * 1024 * 1024):
                        if not chunk: continue
                        if first:
                            first = False
                            if not chunk.startswith(b"PK"): raise ValueError("Response is not a ZIP archive")
                        f.write(chunk); digest.update(chunk); size += len(chunk)
                return r.status_code, size, digest.hexdigest(), None
        except Exception as e:
            Path(path).unlink(missing_ok=True)
            error = f"{type(e).__name__}: {e}"
            if attempt < 2: time.sleep(5 * (attempt + 1))
    return None, 0, None, error

def main():
    report = {
        "version":"V8.16-full-archive-reference-audit-1.0",
        "generated_at_utc":datetime.now(timezone.utc).isoformat(),
        "mode":"READ_ONLY_ARCHIVE_INVENTORY_AND_TEXT_REFERENCE_DISCOVERY",
        "source":URL, "archive_retrieved":False, "http_status":None,
        "archive_size_bytes":None, "archive_sha256":None, "download_error":None,
        "archive_inventory":{}, "text_scans":[], "target_evidence":[],
        "decision":"AUDIT_NOT_COMPLETED",
        "safety_gates":{"source_rasters_modified":False,"resampling":"NONE",
            "gps_candidates_enabled":False,"leak_diagnosis_enabled":False,
            "production_deployment":False,"main_branch_modified":False,
            "adi_international_commerce_modified":False}
    }
    with tempfile.TemporaryDirectory() as td:
        zp = Path(td) / "calval.zip"
        status, size, digest, error = download(zp)
        report.update(http_status=status, archive_size_bytes=size, archive_sha256=digest,
                      archive_retrieved=error is None, download_error=error)
        if error is None:
            with zipfile.ZipFile(zp) as z:
                infos = [i for i in z.infolist() if not i.is_dir()]
                ext_counts, large_members, pdfs = {}, [], []
                for i in infos:
                    ext = Path(i.filename).suffix.lower() or "[no extension]"
                    ext_counts[ext] = ext_counts.get(ext, 0) + 1
                    if ext == ".pdf": pdfs.append({"path":i.filename,"size_bytes":i.file_size})
                    if i.file_size > MAX_MEMBER: large_members.append({"path":i.filename,"size_bytes":i.file_size})
                report["archive_inventory"] = {
                    "file_members":len(infos), "extension_counts":dict(sorted(ext_counts.items())),
                    "pdf_members":pdfs, "members_skipped_over_128MiB":large_members,
                    "all_member_names_recorded":True
                }
                for info in infos:
                    ext = Path(info.filename).suffix.lower()
                    if ext not in TEXT_EXT or info.file_size > MAX_MEMBER: continue
                    entry={"path":info.filename,"size_bytes":info.file_size,"scan_status":"scanned",
                           "target_hits":[],"url_like_references":[]}
                    try:
                        with z.open(info) as f:
                            raw=f.read(MAX_MEMBER+1)
                        if len(raw)>MAX_MEMBER:
                            entry["scan_status"]="skipped_size_limit"
                        else:
                            content=raw.decode("utf-8-sig",errors="replace")
                            for burst,date,compact in TARGETS:
                                burst_hit=burst.lower() in content.lower()
                                date_hit=date in content or compact in re.sub(r"[^0-9]","",content)
                                if burst_hit or date_hit:
                                    entry["target_hits"].append({"burst":burst,"date":date,
                                        "burst_text_found":burst_hit,"date_text_found":date_hit,
                                        "same_file_cooccurrence_only":True})
                            urls=[]
                            for m in re.finditer(r"https?://[^\s\"'<>]+",content,re.I):
                                u=m.group(0).rstrip(".,);]")
                                if re.search(r"calval|opera|asf|earthdata|sentinel|validation|report",u,re.I):
                                    if u not in urls and len(urls)<100: urls.append(u[:1500])
                            entry["url_like_references"]=urls
                    except Exception as e:
                        entry["scan_status"]="read_error"
                        entry["error"]=f"{type(e).__name__}: {e}"
                    if entry["target_hits"] or entry["url_like_references"] or entry["scan_status"]!="scanned":
                        report["text_scans"].append(entry)
                # Table row-level candidate discovery, without asserting scene validation.
                for info in infos:
                    if Path(info.filename).name.lower() not in {"opera_rtc_table.csv","opera_rtc_static_table.csv"}: continue
                    table={"path":info.filename,"rows":0,"columns":[],"burst_date_same_row_hits":[]}
                    with z.open(info) as raw:
                        reader=csv.DictReader(io.TextIOWrapper(raw,encoding="utf-8-sig",errors="replace",newline=""))
                        table["columns"]=reader.fieldnames or []
                        for n,row in enumerate(reader,start=2):
                            table["rows"]+=1
                            joined=" ".join(str(v or "") for v in row.values())
                            for burst,date,_ in TARGETS:
                                if burst.lower() in joined.lower() and date in joined:
                                    table["burst_date_same_row_hits"].append({"row":n,"burst":burst,"date":date})
                    report.setdefault("target_tables",[]).append(table)
    hits=sum(len(x["target_hits"]) for x in report["text_scans"])
    report["summary"]={
        "text_members_with_target_burst_or_date_hits":hits,
        "text_members_with_link_like_references":sum(bool(x["url_like_references"]) for x in report["text_scans"]),
        "target_table_row_matches":sum(len(x["burst_date_same_row_hits"]) for x in report.get("target_tables",[])),
        "scene_specific_calibration_or_geolocation_certified":False,
        "interpretation":"Archive filenames, same-file text co-occurrence, CSV row matches, and URL-like references are discovery leads only. None independently certifies calibration or geolocation for a specific RTC granule."
    }
    report["limitations"]=[
        "Text scanning is limited to listed text formats and members no larger than 128 MiB.",
        "PDF files are inventoried by filename and size but their contents are not parsed in this audit.",
        "No external linked URL is treated as proof unless separately retrieved and matched to an exact granule.",
        "Burst/date coincidence is not an exact product or validation-certificate match.",
        "A missing match does not prove that validation is absent elsewhere.",
        "No SLC identifiers are fabricated; no coordinates or GPS candidates are generated."
    ]
    report["decision"]="FULL_ARCHIVE_INVENTORY_AND_TEXT_REFERENCE_AUDIT_COMPLETED_REVIEW_REQUIRED" if report["archive_retrieved"] else "ARCHIVE_DOWNLOAD_FAILED"
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps(report,indent=2,ensure_ascii=False))
    return 0 if report["archive_retrieved"] else 2

if __name__ == "__main__":
    raise SystemExit(main())

# V8.16 workflow-trigger commit: retain the read-only full-archive audit implementation.
