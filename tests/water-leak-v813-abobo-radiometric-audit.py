#!/usr/bin/env python3
"""V8.13 Abobo Sentinel-1 RTC radiometric metadata audit.
Metadata quality gate only. No leak classification or GPS candidates.
"""
import json
import requests
import rasterio

STAC="https://planetarycomputer.microsoft.com/api/stac/v1/search"
TOKEN_URL="https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel-1-rtc"
BBOX=[-4.10,5.37,-3.95,5.50]
IDS=[
 "S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A_rtc",
 "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_rtc"
]
OUT="v813-abobo-radiometric-audit.json"

def main():
    q=requests.post(STAC,json={"collections":["sentinel-1-rtc"],"bbox":BBOX,
        "datetime":"2026-11-01T00:00:00Z/2026-12-01T23:59:59Z","limit":100},timeout=90)
    q.raise_for_status()
    byid={x["id"]:x for x in q.json().get("features",[])}
    token_response=requests.get(TOKEN_URL,timeout=45);token_response.raise_for_status()
    sas=token_response.json().get("token")
    if not sas: raise RuntimeError("Planetary Computer SAS token missing")
    out={"version":"V8.13-Abobo-radiometric-metadata-audit",
        "area":"Marché central d'Abobo — exemple à confirmer, Abidjan, Côte d'Ivoire",
        "bbox_epsg4326":BBOX,"collection":"sentinel-1-rtc","acquisitions":[],
        "product_identity_gate":False,"cross_date_radiometric_consistency_gate":"NOT_PROVEN",
        "gps_candidates_enabled":False}
    for item_id in IDS:
        item=byid.get(item_id)
        if not item: raise RuntimeError("STAC item absent in Abobo search: "+item_id)
        props=item.get("properties",{})
        row={"id":item_id,"properties":{k:props.get(k) for k in (
            "datetime","platform","sat:orbit_state","sat:relative_orbit",
            "sar:instrument_mode","sar:product_type","sar:polarizations",
            "sar:frequency_band","sar:center_frequency","sar:incidence_angle")},
            "assets":{}}
        for pol in ("vv","vh"):
            asset=item.get("assets",{}).get(pol)
            if not asset: raise RuntimeError(item_id+" missing "+pol+" asset")
            href=asset["href"].split("?",1)[0]
            if ".blob.core.windows.net/" in href: href+="?"+sas
            with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                GDAL_HTTP_MAX_RETRY="2",GDAL_HTTP_RETRY_DELAY="1"):
                with rasterio.open(href) as ds:
                    row["assets"][pol]={
                        "stac":{"title":asset.get("title"),"type":asset.get("type"),
                            "roles":asset.get("roles"),"raster:bands":asset.get("raster:bands"),
                            "file:size":asset.get("file:size")},
                        "cog":{"driver":ds.driver,"dtype":ds.dtypes[0],"nodata":ds.nodata,
                            "units":list(ds.units) if ds.units else None,
                            "scale":list(ds.scales),"offset":list(ds.offsets),
                            "band_tags":ds.tags(1),"dataset_tags":ds.tags(),
                            "crs":str(ds.crs),
                            "resolution":[abs(ds.transform.a),abs(ds.transform.e)]}}
        out["acquisitions"].append(row)
    a,b=out["acquisitions"]
    identity_keys=("platform","sat:orbit_state","sat:relative_orbit","sar:instrument_mode",
                   "sar:product_type","sar:polarizations","sar:frequency_band")
    identity={k:a["properties"].get(k)==b["properties"].get(k) and a["properties"].get(k) is not None for k in identity_keys}
    checks={}
    for pol in ("vv","vh"):
        ca,cb=a["assets"][pol]["cog"],b["assets"][pol]["cog"]
        checks[pol]={
            "same_dtype":ca["dtype"]==cb["dtype"],
            "same_nodata":ca["nodata"]==cb["nodata"],
            "same_scale_offset":ca["scale"]==cb["scale"] and ca["offset"]==cb["offset"],
            "same_band_tags":ca["band_tags"]==cb["band_tags"],
            "linear_intensity_tags":ca["band_tags"].get("Scale")=="linear" and ca["band_tags"].get("SARPixelContent")=="intensity",
            "units_present_both":bool(ca["units"]) and bool(cb["units"]) and all(x is not None for x in ca["units"]+cb["units"]),
            "units_equal":ca["units"]==cb["units"]}
    identity_pass=all(identity.values())
    storage_pass=all(x["same_dtype"] and x["same_nodata"] and x["same_scale_offset"] and
        x["same_band_tags"] and x["linear_intensity_tags"] for x in checks.values())
    units_pass=all(x["units_present_both"] and x["units_equal"] for x in checks.values())
    out["comparison"]={"product_identity_checks":identity,"assets":checks,
        "storage_and_tag_consistency_pass":storage_pass,"units_consistency_pass":units_pass}
    out["product_identity_gate"]=bool(identity_pass and storage_pass)
    out["cross_date_radiometric_consistency_gate"]=(
        "METADATA_CONSISTENT_BUT_NOT_INDEPENDENTLY_PROVEN" if out["product_identity_gate"] and units_pass
        else "NOT_PROVEN")
    out["interpretation"]="This audit compares STAC product identity and COG storage metadata only. Even matching metadata does not independently prove cross-date absolute radiometric consistency. No calibration correction, stable-target analysis, hydrological inference, leak classification or GPS generation is performed."
    out["next_required"]="Confirm collection processing baseline and per-pixel RTC normalization/ancillary metadata; assess incidence geometry and stable targets before interpreting temporal backscatter differences."
    with open(OUT,"w",encoding="utf-8") as f: json.dump(out,f,ensure_ascii=False,indent=2)
    print(json.dumps({"product_identity_gate":out["product_identity_gate"],
        "cross_date_radiometric_consistency_gate":out["cross_date_radiometric_consistency_gate"],
        "comparison":out["comparison"],"gps_candidates_enabled":False},ensure_ascii=False))
if __name__=="__main__": main()
