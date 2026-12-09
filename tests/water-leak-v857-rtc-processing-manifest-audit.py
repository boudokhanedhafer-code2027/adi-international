#!/usr/bin/env python3
"""V8.57 exact RTC metadata and processing-manifest discovery audit."""
import json,re,hashlib,time
from datetime import datetime,timezone
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError,URLError
from urllib.parse import urlencode
from email.utils import parsedate_to_datetime

SRC=Path("v852-grd-source-provenance-audit.json")
GRD=Path("v856-grd-metadata-retry-audit.json")
OUT=Path("v857-rtc-processing-manifest-audit.json")
LIMIT=15*1024*1024
PAT=re.compile(r"(manifest|metadata|processing|provenance|product|annotation|report|json|xml|readme)",re.I)
FACT=re.compile(r"(software|processor|processing|facility|calibration|noise|orbit|dem|terrain|thermal|border|version|radiometric|gamma|sigma|beta|geocod|projection|ellipsoid|datum)",re.I)

def wait(headers,n):
    v=headers.get("Retry-After") if headers else None
    if v:
        try:return min(90,max(1,float(v)))
        except Exception:
            try:return min(90,max(1,(parsedate_to_datetime(v)-datetime.now(timezone.utc)).total_seconds()))
            except Exception:pass
    return min(45,3*(2**n))

def get(url,accept="application/json, application/geo+json, application/xml, text/xml, */*",label="request"):
    for n in range(5):
        try:
            with urlopen(Request(url,headers={"User-Agent":"ADI-WLF-V8.57","Accept":accept}),timeout=60) as r:
                b=r.read(LIMIT+1)
                if len(b)>LIMIT:raise RuntimeError(label+" exceeds size limit")
                return b,r.headers.get("Content-Type","")
        except HTTPError as e:
            if e.code not in (429,500,502,503,504) or n==4:raise RuntimeError(label+" HTTP "+str(e.code))
            time.sleep(wait(e.headers,n))
        except (URLError,TimeoutError) as e:
            if n==4:raise RuntimeError(label+" network "+type(e).__name__)
            time.sleep(wait({},n))
    raise RuntimeError(label+" retries exhausted")

def flatten(x,p=""):
    out=[]
    if isinstance(x,dict):
        for k,v in x.items():
            q=(p+"."+str(k)) if p else str(k)
            if isinstance(v,(dict,list)):out.extend(flatten(v,q))
            elif v is not None:out.append({"field":q,"value":str(v)[:1000]})
    elif isinstance(x,list):
        for i,v in enumerate(x):out.extend(flatten(v,f"{p}[{i}]"))
    return out

def signed(href):
    raw,_=get("https://planetarycomputer.microsoft.com/api/sas/v1/sign?"+urlencode({"href":href}),label="SAS signing")
    obj=json.loads(raw.decode("utf-8"))
    if not obj.get("href"):raise RuntimeError("SAS signing returned no href")
    return obj["href"]

def fetch_meta(href):
    last=None
    for n in range(4):
        try:return get(signed(href),"application/xml, text/xml, application/json, text/plain, */*","RTC metadata")
        except Exception as e:
            last=e
            if n<3:time.sleep(min(45,3*(2**n)))
    raise RuntimeError(type(last).__name__+": "+str(last)[:160])

