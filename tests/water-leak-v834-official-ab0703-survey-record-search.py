#!/usr/bin/env python3
"""V8.34 read-only search for official Ivorian survey records for exact RGCI point IDs."""
import json, re, xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

UA = "Mozilla/5.0 (compatible; ADI-Water-Leak-Finder-V8.34/1.0)"
OUT = Path("v834-official-ab0703-survey-record-search.json")
QUERIES = [
    'site:bnetd.ci "AB-0703"',
    'site:bnetd.ci "AB 0703" géodésique',
    'site:bnetd.ci "NRGAE" fiche signalétique',
    'site:bnetd.ci "Réseau Géodésique" Abobo repère',
    'site:agriculture.gouv.ci "AB-0703"',
    'site:gouv.ci "AB-0703" géodésique',
    '"AB-0703" "CIGN"',
    '"AB-0703" "NRGAE"',
    '"RGIO19" fiche géodésique',
    '"RGIR1" fiche signalétique géodésique',
]
OFFICIAL_HOSTS = ("bnetd.ci", "agriculture.gouv.ci", "gouv.ci", "arcgis.com", "un.org")
PNSFR_URL = "https://web.agriculture.gouv.ci/uploads/publications/176060239290.pdf"
ARCGIS_SEARCH = "https://www.arcgis.com/sharing/rest/search"

def fetch(url, timeout=35, limit=5_000_000):
    req = Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/xml,application/json,*/*"})
    with urlopen(req, timeout=timeout) as r:
        return r.status, r.geturl(), r.headers.get("Content-Type", ""), r.read(limit)

def bing_search(q):
    url = "https://www.bing.com/search?" + urlencode({"format":"rss","q":q})
    try:
        status, final, ctype, raw = fetch(url, limit=2_000_000)
        root = ET.fromstring(raw)
        items = []
        for item in root.findall(".//item")[:10]:
            title = item.findtext("title") or ""
            link = item.findtext("link") or ""
            desc = re.sub(r"<[^>]+>", " ", item.findtext("description") or "")
            desc = re.sub(r"\\s+", " ", desc).strip()
            host = urlparse(link).netloc.lower()
            items.append({"title":title[:350], "url":link, "domain":host, "snippet":desc[:900],
                          "official_domain_match": any(host == d or host.endswith("." + d) for d in OFFICIAL_HOSTS)})
        return {"query":q, "http_status":status, "search_url":final, "items":items}
    except Exception as e:
        return {"query":q, "error":f"{type(e).__name__}: {str(e)[:260]}", "items":[]}

def main():
    report = {
        "version":"V8.34", "generated_at_utc":datetime.now(timezone.utc).isoformat(),
        "scope":"Read-only discovery of exact point fiches, survey reports, coordinate reference frame/epoch and stated accuracy for AB-0703, RGIO19 and RGIR1.",
        "queries":[], "official_portal_search":[], "known_official_document":{},
        "evidence_rules":[
            "Only an official document explicitly naming the exact target matricule can count as point-specific evidence.",
            "A generic example fiche or a fiche for another station is not evidence for AB-0703.",
            "Search-engine snippets are leads only; the original official document must be opened and inspected.",
            "No contact request is sent and no user data is transmitted.",
            "No GPS leak candidates or independent ground controls are created."
        ]
    }
    for q in QUERIES:
        report["queries"].append(bing_search(q))
    try:
        params = {"f":"json","q":'owner:bnetdcignCI AND (title:"géodésique" OR title:"geodesique" OR title:"RGCI" OR title:"NRGAE")',
                  "num":100,"sortField":"modified","sortOrder":"desc"}
        status, final, ctype, raw = fetch(ARCGIS_SEARCH+"?"+urlencode(params), limit=4_000_000)
        data = json.loads(raw.decode("utf-8"))
        report["official_portal_search"] = {
            "http_status":status, "url":final, "total":data.get("total"),
            "items":[{"id":x.get("id"),"title":x.get("title"),"type":x.get("type"),
                      "owner":x.get("owner"),"modified":x.get("modified"),
                      "url":x.get("url"),"access":x.get("access")}
                     for x in data.get("results",[])[:100]]
        }
    except Exception as e:
        report["official_portal_search"] = {"error":f"{type(e).__name__}: {str(e)[:300]}"}
    try:
        status, final, ctype, raw = fetch(PNSFR_URL, limit=12_000_000)
        report["known_official_document"] = {
            "url":final,"http_status":status,"content_type":ctype,
            "pdf_signature_valid":raw[:5] == b"%PDF-","bytes_read":len(raw),
            "point_specific_AB_0703_match_in_raw_pdf_bytes":b"AB-0703" in raw,
            "note":"Binary byte search is not full PDF text extraction; absence is not proof that the PDF lacks the point ID."
        }
    except Exception as e:
        report["known_official_document"] = {"url":PNSFR_URL,"error":f"{type(e).__name__}: {str(e)[:300]}"}
    seen = {}
    for group in report["queries"]:
        for item in group.get("items",[]):
            u=item.get("url")
            if u: seen[u]=item
    report["summary"] = {
        "search_queries_attempted":len(QUERIES),
        "search_queries_with_results":sum(bool(x.get("items")) for x in report["queries"]),
        "unique_search_result_urls":len(seen),
        "unique_official_domain_leads":sum(x.get("official_domain_match",False) for x in seen.values()),
        "arcgis_owner_search_results":report.get("official_portal_search",{}).get("total",0),
        "exact_point_fiche_verified":False,
        "survey_date_datum_epoch_and_accuracy_verified_for_AB_0703":False,
        "independently_validated_ground_controls":0,
        "gps_leak_candidates_created":False,
        "decision":"OFFICIAL_RECORD_DISCOVERY_COMPLETED_POINT_SPECIFIC_FICHE_REQUIRES_DIRECT_OFFICIAL_CONFIRMATION"
    }
    report["safety_invariants"] = {
        "read_only":True,"contact_request_sent":False,"gps_leak_candidates_created":False,
        "leak_diagnosis":False,"source_rasters_modified":False,"main_branch_modified":False,
        "adi_commerce_modified":False,"production_deployment":False
    }
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps({"summary":report["summary"],"official_portal_search":report["official_portal_search"],
                      "known_official_document":report["known_official_document"],
                      "queries":report["queries"],"safety_invariants":report["safety_invariants"]},
                     indent=2,ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())

# Trigger V8.34 after workflow registration; audit logic unchanged.
