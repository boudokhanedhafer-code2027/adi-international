#!/usr/bin/env python3
"""V8.32 read-only RGCI point metadata, geometry and datum audit."""
# Audit revision: explicit geometry/attribute consistency and point-level evidence inventory.
import json, math
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

PILOT=(5.416,-4.020)
AOI=(-4.10,5.33,-3.94,5.50)  # search envelope only, not a surveyed boundary
UA="ADI-Water-Leak-Finder-V8.32-read-only/1.0"
OUT=Path("v832-rgci-point-metadata-and-datum-audit.json")
ITEM="https://www.arcgis.com/sharing/rest/content/items/3c9985b3d6ae45b0aff6f818109d89ba"
LAYERS={
 "NRGAE_mod":"https://services8.arcgis.com/oTalEaSXAuyNT7xf/arcgis/rest/services/NRGAE_mod/FeatureServer/0",
 "RGIO_jointure":"https://services8.arcgis.com/oTalEaSXAuyNT7xf/arcgis/rest/services/RGIO_jointure/FeatureServer/0",
 "RGIR":"https://services8.arcgis.com/oTalEaSXAuyNT7xf/arcgis/rest/services/RGIR/FeatureServer/0"
}
PNSFR="https://web.agriculture.gouv.ci/uploads/publications/176060239290.pdf"

def get(url, limit=25000000):
    req=Request(url,headers={"User-Agent":UA,"Accept":"application/json,application/pdf,*/*"})
    with urlopen(req,timeout=45) as r:
        data=r.read(limit+1)
        if len(data)>limit: raise ValueError("response exceeded size limit")
        return data,r.status,r.geturl(),dict(r.headers)

def jget(url, **params):
    suffix=("?"+urlencode(params)) if params else ""
    raw,status,final,_=get(url+suffix)
    obj=json.loads(raw.decode("utf-8"))
    if isinstance(obj,dict) and obj.get("error"): raise ValueError(str(obj["error"])[:400])
    return obj,status,final

def dist(lat,lon):
    p1,p2=map(math.radians,(PILOT[0],lat))
    dp=math.radians(lat-PILOT[0]); dl=math.radians(lon-PILOT[1])
    z=math.sin(dp/2)**2+math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return 6371.0088*2*math.asin(math.sqrt(z))

def audit_layer(name,url):
    meta,status,final=jget(url,f="pjson")
    params={"where":"1=1","geometry":",".join(map(str,AOI)),"geometryType":"esriGeometryEnvelope",
      "inSR":"4326","spatialRel":"esriSpatialRelIntersects","outFields":"*",
      "returnGeometry":"true","outSR":"4326","f":"json","resultRecordCount":"200","resultOffset":"0"}
    features=[]; errors=[]; sr=None
    for _ in range(20):
        try: page,_,_=jget(url.rstrip("/")+"/query",**params)
        except Exception as e: errors.append(type(e).__name__+": "+str(e)[:250]); break
        sr=page.get("spatialReference") or sr
        batch=page.get("features",[]); features.extend(batch)
        if not batch or len(batch)<int(params["resultRecordCount"]): break
        params["resultOffset"]=str(int(params["resultOffset"])+len(batch))
    wkid=(sr or {}).get("latestWkid") or (sr or {}).get("wkid")
    rows=[]
    for f in features:
        a=f.get("attributes") or {}; g=f.get("geometry") or {}
        lat=lon=None
        if "x" in g and "y" in g and wkid in (4326,4269):
            lon,lat=float(g["x"]),float(g["y"])
        delta=None
        try:
            if lat is not None and a.get("Latitude") is not None and a.get("Longitude") is not None:
                p1,p2=map(math.radians,(lat,float(a["Latitude"])))
                dp=math.radians(float(a["Latitude"])-lat); dl=math.radians(float(a["Longitude"])-lon)
                z=math.sin(dp/2)**2+math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
                delta=6371008.8*2*math.asin(math.sqrt(z))
        except (TypeError,ValueError): pass
        rows.append({"matricule":a.get("Matricule"),"attributes":a,
          "geometry_wgs84":{"latitude":lat,"longitude":lon,"spatial_reference":sr},
          "attribute_vs_geometry_difference_m":round(delta,3) if delta is not None else None,
          "distance_from_abobo_km":round(dist(lat,lon),3) if lat is not None else None,
          "survey_date_present":any("date" in k.lower() or "epoch" in k.lower() for k,v in a.items() if v not in (None,"")),
          "datum_epoch_present":any(any(t in k.lower() for t in ("datum","reference_frame","epoch","epsg","crs")) and v not in (None,"") for k,v in a.items()),
          "horizontal_uncertainty_present":any(any(t in k.lower() for t in ("uncert","precision","sigma","accuracy")) and v not in (None,"") for k,v in a.items())})
    rows.sort(key=lambda r:r["distance_from_abobo_km"] if r["distance_from_abobo_km"] is not None else 1e9)
    counts={}
    for r in rows:
        a=r["attributes"]; c=a.get("Communes") or a.get("communes") or a.get("localité") or a.get("Localite") or "NOT_RECORDED"
        counts[str(c)]=counts.get(str(c),0)+1
    return {"layer_name":name,"url":final,"http_status":status,
      "service_metadata":{"name":meta.get("name"),"description":meta.get("description"),
       "copyright_text":meta.get("copyrightText"),"spatial_reference":meta.get("spatialReference"),
       "geometry_type":meta.get("geometryType"),"fields":[{"name":x.get("name"),"alias":x.get("alias"),"type":x.get("type")} for x in meta.get("fields",[])]},
      "feature_count":len(rows),"commune_counts":counts,"nearest_15":rows[:15],
      "all_records":rows,"query_errors":errors}