def main():
    if not SRC.exists() or not GRD.exists():raise RuntimeError("V8.52/V8.56 evidence missing")
    source=json.loads(SRC.read_text())
    grd=json.loads(GRD.read_text())
    grd_map={}
    for x in grd.get("scene_metadata_results",[]):grd_map.setdefault(x.get("rtc_scene_id"),[]).append(x)
    results=[]
    for scene in source.get("source_rtc_scenes",[]):
        rid=scene.get("rtc_scene_id")
        collection=scene.get("rtc_collection") or "sentinel-1-rtc"
        url="https://planetarycomputer.microsoft.com/api/stac/v1/collections/"+collection+"/items/"+rid
        raw,_=get(url,label="exact RTC STAC item")
        item=json.loads(raw.decode("utf-8"))
        props=item.get("properties",{})
        propfacts=flatten(props)
        linkrows=[]
        for l in item.get("links",[]):
            href=l.get("href","")
            linkrows.append({"rel":l.get("rel"),"title":l.get("title"),"type":l.get("type"),
              "href_host":re.sub(r"^https?://","",href).split("/")[0] if href else None})
        assets=[]
        searchable=[x["field"]+"="+x["value"] for x in propfacts]
        for key,a in item.get("assets",{}).items():
            href=a.get("href","")
            typ=str(a.get("type",""))
            title=str(a.get("title",""))
            roles=a.get("roles",[])
            meta=bool(PAT.search(key+" "+title+" "+typ+" "+" ".join(roles if isinstance(roles,list) else [])))
            rec={"key":key,"title":a.get("title"),"type":a.get("type"),"roles":roles,
                 "metadata_like":meta,"download_attempted":False}
            if meta and href and (re.search(r"xml|json|text",typ,re.I) or re.search(r"\.(xml|json|txt|md)(\?|$)",href,re.I) or re.search(r"manifest|metadata|processing|report",key+" "+title,re.I)):
                rec["download_attempted"]=True
                try:
                    data,ctype=fetch_meta(href)
                    rec.update({"download_ok":True,"content_type":ctype,"bytes":len(data),"sha256":hashlib.sha256(data).hexdigest()})
                    txt=data.decode("utf-8","replace")
                    try:
                        obj=json.loads(txt); vals=flatten(obj); rec["format"]="json"
                    except Exception:
                        vals=[]
                        try:
                            import xml.etree.ElementTree as ET
                            root=ET.fromstring(data)
                            for el in root.iter():
                                if isinstance(el.tag,str) and (el.text or "").strip():
                                    vals.append({"field":el.tag.split("}")[-1],"value":(el.text or "").strip()[:1000]})
                            rec["format"]="xml"
                        except Exception:
                            vals=[{"field":"text_preview","value":txt[:1200]}];rec["format"]="text_or_unparsed"
                    rec["selected_processing_facts"]=[v for v in vals if FACT.search(v["field"])][:250]
                    searchable.extend(v["field"]+"="+v["value"] for v in vals)
                except Exception as e:rec.update({"download_ok":False,"error":str(e)[:240]})
            assets.append(rec)
        corpus="\n".join(searchable).lower()
        source_ids=[]
        for g in grd_map.get(rid,[]):
            if g.get("grd_item_id"):source_ids.append(g["grd_item_id"])
            for v in (g.get("grd_properties") or {}).values():
                if isinstance(v,(str,int,float)):source_ids.append(str(v))
        matched=[v for v in source_ids if v.lower() in corpus]
        cats={
          "software_or_processor_version":bool(re.search(r"(software|processor|processing.?software|version)",corpus)),
          "rtc_algorithm_or_product_generation":bool(re.search(r"(rtc.?algorithm|radiometric.?terrain.?correction|terrain.?correction|rtc.?version)",corpus)),
          "dem_source_or_version":bool(re.search(r"(\bdem\b|digital elevation|elevation model|terrain model)",corpus)),
          "radiometric_calibration_applied":bool(re.search(r"(calibration.{0,80}(applied|method|gamma|sigma|beta)|gamma.?0|sigma.?0|beta.?0)",corpus)),
          "thermal_or_border_noise_handling":bool(re.search(r"(thermal noise|border noise|noise removal|noise correction)",corpus)),
          "radiometric_quantity_and_reference":bool(re.search(r"(gamma.?0|sigma.?0|beta.?0|radiometric quantity|backscatter coefficient)",corpus)),
          "exact_grd_source_identifier_repeated":bool(matched)}
        results.append({"rtc_scene_id":rid,"rtc_collection":collection,"rtc_datetime":props.get("datetime"),
          "rtc_properties":props,"rtc_links":linkrows,"rtc_asset_inventory":assets,
          "rtc_metadata_assets_downloaded":sum(bool(a.get("download_ok")) for a in assets),
          "source_grd_ids_expected":list(dict.fromkeys(source_ids))[:30],
          "source_grd_ids_found_in_rtc_metadata":list(dict.fromkeys(matched))[:30],
          "evidence_categories_detected":cats,
          "interpretation":"Keyword or metadata discovery is not proof that a processing step was applied. Proof requires an authoritative manifest linked to this exact RTC output and its exact source input."})
    required=["software_or_processor_version","rtc_algorithm_or_product_generation","dem_source_or_version",
      "radiometric_calibration_applied","thermal_or_border_noise_handling","radiometric_quantity_and_reference","exact_grd_source_identifier_repeated"]
    complete=sum(1 for s in results if all(s["evidence_categories_detected"].get(k) for k in required))
    report={"version":"V8.57","generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "status":"V857_RTC_PROCESSING_MANIFEST_AUDIT_COMPLETE","scenes":results,
      "summary":{"rtc_scenes_examined":len(results),
        "rtc_metadata_assets_downloaded":sum(s["rtc_metadata_assets_downloaded"] for s in results),
        "scenes_with_all_discovery_categories":complete,
        "scene_specific_rtc_processing_provenance_certified":False,"required_evidence_categories":required},
      "decision":{"rtc_provenance_promoted":False,"candidate_re_ranking_performed":False,
        "candidate_coordinates_modified":False,"exploratory_candidates_preserved":True,"leaks_confirmed":0,
        "next_gate":"Promote provenance only if an authoritative scene-linked manifest identifies exact RTC output and GRD input, software/version, calibration, noise handling, DEM/terrain correction and radiometric reference."},
      "integrity":{"synthetic_data_used":False,"coordinates_fabricated":False,"main_modified":False,
        "commerce_modified":False,"production_deployed":False}}
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps({"status":report["status"],**report["summary"],"candidate_re_ranking_performed":False,"leaks_confirmed":0},indent=2,ensure_ascii=False))

if __name__=="__main__":main()
