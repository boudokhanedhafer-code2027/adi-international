#!/usr/bin/env python3
"""V8.31 read-only discovery of Ivorian geodetic control records near Abobo."""
import json, math, re
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlencode

ITEM="3c9985b3d6ae45b0aff6f818109d89ba"
BASE=f"https://www.arcgis.com/sharing/rest/content/items/{ITEM}"
PILOT=(5.416,-4.020)
AOI=(-4.10,5.33,-3.94,5.50)  # screening window only, not a surveyed boundary
UA="ADI-Water-Leak-Finder-V8.31-read-only/1.0"
TERMS=("geodes","géodés","rgci","rgir","rgio","rgid","borne","control","contrôle","cign","cors","gnss","station")
OUT=Path("v831-ivorian-geodetic-control-catalog-audit.json")

def get_json(url):
    req=Request(url,headers={"User-Agent":UA,"Accept":"application/json"})
    with urlopen(req,timeout=35) as r:
        raw=r.read(12_000_000)
        if len(raw)>=12_000_000: raise ValueError("response exceeded 12 MB")
        return json.loads(raw.decode("utf-8")),r.status,r.geturl()

def urlq(url,**p): return url+("?" if "?" not in url else "&")+urlencode(p)

def find_service_urls(obj):
    out=set()
    if isinstance(obj,dict):
        for k,v in obj.items():
            if k.lower()=="url" and isinstance(v,str) and re.search(r"/(FeatureServer|MapServer)(/\d+)?/?$",v,re.I): out.add(v.rstrip("/"))
            out.update(find_service_urls(v))
    elif isinstance(obj,list):
        for v in obj: out.update(find_service_urls(v))
    return sorted(out)

def is_geodetic(name,fields):
    blob=(" ".join([name or ""]+[str(f.get("name",""))+" "+str(f.get("alias","")) for f in fields])).lower()
    return any(t in blob for t in TERMS)

def attr(attrs,terms):
    for k,v in attrs.items():
        if v not in (None,"") and any(t in str(k).lower() for t in terms): return v
    return None

def distance(lat,lon):
    p1,p2=map(math.radians,(PILOT[0],lat)); dp=math.radians(lat-PILOT[0]); dl=math.radians(lon-PILOT[1])
    a=math.sin(dp/2)**2+math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return round(6371.0088*2*math.asin(math.sqrt(a)),3)

def inspect_layer(url, layer_hint=None):
    meta,status,final=get_json(urlq(url,f="pjson"))
    if "error" in meta: raise ValueError(str(meta["error"])[:250])
    name=meta.get("name","unnamed layer"); fields=meta.get("fields",[])
    if not is_geodetic(name + ' ' + (layer_hint or ''),fields):
        return {"layer_name":name,"layer_url":final,"status":"SKIPPED_NOT_IDENTIFIED_AS_GEODETIC","field_names":[f.get("name") for f in fields]}
    params={"where":"1=1","geometry":",".join(map(str,AOI)),"geometryType":"esriGeometryEnvelope","inSR":"4326","spatialRel":"esriSpatialRelIntersects","outFields":"*","returnGeometry":"true","outSR":"4326","f":"json","resultRecordCount":"200","resultOffset":"0"}
    records=[]; errors=[]; query_sr={"wkid":4326}
    for _ in range(5):
        try: data,_,_=get_json(urlq(url.rstrip("/")+"/query",**params))
        except Exception as e: errors.append(type(e).__name__+": "+str(e)[:200]); break
        if "error" in data: errors.append(str(data["error"])[:250]); break
        query_sr=data.get("spatialReference") or {"wkid":4326}
        batch=data.get("features",[]); records.extend(batch)
        if not batch or len(batch)<int(params["resultRecordCount"]): break
        params["resultOffset"]=str(int(params["resultOffset"])+len(batch))
    output=[]
    for f in records[:1000]:
        a=f.get("attributes") or {}; g=f.get("geometry") or {}
        sr=query_sr
        lat=lon=None
        wkid=sr.get("latestWkid") or sr.get("wkid")
        latval=attr(a,("latitude","lat")); lonval=attr(a,("longitude","long","lon"))
        try:
            if latval not in (None,"") and lonval not in (None,""):
                lat=float(latval); lon=float(lonval)
        except (TypeError,ValueError):
            lat=lon=None
        if "x" in g and "y" in g and wkid in (4326,4269): lon,lat=float(g["x"]),float(g["y"])
        evidence={
          "point_identifier":attr(a,("id","code","name","nom","point","borne","station","matricule")),
          "coordinate_reference":attr(a,("crs","epsg","datum","reference","system","système")) or ("latitude/longitude attributes; datum and epoch unconfirmed" if lat is not None and lon is not None else wkid),
          "survey_date_or_epoch":attr(a,("date","survey","observation","epoch","époque")),
          "survey_method":attr(a,("method","méthode","survey","observation","type")),
          "horizontal_uncertainty":attr(a,("uncert","precision","précision","accuracy","sigma","std")),
          "source_organization":"BNETD/CIGN RGCI ArcGIS item; publisher attribution requires confirmation"}
        complete=all(evidence[k] not in (None,"") for k in ("point_identifier","coordinate_reference","survey_date_or_epoch","survey_method","horizontal_uncertainty"))
        output.append({"attributes":a,"latitude":lat,"longitude":lon,
          "distance_from_abobo_km":distance(lat,lon) if lat is not None and lon is not None else None,
          "traceability_fields":evidence,
          "record_status":"TRACEABLE_CONTROL_RECORD_CANDIDATE" if complete and lat is not None else "MAP_FEATURE_ONLY_NOT_VALIDATED_AS_SURVEY_CONTROL"})
    return {"layer_name":name,"layer_url":final,"http_status":status,"field_names":[f.get("name") for f in fields],
      "features_in_abobo_screening_envelope":len(output),"records":output,"query_errors":errors,
      "note":"Map features are discovery leads, not automatically certified survey control."}

