#!/usr/bin/env python3
"""V8.70: extract actual optical raster pixels at provisional SAR candidate coordinates."""
import csv, json, math
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
import time
import rasterio
from pyproj import Transformer

CATALOG=Path("v869-optical-catalog-evidence.json")
CANDIDATES=Path("v868-sentinel1-radar-anomalies-map.geojson")
OUT=Path("v870-optical-pixel-observations.json")
CSV=Path("v870-optical-pixel-observations.csv")
GEO=Path("v870-anomaly-map-optical-evidence.geojson")
QA=Path("v870-optical-pixel-qa.json")
SIGN="https://planetarycomputer.microsoft.com/api/sas/v1/sign"
API="https://planetarycomputer.microsoft.com/api/stac/v1"
UA={"User-Agent":"ADI-WLF-V8.70","Accept":"application/json"}
SIGNED_URLS={}

def get_json(url, attempts=7):
    """Retry transient HTTP 429/5xx with Retry-After or exponential backoff."""
    last_error=None
    for attempt in range(attempts):
        try:
            with urlopen(Request(url,headers=UA),timeout=90) as r:
                return json.loads(r.read())
        except HTTPError as e:
            last_error=e
            if e.code not in (429,500,502,503,504) or attempt==attempts-1:
                raise
            retry_after=e.headers.get("Retry-After")
            try:
                delay=float(retry_after) if retry_after else min(60,2**attempt)
            except (TypeError,ValueError):
                delay=min(60,2**attempt)
            delay=max(1,min(90,delay))
            print(f"HTTP {e.code}; retry {attempt+1}/{attempts-1} after {delay:.1f}s",flush=True)
            time.sleep(delay)
        except URLError as e:
            last_error=e
            if attempt==attempts-1: raise
            delay=min(60,2**attempt)
            print(f"Network error; retry {attempt+1}/{attempts-1} after {delay:.1f}s: {e}",flush=True)
            time.sleep(delay)
    raise RuntimeError(f"Request failed after retries: {last_error}")

def sign(href):
    if href in SIGNED_URLS:
        return SIGNED_URLS[href]
    d=get_json(SIGN+"?"+urlencode({"href":href}))
    if not d.get("href"): raise RuntimeError("SAS signing returned no href")
    SIGNED_URLS[href]=d["href"]
    return d["href"]
def item_by_id(collection,item_id):
    url=f"{API}/collections/{collection}/items/{item_id}"
    return get_json(url)
def asset_url(item,key):
    a=item.get("assets",{}).get(key)
    if not a or not a.get("href"): return None
    return sign(a["href"])
def sample(url,lon,lat):
    if not url: return {"valid":False,"reason":"asset_missing"}
    try:
        with rasterio.open(url) as ds:
            if ds.crs is None: return {"valid":False,"reason":"missing_crs"}
            tx=Transformer.from_crs("EPSG:4326",ds.crs,always_xy=True)
            x,y=tx.transform(lon,lat)
            if not (ds.bounds.left<=x<=ds.bounds.right and ds.bounds.bottom<=y<=ds.bounds.top):
                return {"valid":False,"reason":"point_outside_asset"}
            vals=list(ds.sample([(x,y)],masked=True))[0]
            v=float(vals[0]) if len(vals) else None
            valid=(v is not None and math.isfinite(v) and not bool(getattr(vals[0],"mask",False)))
            return {"valid":bool(valid),"raw_dn":v if valid else None,
                    "crs":ds.crs.to_string(),"resolution_m":[abs(float(ds.res[0])),abs(float(ds.res[1]))],
                    "pixel_size_native":True,"resampling":False,"band_count":ds.count,
                    "nodata":ds.nodata}
    except Exception as e:
        return {"valid":False,"reason":str(e)[:400]}

