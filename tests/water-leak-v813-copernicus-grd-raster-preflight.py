#!/usr/bin/env python3
"""V8.13 Copernicus GRD raster accessibility/metadata preflight.
This deliberately does NOT treat GRD as RTC and never creates GPS candidates.
"""
import json, os, sys, traceback
from datetime import datetime, timezone
import requests
import rasterio
from rasterio.windows import Window

STAC = "https://stac.dataspace.copernicus.eu/v1/search"
BBOX = [-4.10, 5.37, -3.95, 5.50]
SCENES = [
    ("A", "S1C_IW_GRDH_1SDV_20261123T060223_20261123T060248_010460_014E7A_DF4E_COG"),
    ("B", "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_1050_COG"),
]
OUT = "v813-copernicus-grd-raster-preflight.json"
s = requests.Session()
s.headers.update({"User-Agent":"ADI-Water-Leak-Finder-V8.13-preflight/1.0"})

report = {
 "version":"V8.13-copernicus-grd-raster-preflight",
 "created_utc":datetime.now(timezone.utc).isoformat(),
 "area":"Abobo pilot, Abidjan, Côte d’Ivoire",
 "bbox_wgs84":BBOX,
 "execution_status":"INCOMPLETE",
 "stage":"initialization",
 "scenes":[],
 "checks":{
   "catalogue_items_found":False,
   "vv_assets_opened":False,
   "vh_assets_opened":False,
   "raster_metadata_consistent":False,
   "rtc_generated":False,
   "radiometric_calibration_validated":False,
   "coregistration_performed":False,
   "gps_candidates_enabled":False
 },
 "decision":"GRD_PREFLIGHT_INCOMPLETE",
 "limitations":[
  "Sentinel-1 GRD is not RTC.",
  "This test checks access and raster metadata only; it does not perform terrain correction, radiometric calibration, common-grid resampling or co-registration.",
  "No leak diagnosis or GPS candidate is produced."
 ]
}

def main():
    report["stage"]="Copernicus STAC item retrieval"
    found=[]
    for label,item_id in SCENES:
        q={"collections":["sentinel-1-grd"],"ids":[item_id],"bbox":BBOX,"limit":5}
        # The STAC API may not support ids in every deployment; use a bounded search and exact ID match.
        resp=s.post(STAC,json={"collections":["sentinel-1-grd"],"bbox":BBOX,
             "datetime":"2026-11-01T00:00:00Z/2026-12-01T23:59:59Z","limit":100},timeout=90)
        resp.raise_for_status()
        features=resp.json().get("features",[])
        item=next((f for f in features if f.get("id")==item_id),None)
        if item is None:
            # One retry with an item-specific filter if the broad page did not include the item.
            resp=s.post(STAC,json={"collections":["sentinel-1-grd"],"filter":{"op":"=","args":[{"property":"id"},item_id]},"limit":5},timeout=90)
            resp.raise_for_status()
            item=next((f for f in resp.json().get("features",[]) if f.get("id")==item_id),None)
        if item is None:
            raise RuntimeError("STAC item not returned for scene "+label+": "+item_id)
        props=item.get("properties",{})
        assets=item.get("assets",{})
        entry={"label":label,"id":item_id,"datetime":props.get("datetime"),
          "platform":props.get("platform"),"instruments":props.get("instruments"),
          "polarizations":props.get("sar:polarizations"),"mode":props.get("sar:instrument_mode"),
          "orbit_state":props.get("sat:orbit_state"),"relative_orbit":props.get("sat:relative_orbit"),
          "asset_keys":sorted(assets.keys()),"asset_checks":{}}
        for pol in ("vv","vh"):
            asset=assets.get(pol)
            if not asset or not asset.get("href"):
                entry["asset_checks"][pol]={"status":"MISSING"}
                continue
            href=asset["href"]
            check={"href_present":True,"type":asset.get("type"),"roles":asset.get("roles")}
            try:
                with rasterio.Env(AWS_NO_SIGN_REQUEST="YES",AWS_VIRTUAL_HOSTING="FALSE",
                    GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",GDAL_HTTP_MAX_RETRY="2",
                    GDAL_HTTP_RETRY_DELAY="1",CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.tiff"):
                    with rasterio.open(href) as ds:
                        check.update({"status":"OPENED","driver":ds.driver,"crs":str(ds.crs),
                          "width":ds.width,"height":ds.height,"count":ds.count,
                          "dtype":ds.dtypes[0] if ds.count else None,
                          "nodata":ds.nodata,"transform":[ds.transform.a,ds.transform.b,ds.transform.c,
                          ds.transform.d,ds.transform.e,ds.transform.f],
                          "bounds":[ds.bounds.left,ds.bounds.bottom,ds.bounds.right,ds.bounds.top],
                          "units":list(ds.units) if ds.units else None,
                          "band_tags":ds.tags(1)})
                        # Small access probe only; not a scientific comparison or processing step.
                        w=min(64,ds.width); h=min(64,ds.height)
                        if w>0 and h>0:
                            block=ds.read(1,window=Window(0,0,w,h),masked=True)
                            check["sample_read_shape"]=list(block.shape)
                            check["sample_valid_pixels"]=int(block.count())
                if check.get("status")!="OPENED": check["status"]="OPEN_FAILED"
            except Exception as e:
                check.update({"status":"OPEN_FAILED","error":str(e)[:1200]})
            entry["asset_checks"][pol]=check
        found.append(entry)
        report["scenes"].append(entry)
    report["checks"]["catalogue_items_found"]=len(found)==2
    report["checks"]["vv_assets_opened"]=all(x["asset_checks"].get("vv",{}).get("status")=="OPENED" for x in found)
    report["checks"]["vh_assets_opened"]=all(x["asset_checks"].get("vh",{}).get("status")=="OPENED" for x in found)
    # Metadata comparability is descriptive only; no claim of RTC equivalence.
    def geom(x,pol):
        z=x["asset_checks"].get(pol,{})
        return (z.get("crs"),z.get("width"),z.get("height"),z.get("transform"))
    report["checks"]["raster_metadata_consistent"]=(
       all(geom(found[0],p)==geom(found[1],p) for p in ("vv","vh"))
       if len(found)==2 and all(found[i]["asset_checks"].get(p,{}).get("status")=="OPENED"
          for i in range(2) for p in ("vv","vh")) else False)
    report["execution_status"]="COMPLETED"
    report["stage"]="completed"
    report["decision"]="GRD_ASSETS_ACCESSIBLE_REQUIRES_SEPARATE_RTC_PROCESSING" if (
      report["checks"]["catalogue_items_found"] and report["checks"]["vv_assets_opened"]
      and report["checks"]["vh_assets_opened"]) else "GRD_RASTER_ACCESS_BLOCKED"
    return 0

if __name__=="__main__":
    code=1
    try:
        code=main()
    except Exception as exc:
        report["failure_class"]="PROVIDER_OR_NETWORK_UNAVAILABLE" if isinstance(exc,(requests.RequestException, rasterio.errors.RasterioError)) else "PREFLIGHT_ERROR"
        report["error"]=str(exc)[:2000]
        report["traceback"]=traceback.format_exc()[-4000:]
        report["execution_status"]="INCOMPLETE"
        report["decision"]="GRD_PREFLIGHT_INCOMPLETE"
        print("PREFLIGHT ERROR:",exc,file=sys.stderr)
    finally:
        with open(OUT,"w",encoding="utf-8") as f: json.dump(report,f,ensure_ascii=False,indent=2)
        print(json.dumps(report,ensure_ascii=False,indent=2))
    sys.exit(code)
