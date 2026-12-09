#!/usr/bin/env python3
"""V8.72 integrated radar-optical evidence map with metadata-backed Sentinel-2 calibration."""
import csv, json, math, re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
import time
import xml.etree.ElementTree as ET
import rasterio
from pyproj import Transformer

API="https://planetarycomputer.microsoft.com/api/stac/v1"
SIGN="https://planetarycomputer.microsoft.com/api/sas/v1/sign"
UA={"User-Agent":"ADI-WLF-V8.71","Accept":"application/json"}
CAND=Path("v868-sentinel1-radar-anomalies-map.geojson")
OBS=Path("v870-optical-pixel-observations.json")
OUT=Path("v872-radar-optical-evidence.json")
CSV=Path("v872-radar-optical-evidence.csv")
GEO=Path("v872-radar-optical-evidence-map.geojson")
QA=Path("v872-integrated-evidence-qa.json")
SIGNED={}; ITEMS={}

def get_json(url, attempts=7):
    for i in range(attempts):
        try:
            with urlopen(Request(url,headers=UA),timeout=90) as r: return json.loads(r.read())
        except HTTPError as e:
            if e.code not in (429,500,502,503,504) or i==attempts-1: raise
            try: delay=float(e.headers.get("Retry-After",min(60,2**i)))
            except (TypeError,ValueError): delay=min(60,2**i)
            time.sleep(max(1,min(90,delay)))
        except URLError:
            if i==attempts-1: raise
            time.sleep(min(60,2**i))
    raise RuntimeError("HTTP retries exhausted")

def item_for(collection,iid):
    key=(collection,iid)
    if key not in ITEMS: ITEMS[key]=get_json(f"{API}/collections/{collection}/items/{iid}")
    return ITEMS[key]

def signed(href):
    if href not in SIGNED:
        d=get_json(SIGN+"?"+urlencode({"href":href}))
        if not d.get("href"): raise RuntimeError("SAS signing returned no href")
        SIGNED[href]=d["href"]
    return SIGNED[href]

def sample_asset(item,key,lon,lat):
    asset=item.get("assets",{}).get(key)
    if not asset or not asset.get("href"): return {"valid":False,"reason":"asset_missing"}
    try:
        with rasterio.open(signed(asset["href"])) as ds:
            if ds.crs is None: return {"valid":False,"reason":"missing_crs"}
            x,y=Transformer.from_crs("EPSG:4326",ds.crs,always_xy=True).transform(lon,lat)
            if not (ds.bounds.left<=x<=ds.bounds.right and ds.bounds.bottom<=y<=ds.bounds.top):
                return {"valid":False,"reason":"outside_asset"}
            a=list(ds.sample([(x,y)],masked=True))[0]
            v=float(a[0])
            if bool(getattr(a[0],"mask",False)) or not math.isfinite(v):
                return {"valid":False,"reason":"nodata"}
            rb=(asset.get("raster:bands") or [{}])[0]
            scale=rb.get("scale")
            offset=rb.get("offset")
            if scale is None and ds.scales and ds.scales[0] not in (None,1.0): scale=ds.scales[0]
            if offset is None and ds.offsets and ds.offsets[0] not in (None,0.0): offset=ds.offsets[0]
            return {"valid":True,"raw_dn":v,"scale_metadata":scale,"offset_metadata":offset,
                    "crs":ds.crs.to_string(),"resolution_m":[abs(float(ds.res[0])),abs(float(ds.res[1]))],
                    "pixel_size_native":True,"resampling":False,"nodata":ds.nodata}
    except Exception as e: return {"valid":False,"reason":str(e)[:300]}

S2_META_CACHE={}
def s2_product_calibration(item):
    """Read Sentinel-2 L2A product XML; never guess quantification or band offsets."""
    item_id=item.get("id","unknown")
    if item_id in S2_META_CACHE: return S2_META_CACHE[item_id]
    candidates=[]
    for key,asset in item.get("assets",{}).items():
        href=asset.get("href","")
        title=(asset.get("title","")+" "+key).lower()
        media=(asset.get("type","") or "").lower()
        if href.lower().endswith(".xml") or "metadata" in title or "xml" in media:
            if href: candidates.append((key,href))
    for link in item.get("links",[]):
        href=link.get("href","")
        rel=(link.get("rel","") or "").lower()
        typ=(link.get("type","") or "").lower()
        if href and (href.lower().endswith(".xml") or rel in ("via","describedby") and "xml" in typ):
            candidates.append((rel,href))
    last_error="PRODUCT_METADATA_XML_NOT_FOUND"
    for key,href in candidates:
        try:
            url=signed(href) if "blob.core.windows.net" in href or "storage" in href else href
            with urlopen(Request(url,headers=UA),timeout=90) as response:
                root=ET.fromstring(response.read())
            qnode=root.find(".//{*}BOA_QUANTIFICATION_VALUE")
            if qnode is None or not qnode.text: 
                last_error="BOA_QUANTIFICATION_VALUE_MISSING"; continue
            quant=float(qnode.text)
            if not math.isfinite(quant) or quant<=0:
                last_error="BOA_QUANTIFICATION_VALUE_INVALID"; continue
            offsets={}
            for node in root.findall(".//{*}BOA_ADD_OFFSET"):
                bid=node.attrib.get("band_id")
                if bid is not None and node.text:
                    offsets[int(bid)]=float(node.text)
            baseline=item.get("properties",{}).get("s2:processing_baseline")
            result={"quantification_value":quant,"band_offsets_dn":offsets,
                    "processing_baseline":baseline,"metadata_asset":key,
                    "status":"PRODUCT_METADATA_XML_READ"}
            S2_META_CACHE[item_id]=result
            return result
        except Exception as exc:
            last_error=f"METADATA_READ_ERROR:{str(exc)[:180]}"
    result={"status":last_error}
    S2_META_CACHE[item_id]=result
    return result