def main():
    report={"version":"V8.31","generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "mode":"READ_ONLY_OFFICIAL_GEODETIC_CATALOG_DISCOVERY","pilot":{"name":"Abobo","latitude":PILOT[0],"longitude":PILOT[1]},
      "screening_envelope_wgs84":{"xmin":AOI[0],"ymin":AOI[1],"xmax":AOI[2],"ymax":AOI[3]},
      "screening_envelope_warning":"Search window only; not a surveyed or cadastral boundary.",
      "sources":[],"service_layers":[]}
    services=[]; layer_titles={}
    for sid,url in [
      ("RGCI_ARCGIS_ITEM_METADATA",BASE+"?f=pjson"),
      ("RGCI_ARCGIS_ITEM_DATA",BASE+"/data?f=pjson"),
      ("UN_BNETD_CIGN_AUTHORITY","https://www.un.org/geospatial/en/data/civ"),
      ("BNETD_CIGN_CIGEO_REFERENCE","https://storymaps.arcgis.com/stories/4cb4641c4f9c46369772ffced15890b2")]:
        try:
            if sid.startswith("RGCI_"):
                obj,status,final=get_json(url); services.extend(find_service_urls(obj))
                row={"id":sid,"url":final,"http_status":status,"response_keys":sorted(obj.keys()) if isinstance(obj,dict) else []}
                if sid.endswith("METADATA"): row.update({"title":obj.get("title"),"owner":obj.get("owner"),"type":obj.get("type"),"access":obj.get("access")})
                else:
                    report["arcgis_item_data"]=obj
                    for layer in obj.get("operationalLayers",[]):
                        if layer.get("url"):
                            layer_titles[layer["url"].rstrip("/")] = layer.get("title","")
            else:
                req=Request(url,headers={"User-Agent":UA})
                with urlopen(req,timeout=35) as r:
                    body=r.read(2_000_000).decode("utf-8","replace")
                    row={"id":sid,"url":r.geturl(),"http_status":r.status,"bytes_read":len(body),
                         "terms_found":{t:(t.lower() in body.lower()) for t in ("BNETD","CIGN","géodés","geodes","CIGEO")}}
            report["sources"].append(row)
        except Exception as e: report["sources"].append({"id":sid,"url":url,"error":type(e).__name__+": "+str(e)[:250]})
    for service in services:
        try:
            if re.search(r"/(FeatureServer|MapServer)/\d+$",service,re.I):
                report["service_layers"].append(inspect_layer(service, layer_titles.get(service)))
            else:
                info,_,_=get_json(urlq(service,f="pjson"))
                for layer in info.get("layers",[]):
                    u=service+"/"+str(layer["id"])
                    try: report["service_layers"].append(inspect_layer(u, layer_titles.get(u)))
                    except Exception as e: report["service_layers"].append({"layer_url":u,"error":type(e).__name__+": "+str(e)[:200]})
        except Exception as e: report["service_layers"].append({"service_url":service,"error":type(e).__name__+": "+str(e)[:200]})
    recs=[r for layer in report["service_layers"] for r in layer.get("records",[])]
    accepted=[r for r in recs if r["record_status"]=="TRACEABLE_CONTROL_RECORD_CANDIDATE"]
    report["summary"]={"service_urls_discovered":len(set(services)),"layers_examined":len(report["service_layers"]),
      "map_features_in_abobo_envelope":len(recs),"traceable_control_record_candidates":len(accepted),
      "independently_validated_abobo_ground_controls":0,"gps_leak_candidates_created":False,
      "decision":"OFFICIAL_MAP_FEATURES_FOUND_REQUIRES_SURVEY_REGISTER_AND_INDEPENDENT_VALIDATION" if recs else
        "CATALOG_QUERY_INCOMPLETE_OR_NO_FEATURES_FOUND_BNETD_CIGN_RECORDS_REQUIRED"}
    report["interpretation"]=[
      "A geodetic reference mark is not a leak location and is never converted to an ADI-SUS leak candidate.",
      "Map features without traceable survey date, method, coordinate reference and horizontal uncertainty are not accepted as ground control.",
      "No Sentinel-1 absolute geolocation accuracy is calculated by this audit.",
      "BNETD/CIGN confirmation of identity, current status, frame/epoch and survey documentation remains required."]
    report["safety_invariants"]={"gps_leak_candidates_created":False,"leak_diagnosis":False,"source_rasters_modified":False,
      "reprojection":False,"resampling":False,"main_branch_modified":False,"adi_commerce_modified":False,"production_deployment":False}
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps({"version":"V8.31","sources":report["sources"],"service_urls_discovered":len(set(services)),
      "layers_examined":len(report["service_layers"]),"map_features_in_abobo_envelope":len(recs),
      "traceable_control_record_candidates":len(accepted),"decision":report["summary"]["decision"],
      "gps_leak_candidates_created":False,"main_branch_modified":False,"adi_commerce_modified":False,
      "production_deployment":False},indent=2,ensure_ascii=False))
    return 0

if __name__=="__main__": raise SystemExit(main())
