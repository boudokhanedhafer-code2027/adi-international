#!/usr/bin/env python3
"""V8.35 read-only full-text extraction audit of the official PNSFR PDF."""
import hashlib, json, re, sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

URL = "https://web.agriculture.gouv.ci/uploads/publications/176060239290.pdf"
PDF = Path("v835-pnsfr-source.pdf")
OUT = Path("v835-pnsfr-full-pdf-text-audit.json")
UA = "Mozilla/5.0 (compatible; ADI-Water-Leak-Finder-V8.35/1.0)"
TARGETS = {
    "AB-0703": [r"AB\s*[-–—]?\s*0703", r"AB0703"],
    "RGIO19": [r"RGIO\s*[-–—]?\s*19"],
    "RGIR1": [r"RGIR\s*[-–—]?\s*1"],
}
def fetch_pdf():
    req=Request(URL,headers={"User-Agent":UA,"Accept":"application/pdf"})
    with urlopen(req,timeout=60) as r:
        status=r.status; final=r.geturl(); ctype=r.headers.get("Content-Type","")
        data=r.read(30_000_000)
    if not data.startswith(b"%PDF-"):
        raise RuntimeError(f"Response is not a PDF (HTTP {status}, {ctype})")
    PDF.write_bytes(data)
    return status,final,ctype,data
def main():
    try:
        from pypdf import PdfReader
    except Exception as e:
        raise RuntimeError(f"pypdf unavailable: {e}")
    status,final,ctype,data=fetch_pdf()
    reader=PdfReader(str(PDF),strict=False)
    page_text=[]
    for i,page in enumerate(reader.pages,1):
        try: txt=page.extract_text(extraction_mode="layout") or ""
        except Exception as e: txt=f"[PAGE_EXTRACTION_ERROR: {type(e).__name__}: {e}]"
        page_text.append({"page":i,"text":txt})
    combined="\n".join(x["text"] for x in page_text)
    normalized=re.sub(r"\s+"," ",combined).upper()
    matches={}
    for target,patterns in TARGETS.items():
        hits=[]
        for i,item in enumerate(page_text,1):
            t=item["text"]
            for pat in patterns:
                for m in re.finditer(pat,t,re.I):
                    start=max(0,m.start()-500); end=min(len(t),m.end()+700)
                    hits.append({"page":i,"matched_text":m.group(0),"context":t[start:end]})
        matches[target]=hits[:30]
    empty_pages=[x["page"] for x in page_text if not x["text"].strip()]
    report={
      "version":"V8.35",
      "generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "source":{"url":final,"http_status":status,"content_type":ctype,"bytes":len(data),
                "sha256":hashlib.sha256(data).hexdigest(),"pdf_signature_valid":True,
                "page_count":len(reader.pages),"metadata":{str(k):str(v) for k,v in (reader.metadata or {}).items()}},
      "extraction":{"library":"pypdf","pages_with_text":len(page_text)-len(empty_pages),
                    "pages_without_extractable_text":empty_pages,"characters_extracted":len(combined),
                    "encrypted":reader.is_encrypted},
      "target_matches":matches,
      "limitations":["Text extraction cannot reliably read scanned/image-only text without OCR.",
                     "No official point fiche is accepted unless the exact point identifier is present in an official source and its survey/datum/epoch/accuracy details are documented.",
                     "A text match alone does not establish geodetic accuracy or validate a GPS control point."],
      "summary":{"exact_target_identifiers_found":{k:bool(v) for k,v in matches.items()},
                 "AB_0703_point_fiche_verified":False,
                 "survey_date_datum_epoch_accuracy_verified":False,
                 "independently_validated_ground_controls":0,
                 "gps_leak_candidates_created":False,
                 "decision":"FULL_PDF_TEXT_EXTRACTION_COMPLETED_POINT_SPECIFIC_GEODETIC_CERTIFICATE_NOT_ESTABLISHED"},
      "safety_invariants":{"read_only":True,"contact_request_sent":False,"gps_leak_candidates_created":False,
                           "leak_diagnosis":False,"source_rasters_modified":False,"main_branch_modified":False,
                           "adi_commerce_modified":False,"production_deployment":False}
    }
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps(report,indent=2,ensure_ascii=False))
if __name__=="__main__":
    try: main()
    except Exception as e:
        print(f"V8.35 AUDIT ERROR: {type(e).__name__}: {e}",file=sys.stderr)
        raise

# Trigger V8.35 after workflow registration; audit logic unchanged.
