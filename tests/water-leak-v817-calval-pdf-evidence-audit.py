# V8.17 trigger commit; audit logic unchanged.
#!/usr/bin/env python3
"""V8.17 read-only extraction and evidence audit of official OPERA CalVal PDFs."""
import hashlib, json, re, tempfile, time, zipfile
from datetime import datetime, timezone
from pathlib import Path
import requests
from pypdf import PdfReader

URL="https://cumulus.asf.alaska.edu/PUBLIC/DATA/OPERA/OPERA_RTC_CalvalDatabase.zip"
OUT=Path("v817-calval-pdf-evidence-audit.json")
PDF_NAMES={"OPERA Calval Reference Document RTC.pdf","OPERARTC-S1-ProductionReleaseValidationReport.pdf"}
TARGETS=[
 {"burst":"T037-078371-IW2","date":"2026-11-11","compact":"20261111"},
 {"burst":"T037-078371-IW2","date":"2026-11-23","compact":"20261123"},
 {"burst":"T037-078370-IW2","date":"2026-11-11","compact":"20261111"},
 {"burst":"T037-078370-IW2","date":"2026-11-23","compact":"20261123"},
]
TERMS=["calibration","radiometric","geolocation","geometric","accuracy","validation",
       "bias","standard deviation","uncertainty","gamma0","beta0","sigma0",
       "corner reflector","absolute","relative","validation site","ground control"]

def download(path):
 for attempt in range(3):
  h=hashlib.sha256(); size=0
  try:
   with requests.get(URL,stream=True,timeout=(30,300),headers={"User-Agent":"ADI-WLF-V8.17-read-only-PDF-audit"}) as r:
    r.raise_for_status()
    with open(path,"wb") as f:
     first=True
     for chunk in r.iter_content(8*1024*1024):
      if not chunk: continue
      if first:
       first=False
       if not chunk.startswith(b"PK"): raise ValueError("Not a ZIP archive")
      f.write(chunk); h.update(chunk); size+=len(chunk)
    return r.status_code,size,h.hexdigest(),None
  except Exception as e:
   Path(path).unlink(missing_ok=True); err=f"{type(e).__name__}: {e}"
   if attempt<2: time.sleep(5*(attempt+1))
 return None,0,None,err

def contexts(text,term,window=450,limit=8):
 out=[]; low=text.lower(); start=0
 while len(out)<limit:
  i=low.find(term.lower(),start)
  if i<0: break
  out.append(text[max(0,i-window):min(len(text),i+window)].replace("\x00"," "))
  start=i+len(term)
 return out

def main():
 report={"version":"V8.17-calval-pdf-evidence-audit-1.0",
  "generated_at_utc":datetime.now(timezone.utc).isoformat(),
  "mode":"READ_ONLY_OFFICIAL_PDF_TEXT_EXTRACTION_AND_EVIDENCE_REVIEW",
  "source":URL,"archive_retrieved":False,"http_status":None,"archive_size_bytes":None,
  "archive_sha256":None,"download_error":None,"documents":[],"decision":"AUDIT_NOT_COMPLETED",
  "safety_gates":{"source_rasters_modified":False,"resampling":"NONE","gps_candidates_enabled":False,
   "leak_diagnosis_enabled":False,"production_deployment":False,"main_branch_modified":False,
   "adi_international_commerce_modified":False}}
 with tempfile.TemporaryDirectory() as td:
  zpath=Path(td)/"calval.zip"
  status,size,digest,error=download(zpath)
  report.update(http_status=status,archive_size_bytes=size,archive_sha256=digest,
                archive_retrieved=error is None,download_error=error)
  if error is None:
   with zipfile.ZipFile(zpath) as z:
    pdfs=[i for i in z.infolist() if not i.is_dir() and Path(i.filename).name in PDF_NAMES]
    for info in pdfs:
     item={"archive_path":info.filename,"size_bytes":info.file_size,"pages":None,
           "metadata":{},"page_evidence":[],"target_mentions":[],"extraction_error":None}
     try:
      pdfpath=Path(td)/(str(len(report["documents"]))+".pdf")
      with z.open(info) as src, open(pdfpath,"wb") as dst:
       while True:
        chunk=src.read(4*1024*1024)
        if not chunk: break
        dst.write(chunk)
      reader=PdfReader(str(pdfpath),strict=False)
      item["pages"]=len(reader.pages)
      md=reader.metadata
      if md:
       item["metadata"]={str(k):str(v)[:1000] for k,v in md.items() if v is not None}
      full=[]
      for page_no,page in enumerate(reader.pages,start=1):
       txt=page.extract_text() or ""
       full.append(txt)
       low=txt.lower()
       found=[t for t in TERMS if t in low]
       if found:
        snippets=[]
        for term in found:
         snippets.extend([{"term":term,"context":c} for c in contexts(txt,term,limit=2)])
        item["page_evidence"].append({"page":page_no,"terms":found,"snippets":snippets[:16]})
      alltext="\n".join(full)
      for t in TARGETS:
       burst=t["burst"].lower() in alltext.lower()
       date=t["date"] in alltext or t["compact"] in re.sub(r"[^0-9]","",alltext)
       if burst or date:
        item["target_mentions"].append({"burst":t["burst"],"date":t["date"],
          "burst_text_found":burst,"date_text_found":date,
          "same_document_cooccurrence_only":True})
      item["extracted_characters"]=len(alltext)
      item["text_extraction_note"]="Text extraction only; scanned image-only pages may yield no searchable text."
     except Exception as e:
      item["extraction_error"]=f"{type(e).__name__}: {e}"
     report["documents"].append(item)
 report["summary"]={"pdfs_found":len(report["documents"]),
  "pdfs_extracted":sum(x["pages"] is not None for x in report["documents"]),
  "pages_total":sum(x["pages"] or 0 for x in report["documents"]),
  "target_mentions_total":sum(len(x["target_mentions"]) for x in report["documents"]),
  "scene_specific_validation_certified":False,
  "interpretation":"PDF criteria and aggregate validation statements are documented as reference evidence only. They do not certify the specific eight RTC products or their target acquisitions."}
 report["limitations"]=[
  "PDF text extraction may omit content embedded only as scanned images or figures.",
  "A general production validation report is not a scene-specific certificate.",
  "A burst/date mention in a document is not proof of exact product validation.",
  "No independent radiometric calibration or AOI absolute geolocation certification is inferred.",
  "No coordinates, leak findings, or GPS candidates are generated."
 ]
 report["decision"]="OFFICIAL_PDF_EVIDENCE_EXTRACTION_COMPLETED_REVIEW_REQUIRED" if report["archive_retrieved"] and report["documents"] else "PDF_AUDIT_INCOMPLETE_OR_DOWNLOAD_FAILED"
 OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
 print(json.dumps(report,indent=2,ensure_ascii=False))
 return 0 if report["archive_retrieved"] and report["documents"] else 2

if __name__=="__main__": raise SystemExit(main())
