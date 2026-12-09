#!/usr/bin/env python3
"""V8.36 OCR audit of the three PNSFR pages without extractable PDF text."""
import hashlib, io, json, os, re, subprocess, sys, tempfile, zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from pypdf import PdfReader

URL="https://web.agriculture.gouv.ci/uploads/publications/176060239290.pdf"
V835_ARTIFACT_API="https://api.github.com/repos/boudokhanedhafer-code2027/adi-international/actions/artifacts/16239646041/zip"
EXPECTED_PDF_SHA256="c5411415c88190339e6209bb862f5f34a76e6a6c157dc193d6cef2d513e00b5d"
PDF=Path("v836-pnsfr-source.pdf")
OUT=Path("v836-pnsfr-target-pages-ocr-audit.json")
OCR_OUT=Path("v836-pnsfr-target-pages-ocr.txt")
PAGES=[10,12,54]
PATTERNS={
 "AB-0703":[r"AB\s*[-–—]?\s*0703",r"AB\s*O?7O3",r"AB0703"],
 "RGIO19":[r"RGIO\s*[-–—]?\s*19",r"RGI0\s*[-–—]?\s*19"],
 "RGIR1":[r"RGIR\s*[-–—]?\s*1",r"RGIR[I|l]\b"],
}
def run(cmd):
    return subprocess.run(cmd,check=True,text=True,capture_output=True).stdout
def main():
    # Prefer the official endpoint; fall back to the immutable V8.35 evidence artifact.
    source_method="official_url"
    status,final,ctype=200,URL,"application/pdf"
    try:
        req=Request(URL,headers={"User-Agent":"Mozilla/5.0 (compatible; ADI-Water-Leak-Finder-V8.36/1.0)","Accept":"application/pdf"})
        with urlopen(req,timeout=60) as r:
            status,final,ctype=r.status,r.geturl(),r.headers.get("Content-Type","")
            data=r.read(30_000_000)
    except Exception as download_error:
        token=os.environ.get("GITHUB_TOKEN","")
        if not token:
            raise RuntimeError(f"Official PDF download failed and GITHUB_TOKEN is unavailable: {download_error}")
        api_req=Request(V835_ARTIFACT_API,headers={
            "Authorization":f"Bearer {token}",
            "Accept":"application/vnd.github+json",
            "X-GitHub-Api-Version":"2022-11-28",
            "User-Agent":"ADI-Water-Leak-Finder-V8.36"
        })
        with urlopen(api_req,timeout=90) as r:
            archive=r.read(30_000_000)
        with zipfile.ZipFile(io.BytesIO(archive)) as zf:
            matches=[n for n in zf.namelist() if Path(n).name=="v835-pnsfr-source.pdf"]
            if len(matches)!=1:
                raise RuntimeError(f"Expected exactly one V8.35 source PDF in archived evidence; found {len(matches)}")
            data=zf.read(matches[0])
        source_method="verified_v835_artifact_fallback"
        final="V8.35 artifact 16239646041 / v835-pnsfr-source.pdf"
        ctype="application/pdf (archived artifact)"
    if not data.startswith(b"%PDF-"): raise RuntimeError("Source response is not a PDF")
    actual_sha=hashlib.sha256(data).hexdigest()
    if actual_sha!=EXPECTED_PDF_SHA256:
        raise RuntimeError(f"Source PDF SHA-256 mismatch: {actual_sha}")
    PDF.write_bytes(data)
    reader=PdfReader(str(PDF),strict=False)
    if len(reader.pages)<max(PAGES): raise RuntimeError("Source PDF has fewer pages than expected")
    pages=[]
    with tempfile.TemporaryDirectory() as td:
        for page in PAGES:
            prefix=str(Path(td)/f"page-{page}")
            run(["pdftoppm","-f",str(page),"-l",str(page),"-r","250","-png","-singlefile",str(PDF),prefix])
            img=prefix+".png"
            txt=run(["tesseract",img,"stdout","-l","fra+eng","--psm","6"])
            pages.append({"page":page,"ocr_text":txt})
    combined="\n".join(x["ocr_text"] for x in pages)
    matches={}
    for target,patterns in PATTERNS.items():
        hits=[]
        for p in pages:
            for pat in patterns:
                for m in re.finditer(pat,p["ocr_text"],re.I):
                    hits.append({"page":p["page"],"matched_text":m.group(0),
                                 "context":p["ocr_text"][max(0,m.start()-350):m.end()+500]})
        matches[target]=hits[:20]
    OCR_OUT.write_text("\n\n".join(f"===== PDF PAGE {p['page']} =====\n{p['ocr_text']}" for p in pages),encoding="utf-8")
    report={
      "version":"V8.36","generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "source":{"url":final,"download_method":source_method,"http_status":status,"content_type":ctype,"bytes":len(data),
                "sha256":actual_sha,"expected_sha256_verified":True,"pdf_signature_valid":True,"page_count":len(reader.pages)},
      "ocr":{"engine":"Tesseract","languages":"fra+eng","render_dpi":250,"pages_examined":PAGES,
             "characters_extracted":len(combined),"pages_with_ocr_text":[p["page"] for p in pages if p["ocr_text"].strip()]},
      "target_matches":matches,
      "summary":{"ocr_target_identifier_hits":{k:bool(v) for k,v in matches.items()},
                 "official_point_fiche_verified":False,
                 "survey_date_datum_epoch_horizontal_accuracy_verified":False,
                 "independently_validated_ground_controls":0,
                 "gps_leak_candidates_created":False,
                 "decision":"TARGET_PAGE_OCR_COMPLETED_ANY_OCR_MATCH_REQUIRES_MANUAL_SOURCE_PAGE_AND_SURVEY_METADATA_VERIFICATION"},
      "limitations":["OCR matches are leads only and may contain character-recognition errors.",
                     "Only pages 10, 12 and 54 were OCR-processed; remaining pages were text-extracted in V8.35.",
                     "No point is accepted without a point-specific official survey record and datum/epoch/accuracy evidence."],
      "safety_invariants":{"read_only":True,"contact_request_sent":False,"gps_leak_candidates_created":False,
                           "leak_diagnosis":False,"source_rasters_modified":False,"main_branch_modified":False,
                           "adi_commerce_modified":False,"production_deployment":False}
    }
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps(report,indent=2,ensure_ascii=False))
if __name__=="__main__":
    try: main()
    except Exception as e:
        print(f"V8.36 OCR AUDIT ERROR: {type(e).__name__}: {e}",file=sys.stderr); raise
\n# Trigger V8.36 after workflow registration; OCR logic unchanged.\n
# V8.36 retry: use checksum-verified V8.35 artifact if external DNS is unavailable.
