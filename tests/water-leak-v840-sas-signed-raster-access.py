#!/usr/bin/env python3
"""V8.40: sign Planetary Computer asset URLs before inspecting real Sentinel-1 RTC rasters."""
import json
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
import rasterio

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
SIGN = "https://planetarycomputer.microsoft.com/api/sas/v1/sign"
BBOX = [-4.035, 5.400, -4.005, 5.432]
START = "2026-09-01T00:00:00Z"
END = "2026-12-10T00:00:00Z"

def get_json(url, body=None):
    data = None if body is None else json.dumps(body).encode()
    headers = {"Accept": "application/geo+json, application/json", "User-Agent": "ADI-WLF-V8.40"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = Request(url, data=data, headers=headers)
    with urlopen(req, timeout=90) as response:
        return json.loads(response.read().decode("utf-8"))

def stac_items():
    body = {"collections": ["sentinel-1-rtc"], "bbox": BBOX,
            "datetime": f"{START}/{END}", "limit": 100}
    return get_json(STAC, body).get("features", [])

def sign_asset_href(href):
    # Planetary Computer documents /api/sas/v1/sign?href=<unsigned Azure Blob URL>.
    payload = get_json(SIGN + "?" + urlencode({"href": href}))
    signed = payload.get("href")
    if not signed:
        raise RuntimeError("Signing API response did not contain href")
    return signed, payload.get("msft:expiry")

def safe_error(exc):
    # Never write SAS query parameters/tokens to the evidence artifact.
    msg = str(exc)
    if "?" in msg:
        msg = msg.split("?", 1)[0] + "?[redacted]"
    return f"{type(exc).__name__}: {msg[:500]}"

def inspect_asset(asset):
    raw_href = asset.get("href")
    if not raw_href:
        return {"opened": False, "error": "Missing asset href"}
    try:
        signed_href, expiry = sign_asset_href(raw_href)
    except Exception as exc:
        return {"opened": False, "stage": "sas_signing", "error": safe_error(exc)}
    try:
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                          CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.tiff"):
            with rasterio.open(signed_href) as ds:
                return {"opened": True, "stage": "raster_open",
                        "signing_expiry_utc": expiry,
                        "asset_host": urlsplit(raw_href).netloc,
                        "driver": ds.driver, "width": ds.width, "height": ds.height,
                        "count": ds.count, "crs": str(ds.crs),
                        "transform": list(ds.transform)[:6],
                        "bounds": [ds.bounds.left, ds.bounds.bottom, ds.bounds.right, ds.bounds.top],
                        "resolution": [ds.res[0], ds.res[1]],
                        "nodata": ds.nodata, "dtypes": list(ds.dtypes)}
    except Exception as exc:
        return {"opened": False, "stage": "raster_open", "signing_expiry_utc": expiry,
                "asset_host": urlsplit(raw_href).netloc, "error": safe_error(exc)}

def same_grid(a, b):
    return a.get("opened") and b.get("opened") and all(
        a[k] == b[k] for k in ("width", "height", "crs", "transform"))

def main():
    items = stac_items()
    rows = []
    for item in items:
        p = item.get("properties", {})
        rows.append({"id": item.get("id"), "datetime": p.get("datetime"),
                     "platform": p.get("platform"), "orbit_state": p.get("sat:orbit_state"),
                     "relative_orbit": p.get("sat:relative_orbit"),
                     "assets": item.get("assets", {})})
    groups = {}
    for row in rows:
        key = (row["platform"], row["orbit_state"], row["relative_orbit"])
        if all(key):
            groups.setdefault(key, []).append(row)
    eligible = [(key, sorted(value, key=lambda x: x.get("datetime") or "", reverse=True))
                for key, value in groups.items() if len(value) >= 2]
    eligible.sort(key=lambda pair: pair[1][0].get("datetime") or "", reverse=True)
    report = {"version": "V8.40", "generated_at_utc": datetime.now(timezone.utc).isoformat(),
              "source": "Microsoft Planetary Computer STAC + SAS signing API / Sentinel-1 RTC",
              "pilot_bbox_wgs84": BBOX, "catalog_items": len(rows), "pair": None,
              "raster_validation": {}, "decision": {}}
    if not eligible:
        report["decision"] = {"status": "BLOCKED_NO_COMPATIBLE_SCENE_PAIR",
                              "anomaly_analysis_performed": False, "gps_candidates_created": False}
    else:
        key, pair = eligible[0]
        chosen = pair[:2]
        report["pair"] = {"selection_key": {"platform": key[0], "orbit_state": key[1],
                                             "relative_orbit": key[2]},
                          "scenes": [{"id": row["id"], "datetime": row["datetime"]}
                                     for row in chosen]}
        for scene in chosen:
            report["raster_validation"][scene["id"]] = {}
            for band in ("vv", "vh"):
                asset = scene["assets"].get(band)
                report["raster_validation"][scene["id"]][band] = (
                    inspect_asset(asset) if asset else
                    {"opened": False, "error": "Asset key absent"})
        checks = [report["raster_validation"][scene["id"]] for scene in chosen]
        vv_ok = same_grid(checks[0].get("vv", {}), checks[1].get("vv", {}))
        vh_ok = same_grid(checks[0].get("vh", {}), checks[1].get("vh", {}))
        all_opened = all(checks[i].get(band, {}).get("opened")
                         for i in range(2) for band in ("vv", "vh"))
        report["decision"] = {
            "vv_pair_same_native_grid": bool(vv_ok), "vh_pair_same_native_grid": bool(vh_ok),
            "all_four_assets_opened": bool(all_opened),
            "anomaly_analysis_performed": False, "gps_candidates_created": False,
            "status": "RASTER_GRID_VALIDATION_PASSED_READY_FOR_CALIBRATION_QA"
                      if vv_ok and vh_ok else "STOP_GRID_OR_ASSET_VALIDATION_FAILED",
            "reason": "V8.40 signs each Planetary Computer asset URL before raster access. "
                      "This stage only inspects native raster metadata; it does not resample "
                      "or calculate anomalies."}
    report["integrity"] = {"synthetic_data_used": False, "coordinates_fabricated": False,
                           "leak_confirmed": False, "main_modified": False,
                           "commerce_modified": False, "production_deployed": False}
    with open("v840-sas-raster-access-evidence.json", "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, ensure_ascii=False)
    print(json.dumps({"version": "V8.40", "catalog_items": len(rows),
                      "pair": report["pair"], "decision": report["decision"]}, indent=2))

if __name__ == "__main__":
    main()