def choose(records,collection):
    items=[x for x in records if x.get("collection")==collection]
    # Prefer low scene cloud, then temporal recency; keep dates separated where possible.
    items.sort(key=lambda x:(x.get("eo_cloud_cover_percent") is None,
        x.get("eo_cloud_cover_percent") if x.get("eo_cloud_cover_percent") is not None else 999,
        x.get("datetime") or ""),reverse=False)
    selected=[]
    for r in sorted(items,key=lambda x:(x.get("datetime") or ""),reverse=True):
        if len(selected)>=3: break
        if r.get("eo_cloud_cover_percent") is not None and r["eo_cloud_cover_percent"]>80: continue
        if all(abs((datetime.fromisoformat(r["datetime"].replace("Z","+00:00"))-
                    datetime.fromisoformat(s["datetime"].replace("Z","+00:00"))).days)>=20 for s in selected):
            selected.append(r)
    return selected or items[:1]

def main():
    cat=json.loads(CATALOG.read_text())
    fc=json.loads(CANDIDATES.read_text())
    records=cat.get("items",[])
    features=fc.get("features",[])
    if not features: raise RuntimeError("No V8.68 radar candidates")
    cache={}; observations=[]; errors=[]
    for feat in features:
        p=feat.get("properties",{}); cid=p.get("id")
        lon,lat=feat["geometry"]["coordinates"][:2]
        cand_records=[]
        # Match STAC item footprints from V8.69 evidence register.
        summary=cat.get("candidate_matches",{}).get(cid,{})
        matched=(summary.get("sentinel2",[])+summary.get("landsat",[]))
        for collection in ("sentinel-2-l2a","landsat-c2-l2"):
            for meta in choose(matched,collection):
                iid=meta.get("item_id")
                if not iid: continue
                key=(collection,iid)
                if key not in cache:
                    try: cache[key]=item_by_id(collection,iid)
                    except Exception as e:
                        cache[key]={"_error":str(e)}
                item=cache[key]
                if "_error" in item:
                    errors.append({"candidate_id":cid,"item_id":iid,"error":item["_error"]})
                    continue
                props=item.get("properties",{})
                dt=props.get("datetime") or meta.get("datetime")
                if collection=="sentinel-2-l2a":
                    band_keys={"red":"B04","nir":"B08","scl":"SCL"}
                    vals={k:sample(asset_url(item,a),lon,lat) for k,a in band_keys.items()}
                    scl=vals["scl"].get("raw_dn")
                    # SCL classes 3,8,9,10,11 are shadow/cloud/cirrus/snow; 0/1 invalid.
                    scl_ok=vals["scl"]["valid"] and scl not in (0,1,3,8,9,10,11)
                    red=vals["red"].get("raw_dn"); nir=vals["nir"].get("raw_dn")
                    ndvi=None
                    if scl_ok and vals["red"]["valid"] and vals["nir"]["valid"] and red is not None and nir is not None and nir+red:
                        ndvi=(nir-red)/(nir+red)
                    obs={"candidate_id":cid,"collection":collection,"item_id":iid,"datetime":dt,
                      "platform":props.get("platform"),"scene_cloud_percent":props.get("eo:cloud_cover"),
                      "epsg":props.get("proj:epsg"),"samples":vals,"scl_cloud_shadow_valid":scl_ok,
                      "ndvi_from_native_dn":ndvi,"ndvi_note":"Computed from native B08/B04 DN ratio only when SCL class is clear; no reflectance scaling required for ratio."}
                else:
                    band_keys={"red":"red","nir":"nir08","temperature":"lwir11","qa_pixel":"qa_pixel"}
                    vals={k:sample(asset_url(item,a),lon,lat) for k,a in band_keys.items()}
                    qa=vals["qa_pixel"].get("raw_dn")
                    qa_ok=vals["qa_pixel"]["valid"] and qa is not None and (int(qa)&((1<<0)|(1<<1)|(1<<2)|(1<<3)|(1<<4)|(1<<5)))==0
                    red=vals["red"].get("raw_dn"); nir=vals["nir"].get("raw_dn")
                    ndvi=None
                    if qa_ok and vals["red"]["valid"] and vals["nir"]["valid"] and red is not None and nir is not None:
                        sr=(red*0.0000275-0.2); sn=(nir*0.0000275-0.2)
                        if sn+sr: ndvi=(sn-sr)/(sn+sr)
                    st=vals["temperature"].get("raw_dn")
                    temp_c=((st*0.00341802+149.0)-273.15) if qa_ok and vals["temperature"]["valid"] and st is not None else None
                    obs={"candidate_id":cid,"collection":collection,"item_id":iid,"datetime":dt,
                      "platform":props.get("platform"),"scene_cloud_percent":props.get("eo:cloud_cover"),
                      "epsg":props.get("proj:epsg"),"samples":vals,"qa_pixel_clear":qa_ok,
                      "ndvi_scaled_reflectance":ndvi,"surface_temperature_c":temp_c,
                      "landsat_scaling":"Planetary Computer Landsat C2 L2 assets red/nir08/lwir11/qa_pixel; SR=DN*0.0000275-0.2; ST(K)=DN*0.00341802+149; Celsius=K-273.15"}
                obs["pixel_observation_valid"]=bool(
                    (obs.get("scl_cloud_shadow_valid") if collection=="sentinel-2-l2a" else obs.get("qa_pixel_clear"))
                    and (obs.get("ndvi_from_native_dn") is not None if collection=="sentinel-2-l2a" else obs.get("ndvi_scaled_reflectance") is not None))
                obs["leak_confirmed"]=False
                obs["cause_diagnosis"]="NOT_DETERMINED_BY_OPTICAL_PIXEL"
                cand_records.append(obs); observations.append(obs)
        p2=dict(p)
        p2.update({"v870_optical_observations":len(cand_records),
          "v870_valid_optical_observations":sum(x["pixel_observation_valid"] for x in cand_records),
          "v870_optical_status":"PIXELS_EXTRACTED_REQUIRES_INTERPRETATION" if cand_records else "PIXEL_EXTRACTION_UNAVAILABLE",
          "map_display_label":"Anomalie radar Sentinel-1 — données optiques échantillonnées, à vérifier sur le terrain",
          "leak_confirmed":False,"field_verification_required":True})
        feat["properties"]=p2
    OUT.write_text(json.dumps({"version":"V8.70","generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "candidate_count":len(features),"observation_count":len(observations),"observations":observations,
      "errors":errors,"interpretation":"Optical samples characterize surface reflectance/land cover and, for Landsat, surface temperature. They do not detect buried pipes, valves, metal or leaks.",
      "limits":["Only up to three scenes per optical collection and candidate were sampled.",
      "SCL/QA_PIXEL mask controls validity; scene cloud percentage is not point-level validity.",
      "Coordinates are provisional radar-derived coordinates, not surveyed GPS.",
      "Optical observations cannot identify buried infrastructure or confirm a leak."],
      "leak_confirmed":False,"confidence_percentages_fabricated":False},indent=2))
    with CSV.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=["candidate_id","collection","item_id","datetime","pixel_observation_valid","ndvi_from_native_dn","ndvi_scaled_reflectance","surface_temperature_c","cause_diagnosis"])
        w.writeheader()
        for x in observations: w.writerow({k:x.get(k) for k in w.fieldnames})
    GEO.write_text(json.dumps({"type":"FeatureCollection","name":"V8.70 radar anomaly map with optical pixel evidence","features":features},indent=2,ensure_ascii=False))
    qa={"version":"V8.70","candidate_count":len(features),"observation_count":len(observations),
      "valid_pixel_observations":sum(x["pixel_observation_valid"] for x in observations),
      "errors":errors,"all_candidates_retained":len(features)==len(fc.get("features",[])),
      "coordinates_modified":False,"leak_claims":False,"confidence_percentages_fabricated":False,
      "main_modified":False,"commerce_modified":False,"production_deployed":False,
      "status":"V870_OPTICAL_POINT_SAMPLING_COMPLETE" if observations else "V870_NO_PIXEL_OBSERVATIONS"}
    QA.write_text(json.dumps(qa,indent=2,ensure_ascii=False))
    print(json.dumps(qa,indent=2,ensure_ascii=False))
    if not observations: raise RuntimeError("No actual optical pixel observations extracted")
if __name__=="__main__": main()
