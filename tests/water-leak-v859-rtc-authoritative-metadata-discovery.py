#!/usr/bin/env python3
"""V8.59: discover authoritative, scene-linked Sentinel-1 RTC processing evidence."""
import json,re,time,hashlib
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urljoin,urlparse,urlunparse,urlencode
from urllib.request import Request,urlopen
from urllib.error import HTTPError,URLError
from email.utils import parsedate_to_datetime

SRC=Path("v858-derived-from-lineage-audit.json")
OUT=Path("v859-rtc-authoritative-metadata-discovery.json")
MAX=12*1024*1024
META=re.compile(r"(metadata|manifest|processing|provenance|product.?info|readme|about|description|annotation|report|lineage)",re.I)
PROCESS=re.compile(r"(processor|processing.?software|software.?version|rtc.?algorithm|radiometric.?terrain|terrain.?correction|dem|digital.?elevation|calibration.?applied|thermal.?noise|border.?noise|noise.?removal|backscatter.?coefficient|gamma.?0|sigma.?0|beta.?0)",re.I)

def delay(headers,n):
    v=headers.get("Retry-After") if headers else None
    if v:
        try:return min(60,max(1,float(v)))
        except Exception:
            try:return min(60,max(1,(parsedate_to_datetime(v)-datetime.now(timezone.utc)).total_seconds()))
            except Exception:pass
    return min(30,2**n*2)

def fetch(url,accept="application/geo+json, application/json, application/xml, text/xml, text/plain, */*",label="request"):
    last=None
    for n in range(5):
        try:
            req=Request(url,headers={"User-Agent":"ADI-WLF-V8.59-RTC-evidence-audit","Accept":accept})
            with urlopen(req,timeout=60) as r:
                data=r.read(MAX+1)
                if len(data)>MAX:raise RuntimeError(label+" exceeds 12 MiB limit")
                return data,r.headers.get("Content-Type",""),r.geturl()
        except HTTPError as e:
            last=RuntimeError(label+" HTTP "+str(e.code))
            if e.code not in (429,500,502,503,504) or n==4:break
            time.sleep(delay(e.headers,n))
        except (URLError,TimeoutError) as e:
            last=RuntimeError(label+" network "+type(e).__name__)
            if n<4:time.sleep(delay({},n))
    raise last or RuntimeError(label+" failed")

def js(url,label):
    raw,ctype,final=fetch(url,label=label)
    return json.loads(raw.decode("utf-8")),ctype,final

def safe_url(u):
    if not u:return None
    p=urlparse(u)
    return urlunparse((p.scheme,p.netloc,p.path,"","",""))

def extract_text(data,ctype):
    txt=data.decode("utf-8","replace")
    facts=[]
    try:
        obj=json.loads(txt)
        def walk(x,path=""):
            if isinstance(x,dict):
                for k,v in x.items():
                    p=(path+"."+k) if path else str(k)
                    if isinstance(v,(dict,list)):walk(v,p)
                    elif v is not None and PROCESS.search(p+" "+str(v)):
                        facts.append({"field":p,"value":str(v)[:500]})
            elif isinstance(x,list):
                for i,v in enumerate(x):walk(v,f"{path}[{i}]")
        walk(obj)
        fmt="json"
    except Exception:
        try:
            import xml.etree.ElementTree as ET
            root=ET.fromstring(data)
            for el in root.iter():
                if isinstance(el.tag,str):
                    tag=el.tag.split("}")[-1]
                    val=(el.text or "").strip()
                    if val and PROCESS.search(tag+" "+val):
                        facts.append({"field":tag,"value":val[:500]})
            fmt="xml"
        except Exception:
            facts=[{"field":"text_preview","value":txt[:1200]}] if PROCESS.search(txt) else []
            fmt="text_or_unparsed"
    return fmt,facts[:200],txt[:300] if not facts else None