def main():
    report={"version":"V8.32","generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "mode":"READ_ONLY_RGCI_POINT_METADATA_AND_DATUM_AUDIT","pilot":{"lat":PILOT[0],"lon":PILOT[1]},
      "screening_envelope_wgs84":{"xmin":AOI[0],"ymin":AOI[1],"xmax":AOI[2],"ymax":AOI[3]},
      "screening_envelope_warning":"Search window only; not a surveyed or cadastral boundary.",
      "sources":[],"layers":[]}
    for sid,url in [("RGCI_ITEM_METADATA",ITEM+"?f=pjson"),("RGCI_ITEM_DATA",ITEM+"/data?f=pjson")]:
        try:
            obj,st,final=jget(url)
            report["sources"].append({"id":sid,"url":final,"http_status":st,
              "title":obj.get("title"),"owner":obj.get("owner"),"access":obj.get("access"),
              "operational_layer_titles":[x.get("title") for x in obj.get("operationalLayers",[])] if sid=="RGCI_ITEM_DATA" else None})
        except Exception as e: report["sources"].append({"id":sid,"url":url,"error":type(e).__name__+": "+str(e)[:250]})
    for name,url in LAYERS.items():
        try: report["layers"].append(audit_layer(name,url))
        except Exception as e: report["layers"].append({"layer_name":name,"url":url,"error":type(e).__name__+": "+str(e)[:250]})
    try:
        raw,st,final,headers=get(PNSFR)
        report["sources"].append({"id":"PNSFR_OFFICIAL_GOVERNMENT_PDF","url":final,"http_status":st,
          "content_type":headers.get("Content-Type"),"bytes_read":len(raw),"pdf_signature_valid":raw[:5]==b"%PDF-",
          "scope":"National programme context only, not point-specific survey evidence."})
    except Exception as e: report["sources"].append({"id":"PNSFR_OFFICIAL_GOVERNMENT_PDF","url":PNSFR,"error":type(e).__name__+": "+str(e)[:250]})
    rows=[r for l in report["layers"] for r in l.get("all_records",[])]
    nrgae=next((l for l in report["layers"] if l.get("layer_name")=="NRGAE_mod"),{})
    report["summary"]={"features_in_search_envelope":sum(l.get("feature_count",0) for l in report["layers"]),
      "nrgae_features_labelled_abobo":nrgae.get("commune_counts",{}).get("ABOBO",0),
      "nearest_nrgae_record":(nrgae.get("nearest_15") or [None])[0],
      "records_with_survey_date":sum(r["survey_date_present"] for r in rows),
      "records_with_datum_or_epoch":sum(r["datum_epoch_present"] for r in rows),
      "records_with_horizontal_uncertainty":sum(r["horizontal_uncertainty_present"] for r in rows),
      "independently_validated_ground_controls":0,"gps_leak_candidates_created":False,
      "decision":"POINT_GEOMETRIES_AND_ATTRIBUTE_SCHEMA_AUDITED_POINT_LEVEL_SURVEY_CERTIFICATES_STILL_REQUIRED"}
    report["interpretation"]=[
      "The service is queried with an explicit WGS84 output geometry request; this does not certify the original survey datum or epoch.",
      "Agreement between latitude/longitude attributes and returned geometry is an internal consistency check, not absolute geodetic accuracy validation.",
      "A matricule or map marker alone is not a survey certificate.",
      "The government programme PDF provides national context only, not individual point accuracy.",
      "No point is used to calibrate Sentinel-1 and no leak candidate is created."]
    report["safety_invariants"]={"gps_leak_candidates_created":False,"leak_diagnosis":False,
      "source_rasters_modified":False,"reprojection":False,"resampling":False,
      "main_branch_modified":False,"adi_commerce_modified":False,"production_deployment":False}
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps({"version":"V8.32","summary":report["summary"],
      "layers":[{"name":l.get("layer_name"),"count":l.get("feature_count"),"communes":l.get("commune_counts"),"errors":l.get("query_errors")} for l in report["layers"]],
      "sources":report["sources"],"safety_invariants":report["safety_invariants"]},indent=2,ensure_ascii=False))
    return 0
if __name__=="__main__": raise SystemExit(main())
