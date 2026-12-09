#!/usr/bin/env python3
"""V8.58 exact RTC -> GRD derived_from lineage audit; no processing claims inferred."""
import json, re, time, hashlib
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse, urlunparse
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from email.utils import parsedate_to_datetime

SRC=Path("v852-grd-source-provenance-audit.json")
GRD=Path("v856-grd-metadata-retry-audit.json")
CAND=Path("v845-abobo-exploratory-change-report.json")
OUT=Path("v858-derived-from-lineage-audit.json")
MAX=15*1024*1024

def retry_after(headers,n):
    v=headers.get("Retry-After") if headers else None
    if v:
        try: return min(90,max(1,float(v)))
        except Exception:
            try: return min(90,max(1,(parsedate_to_datetime(v)-datetime.now(timezone.utc)).total_seconds()))
            except Exception: pass
    return min(45,2**n*3)

def get_json(url,label):
    last=None
    for n in range(5):
        try:
            req=Request(url,headers={"Accept":"application/geo+json, application/json","User-Agent":"ADI-WLF-V8.58-lineage-audit"})
            with urlopen(req,timeout=75) as r:
                raw=r.read(MAX+1)
                if len(raw)>MAX: raise RuntimeError(label+" exceeds size limit")
                return json.loads(raw.decode("utf-8")),r.geturl()
        except HTTPError as e:
            last=RuntimeError(label+" HTTP "+str(e.code))
            if e.code not in (429,500,502,503,504) or n==4: break
            time.sleep(retry_after(e.headers,n))
        except (URLError,TimeoutError,ValueError) as e:
            last=RuntimeError(label+" "+type(e).__name__+": "+str(e)[:160])
            if n<4: time.sleep(retry_after({},n))
    raise last or RuntimeError(label+" failed")

def safe_url(u):
    if not u: return None
    p=urlparse(u)
    return urlunparse((p.scheme,p.netloc,p.path,"","",""))

def main():
    for p in (SRC,GRD,CAND):
        if not p.exists(): raise RuntimeError("Required prior evidence missing: "+str(p))
    source=json.loads(SRC.read_text())
    grd=json.loads(GRD.read_text())
    cand=json.loads(CAND.read_text())
    grd_by_rtc={}
    for row in grd.get("scene_metadata_results",[]):
        rid=row.get("rtc_scene_id")
        if rid: grd_by_rtc.setdefault(rid,[]).append(row)
    rows=[]
    for old in source.get("source_rtc_scenes",[]):
        rid=old.get("rtc_scene_id")
        collection=old.get("rtc_collection") or "sentinel-1-rtc"
        item_url=f"https://planetarycomputer.microsoft.com/api/stac/v1/collections/{collection}/items/{rid}"
        rtc,rtc_final=get_json(item_url,"RTC item "+str(rid))
        links=[x for x in rtc.get("links",[]) if x.get("rel")=="derived_from"]
        lineage=[]
        for link in links:
            href=urljoin(rtc_final,link.get("href",""))
            record={"rel":"derived_from","title":link.get("title"),"type":link.get("type"),
                    "href_redacted":safe_url(href),"resolved":False}
            if not link.get("href"):
                record["error"]="derived_from link has no href"
            else:
                try:
                    upstream,final_url=get_json(href,"derived_from GRD item")
                    if upstream.get("type")!="Feature" or not upstream.get("id"):
                        raise RuntimeError("Target is not a STAC Feature with an exact item id")
                    record.update({"resolved":True,"resolved_url_redacted":safe_url(final_url),
                      "target_item_id":upstream.get("id"),"target_collection":upstream.get("collection"),
                      "target_datetime":upstream.get("properties",{}).get("datetime"),
                      "target_product_identifier":upstream.get("properties",{}).get("s1:product_identifier"),
                      "target_platform":upstream.get("properties",{}).get("platform"),
                      "target_relative_orbit":upstream.get("properties",{}).get("sat:relative_orbit"),
                      "target_absolute_orbit":upstream.get("properties",{}).get("sat:absolute_orbit"),
                      "target_product_type":upstream.get("properties",{}).get("sar:product_type"),
                      "target_assets":[{"key":k,"type":a.get("type"),"roles":a.get("roles"),
                        "title":a.get("title")} for k,a in upstream.get("assets",{}).items()]})
                except Exception as e:
                    record["error"]=type(e).__name__+": "+str(e)[:220]
            lineage.append(record)
        expected=[]
        for row in grd_by_rtc.get(rid,[]):
            if row.get("grd_item_id"):
                expected.append(str(row["grd_item_id"]))
        expected=list(dict.fromkeys(expected))
        resolved_ids=[x.get("target_item_id") for x in lineage if x.get("resolved")]
        exact=[x for x in lineage if x.get("resolved") and x.get("target_item_id") in expected]
        # Exact lineage is proven only by equality of the STAC target item id, not shared properties.
        rows.append({"rtc_scene_id":rid,"rtc_collection":collection,
          "rtc_item_id":rtc.get("id"),"rtc_datetime":rtc.get("properties",{}).get("datetime"),
          "rtc_item_id_matches_requested":rtc.get("id")==rid,
          "derived_from_link_count":len(links),"derived_from_targets":lineage,
          "v852_expected_grd_item_ids":expected,"resolved_grd_item_ids":resolved_ids,
          "exact_v852_grd_item_id_match":bool(exact),
          "exact_matching_grd_item_ids":list(dict.fromkeys(x["target_item_id"] for x in exact)),
          "lineage_status":"EXACT_MATCH" if exact else ("RESOLVED_BUT_NOT_MATCHED" if resolved_ids else "UNRESOLVED"),
          "rtc_processing_proof":{"software_or_processor_version":False,
            "rtc_algorithm_or_generation":False,"dem_source_or_version":False,
            "rtc_radiometric_calibration_applied":False,"rtc_thermal_or_border_noise_handling":False,
            "radiometric_quantity_and_reference":False},
          "interpretation":"A resolved derived_from target establishes input lineage only. It does not prove RTC processor, DEM, calibration, noise handling, or radiometric reference."})
    exact_count=sum(x["exact_v852_grd_item_id_match"] for x in rows)
    cand_count=cand.get("candidate_count",len(cand.get("candidates",[])))
    report={"version":"V8.58","generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "status":"V858_DERIVED_FROM_LINEAGE_AUDIT_COMPLETE","scenes":rows,
      "summary":{"rtc_scenes_examined":len(rows),"scenes_with_derived_from_link":sum(x["derived_from_link_count"]>0 for x in rows),
        "derived_from_targets_resolved":sum(bool(x["resolved_grd_item_ids"]) for x in rows),
        "exact_v852_grd_item_id_matches":exact_count,"exploratory_candidates_preserved":cand_count,
        "rtc_processing_provenance_certified":False},
      "decision":{"lineage_promoted_only_on_exact_item_id_equality":True,
        "rtc_processing_provenance_promoted":False,"candidate_re_ranking_performed":False,
        "candidate_coordinates_modified":False,"exploratory_candidates_preserved":True,
        "leaks_confirmed":0,"next_gate":"If lineage matches, obtain authoritative RTC processing manifest or product documentation tied to the exact RTC outputs before claiming processor, DEM, calibration, or noise-treatment provenance."},
      "integrity":{"synthetic_data_used":False,"coordinates_fabricated":False,
        "main_modified":False,"commerce_modified":False,"production_deployed":False}}
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps({"status":report["status"],**report["summary"],
      "candidate_re_ranking_performed":False,"candidate_coordinates_modified":False,"leaks_confirmed":0},indent=2))
if __name__=="__main__": main()