def main():
    if not SRC.exists():raise RuntimeError("V8.58 lineage report missing")
    prior=json.loads(SRC.read_text())
    scenes=[]
    for old in prior.get("scenes",[]):
        rid=old.get("rtc_scene_id"); collection=old.get("rtc_collection") or "sentinel-1-rtc"
        base="https://planetarycomputer.microsoft.com/api/stac/v1"
        item_url=f"{base}/collections/{collection}/items/{rid}"
        item,_,item_final=js(item_url,"RTC STAC item")
        coll,_,coll_final=js(f"{base}/collections/{collection}","RTC STAC collection")
        links=[]
        for scope,obj,obj_url in (("item",item,item_final),("collection",coll,coll_final)):
            for link in obj.get("links",[]):
                rel=link.get("rel",""); href=urljoin(obj_url,link.get("href",""))
                typ=str(link.get("type","")); title=str(link.get("title",""))
                interesting=bool(META.search(rel+" "+title+" "+typ+" "+href))
                rec={"scope":scope,"rel":rel,"title":title,"type":typ,
                     "href_redacted":safe_url(href),"metadata_discovery_candidate":interesting,
                     "followed":False}
                if interesting and href.startswith("https://"):
                    try:
                        data,ctype,final=fetch(href,label="metadata link "+(title or rel))
                        fmt,facts,preview=extract_text(data,ctype)
                        rec.update({"followed":True,"resolved_url_redacted":safe_url(final),
                          "content_type":ctype,"bytes":len(data),"sha256":hashlib.sha256(data).hexdigest(),
                          "format":fmt,"processing_related_facts":facts,"preview":preview})
                    except Exception as e:rec["error"]=type(e).__name__+": "+str(e)[:200]
                links.append(rec)
        assets=[]
        for key,a in item.get("assets",{}).items():
            href=a.get("href",""); title=str(a.get("title","")); typ=str(a.get("type",""))
            roles=a.get("roles",[]) or []
            candidate=bool(META.search(key+" "+title+" "+typ+" "+" ".join(map(str,roles))))
            rec={"key":key,"title":a.get("title"),"type":a.get("type"),"roles":roles,
                 "metadata_discovery_candidate":candidate,"downloaded":False}
            if candidate and href and (re.search(r"json|xml|text",typ,re.I) or re.search(r"\.(json|xml|txt|md)(\?|$)",href,re.I)):
                try:
                    sign_url="https://planetarycomputer.microsoft.com/api/sas/v1/sign?"+urlencode({"href":href})
                    sign,_,_=js(sign_url,"SAS signing")
                    data,ctype,final=fetch(sign["href"],label="RTC metadata asset")
                    fmt,facts,preview=extract_text(data,ctype)
                    rec.update({"downloaded":True,"content_type":ctype,"bytes":len(data),
                      "sha256":hashlib.sha256(data).hexdigest(),"format":fmt,
                      "processing_related_facts":facts,"preview":preview})
                except Exception as e:rec["error"]=type(e).__name__+": "+str(e)[:200]
            assets.append(rec)
        allfacts=[f for x in links+assets for f in x.get("processing_related_facts",[])]
        # Discovery is not proof: only an explicit scene-linked authoritative manifest can qualify.
        manifest_hits=[x for x in links+assets if x.get("followed") or x.get("downloaded")]
        scene_manifest=any(x.get("processing_related_facts") for x in manifest_hits)
        scenes.append({"rtc_scene_id":rid,"rtc_item_id":item.get("id"),
          "rtc_item_matches_expected":item.get("id")==rid,"rtc_collection_title":coll.get("title"),
          "rtc_collection_description":str(coll.get("description",""))[:1800],
          "rtc_item_asset_keys":list(item.get("assets",{}).keys()),
          "item_and_collection_links":links,"rtc_metadata_asset_inventory":assets,
          "processing_related_fact_count":len(allfacts),
          "scene_linked_manifest_with_processing_facts_discovered":scene_manifest,
          "processing_proof":{"software_or_processor_version":False,
            "rtc_algorithm_or_generation":False,"dem_source_or_version":False,
            "rtc_radiometric_calibration_applied":False,"rtc_thermal_or_border_noise_handling":False,
            "radiometric_quantity_and_reference":False},
          "interpretation":"This audit discovers linked documents and metadata. It does not certify a processing step unless an authoritative, scene-specific RTC manifest explicitly ties the value to this RTC output."})
    totalfacts=sum(x["processing_related_fact_count"] for x in scenes)
    report={"version":"V8.59","generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "status":"V859_RTC_AUTHORITATIVE_METADATA_DISCOVERY_COMPLETE","scenes":scenes,
      "summary":{"rtc_scenes_examined":len(scenes),
        "scenes_with_scene_linked_processing_facts":sum(x["scene_linked_manifest_with_processing_facts_discovered"] for x in scenes),
        "processing_related_facts_discovered":totalfacts,
        "rtc_processing_provenance_certified":False,
        "exact_rtc_to_grd_lineage_matches_in_v858":prior.get("summary",{}).get("exact_v852_grd_item_id_matches",0)},
      "decision":{"rtc_provenance_promoted":False,"candidate_re_ranking_performed":False,
        "candidate_coordinates_modified":False,"exploratory_candidates_preserved":True,
        "leaks_confirmed":0,"next_gate":"If no authoritative scene-specific RTC manifest is exposed by STAC, consult the product provider's technical documentation or obtain the processor-generated metadata for these exact RTC scene IDs. Keep the exploratory screening pipeline running separately."},
      "integrity":{"synthetic_data_used":False,"coordinates_fabricated":False,
        "main_modified":False,"commerce_modified":False,"production_deployed":False}}
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps({"status":report["status"],**report["summary"],
      "candidate_re_ranking_performed":False,"candidate_coordinates_modified":False,"leaks_confirmed":0},indent=2))
if __name__=="__main__":main()