def s2_calibration(item,asset_key,sample):
    """Convert DN using product metadata: (DN + BOA_ADD_OFFSET)/BOA_QUANTIFICATION_VALUE."""
    band_id={"B04":3,"B08":7}.get(asset_key)
    meta=s2_product_calibration(item)
    if meta.get("status")!="PRODUCT_METADATA_XML_READ":
        return None,None,meta.get("status","PRODUCT_METADATA_UNAVAILABLE")
    q=meta["quantification_value"]
    offsets=meta.get("band_offsets_dn",{})
    baseline=item.get("properties",{}).get("s2:processing_baseline")
    if band_id in offsets:
        offset_dn=offsets[band_id]
    else:
        try:
            nums=[int(x) for x in re.findall(r"\d+",str(baseline))]
            if (nums[0],nums[1]) >= (4,0):
                return None,None,"BOA_ADD_OFFSET_MISSING_FOR_MODERN_BASELINE"
            offset_dn=0.0
        except Exception:
            return None,None,"PROCESSING_BASELINE_UNREADABLE"
    return 1.0/q,offset_dn/q,"PRODUCT_METADATA_CALIBRATION_APPLIED"

def main():
    prior=json.loads(OBS.read_text())
    fc=json.loads(CAND.read_text())
    features=fc.get("features",[])
    by_candidate={}
    records=[]
    for o in prior.get("observations",[]):
        cid=o.get("candidate_id"); collection=o.get("collection"); iid=o.get("item_id")
        if not cid or not iid: continue
        feat=next((f for f in features if f.get("properties",{}).get("id")==cid),None)
        if not feat: continue
        lon,lat=feat["geometry"]["coordinates"][:2]
        item=item_for(collection,iid)
        props=item.get("properties",{})
        if collection=="sentinel-2-l2a":
            red=sample_asset(item,"B04",lon,lat); nir=sample_asset(item,"B08",lon,lat)
            scl=sample_asset(item,"SCL",lon,lat)
            sclv=scl.get("raw_dn")
            # Strict accepted SCL classes: vegetation, non-vegetated, water.
            scl_ok=bool(scl.get("valid") and sclv in (4,5,6))
            sr,ro,rs=s2_calibration(item,"B04",red)
            sn,no,ns=s2_calibration(item,"B08",nir)
            rr=red.get("raw_dn"); nr=nir.get("raw_dn")
            red_ref=(rr*sr+ro) if red.get("valid") and sr is not None and ro is not None else None
            nir_ref=(nr*sn+no) if nir.get("valid") and sn is not None and no is not None else None
            calibrated=(red_ref is not None and nir_ref is not None and red_ref>0 and nir_ref>0)
            ndvi=((nir_ref-red_ref)/(nir_ref+red_ref)) if calibrated and nir_ref+red_ref else None
            valid=bool(scl_ok and calibrated and ndvi is not None and -1<=ndvi<=1)
            rec={"candidate_id":cid,"collection":collection,"item_id":iid,"datetime":props.get("datetime"),
              "processing_baseline":props.get("s2:processing_baseline"),
              "red":red,"nir":nir,"scl":scl,"scl_allowed_classes":[4,5,6],"scl_valid":scl_ok,
              "red_reflectance":red_ref,"nir_reflectance":nir_ref,"ndvi_calibrated":ndvi,
              "red_calibration_status":rs,"nir_calibration_status":ns,
              "pixel_observation_valid":valid,
              "status":"VALID_CALIBRATED_OPTICAL_SAMPLE" if valid else "REJECTED_OR_UNCALIBRATED"}
        elif collection=="landsat-c2-l2":
            red=sample_asset(item,"red",lon,lat); nir=sample_asset(item,"nir08",lon,lat)
            qa=sample_asset(item,"qa_pixel",lon,lat); st=sample_asset(item,"lwir11",lon,lat)
            q=qa.get("raw_dn")
            # Reject fill, dilated cloud, cirrus, cloud, cloud shadow and snow.
            qa_clear=bool(qa.get("valid") and q is not None and (int(q)&63)==0)
            rd=red.get("raw_dn"); nd=nir.get("raw_dn"); td=st.get("raw_dn")
            red_ref=rd*0.0000275-0.2 if red.get("valid") and rd is not None else None
            nir_ref=nd*0.0000275-0.2 if nir.get("valid") and nd is not None else None
            ndvi=((nir_ref-red_ref)/(nir_ref+red_ref)) if qa_clear and red_ref is not None and nir_ref is not None and red_ref>0 and nir_ref>0 and nir_ref+red_ref else None
            temp_c=(td*0.00341802+149.0-273.15) if qa_clear and st.get("valid") and td is not None else None
            valid=bool(qa_clear and ndvi is not None and -1<=ndvi<=1)
            rec={"candidate_id":cid,"collection":collection,"item_id":iid,"datetime":props.get("datetime"),
              "red":red,"nir":nir,"qa_pixel":qa,"qa_pixel_clear":qa_clear,"surface_temperature_asset":st,
              "red_reflectance":red_ref,"nir_reflectance":nir_ref,"ndvi_calibrated":ndvi,
              "surface_temperature_c":temp_c,
              "scaling":"Landsat Collection 2 Level-2 SR: DN*0.0000275-0.2; ST: DN*0.00341802+149 K",
              "pixel_observation_valid":valid,
              "status":"VALID_CALIBRATED_OPTICAL_SAMPLE" if valid else "REJECTED_OR_INVALID_QA"}
        else: continue
        records.append(rec); by_candidate.setdefault(cid,[]).append(rec)
    for f in features:
        cid=f.get("properties",{}).get("id"); rs=by_candidate.get(cid,[])
        good=sum(x["pixel_observation_valid"] for x in rs)
        evidence_class="RADAR_PLUS_OPTICAL_CONTEXT" if good else "RADAR_ONLY_NO_VALID_OPTICAL_SAMPLE"
        f["properties"].update({"v872_evidence_class":evidence_class,
          "v872_radar_anomaly_present":True,
          "v872_interpretation":"Optical surface context is available; it does not independently confirm a leak or identify buried infrastructure." if good else "No valid calibrated optical sample at this candidate; retain radar anomaly as unconfirmed." ,"v872_optical_samples_checked":len(rs),
          "v872_valid_calibrated_optical_samples":good,
          "v872_optical_qa_status":"CALIBRATED_SAMPLES_AVAILABLE" if good else "NO_VALID_CALIBRATED_SAMPLE",
          "map_display_label":"Anomalie radar Sentinel-1 — contexte optique V8.72, vérification terrain requise",
          "leak_confirmed":False,"field_verification_required":True})
    OUT.write_text(json.dumps({"version":"V8.72","generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "candidate_count":len(features),"sample_count":len(records),
      "valid_calibrated_sample_count":sum(x["pixel_observation_valid"] for x in records),
      "records":records,"interpretation":"Integrated radar-optical evidence register. Radar VV/VH and optical surface observations do not identify buried pipes, valves or metal and cannot prove a leak.",
      "limits":["Sentinel-2 calibration is accepted only with asset scale/offset metadata or a readable processing baseline.",
      "Only SCL classes 4, 5 and 6 are accepted; unclassified class 7 and cloud/shadow/snow classes are rejected.",
      "Landsat Collection 2 scaling and QA_PIXEL cloud/shadow/snow bits are applied.",
      "S2 B04/B08 are 10 m; SCL is 20 m. Samples are nearest native pixels without resampling.",
      "Candidate coordinates remain provisional and are not surveyed GPS.",
      "No cause, leak confirmation or confidence percentage is inferred."]},indent=2))
    with CSV.open("w",newline="",encoding="utf-8") as fp:
        w=csv.DictWriter(fp,fieldnames=["candidate_id","collection","item_id","datetime","pixel_observation_valid","ndvi_calibrated","red_reflectance","nir_reflectance","surface_temperature_c","status"])
        w.writeheader()
        for x in records: w.writerow({k:x.get(k) for k in w.fieldnames})
    GEO.write_text(json.dumps({"type":"FeatureCollection","name":"V8.71 optical radiometry QA map","features":features},indent=2,ensure_ascii=False))
    qa={"version":"V8.72","candidate_count":len(features),"sample_count":len(records),
      "valid_calibrated_sample_count":sum(x["pixel_observation_valid"] for x in records),
      "all_candidates_retained":len(features)==len(fc.get("features",[])),
      "coordinates_modified":False,"leak_claims":False,"fabricated_confidence":False,
      "main_modified":False,"commerce_modified":False,"production_deployed":False,
      "status":"V872_INTEGRATED_EVIDENCE_COMPLETE" if records else "V872_NO_SAMPLES"}
    QA.write_text(json.dumps(qa,indent=2,ensure_ascii=False)); print(json.dumps(qa,indent=2))
    if not records: raise RuntimeError("No optical observations available for V8.71 QA")
if __name__=="__main__": main()
