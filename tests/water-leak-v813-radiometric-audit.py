#!/usr/bin/env python3
"""Audit STAC and COG radiometric product metadata for the selected Tunisia RTC pair."""
import json, requests, rasterio
from datetime import datetime, timezone
STAC="https://planetarycomputer.microsoft.com/api/stac/v1/search"
TOKEN="https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel-1-rtc"
IDS=["S1C_IW_GRDH_1SDV_20261122T051236_20261122T051301_010445_014DFD_rtc",
     "S1C_IW_GRDH_1SDV_20261110T051237_20261110T051302_010270_014827_rtc"]
BBOX=[10.75,35.60,10.83,35.66]
def main():
    q=requests.post(STAC,json={"collections":["sentinel-1-rtc"],"bbox":BBOX,
       "datetime":"2026-11-01T00:00:00Z/2026-12-01T23:59:59Z","limit":100},timeout=90)
    q.raise_for_status()
    byid={x["id"]:x for x in q.json().get("features",[])}
    token=requests.get(TOKEN,timeout=45);token.raise_for_status();sas=token.json()["token"]
    out={"version":"V8.13-radiometric-metadata-audit","area":"Tunisia supplied point 35.629417, 10.787255",
         "collection":"sentinel-1-rtc","acquisitions":[],"product_identity_gate":False,
         "cross_date_radiometric_consistency_gate":"NOT_PROVEN","gps_candidates_enabled":False}
    for item_id in IDS:
        f=byid.get(item_id)
        if not f: raise RuntimeError("STAC item absent: "+item_id)
        row={"id":item_id,"properties":f.get("properties",{}),"assets":{}}
        for pol in ("vv","vh"):
            asset=f.get("assets",{}).get(pol)
            if not asset: raise RuntimeError(item_id+" asset absent: "+pol)
            row["assets"][pol]={"title":asset.get("title"),"type":asset.get("type"),
                "roles":asset.get("roles"),"raster:bands":asset.get("raster:bands"),
                "file:size":asset.get("file:size"),"href_host":asset.get("href","").split("/")[2] if asset.get("href") else None}
            href=asset["href"].split("?",1)[0]
            if ".blob.core.windows.net/" in href: href+="?"+sas
            with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
                with rasterio.open(href) as ds:
                    row["assets"][pol]["cog"]={"driver":ds.driver,"dtype":ds.dtypes[0],
                       "nodata":ds.nodata,"units":list(ds.units) if ds.units else None,
                       "scale":list(ds.scales),"offset":list(ds.offsets),
                       "band_tags":ds.tags(1),"dataset_tags":ds.tags(),
                       "crs":str(ds.crs),"resolution":[abs(ds.transform.a),abs(ds.transform.e)]}
        out["acquisitions"].append(row)
    a,b=out["acquisitions"]
    same_platform=a["properties"].get("platform")==b["properties"].get("platform")
    same_orbit=a["properties"].get("sat:relative_orbit")==b["properties"].get("sat:relative_orbit")
    same_mode=a["properties"].get("sar:instrument_mode")==b["properties"].get("sar:instrument_mode")
    same_product=a["properties"].get("sar:product_type")==b["properties"].get("sar:product_type")
    asset_checks={}
    for pol in ("vv","vh"):
        ca,cb=a["assets"][pol]["cog"],b["assets"][pol]["cog"]
        asset_checks[pol]={
          "same_dtype":ca["dtype"]==cb["dtype"],
          "same_nodata":ca["nodata"]==cb["nodata"],
          "same_scale_offset":ca["scale"]==cb["scale"] and ca["offset"]==cb["offset"],
          "same_processing_tags":ca["band_tags"]==cb["band_tags"],
          "linear_intensity_tags":ca["band_tags"].get("Scale")=="linear" and ca["band_tags"].get("SARPixelContent")=="intensity",
          "units_present":bool(ca["units"]) and bool(cb["units"]) and all(x is not None for x in ca["units"]+cb["units"])}
    out["comparison"]={"same_platform":same_platform,"same_relative_orbit":same_orbit,
       "same_instrument_mode":same_mode,"same_product_type":same_product,
       "same_collection":"sentinel-1-rtc",
       "same_collection_for_both":True,
       "assets":asset_checks}
    out["product_identity_gate"]=bool(same_platform and same_orbit and same_mode and same_product and
        all(x["linear_intensity_tags"] and x["same_dtype"] and x["same_nodata"] and x["same_scale_offset"] and x["same_processing_tags"] for x in asset_checks.values()))
    out["interpretation"]="RTC product identity and storage consistency only. The RTC collection represents calibrated terrain-normalized gamma0 backscatter in linear power according to collection documentation; missing raster units and missing per-pixel processing/normalization metadata in these COGs prevent independent re-derivation or proof of cross-date absolute radiometric consistency from the files alone."
    out["next_required"]="Verify exact Planetary Computer collection processing baseline and any available RTC normalization/layover-shadow ancillary layers; compare stable targets and incidence/geometry before using temporal differences."
    with open("v813-radiometric-audit.json","w",encoding="utf-8") as f:json.dump(out,f,ensure_ascii=False,indent=2)
    print(json.dumps({"product_identity_gate":out["product_identity_gate"],"cross_date_radiometric_consistency_gate":"NOT_PROVEN","comparison":out["comparison"],"interpretation":out["interpretation"]},ensure_ascii=False))
if __name__=="__main__":main()
