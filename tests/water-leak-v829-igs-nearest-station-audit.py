#!/usr/bin/env python3
"""V8.29.1: read-only nearest IGS station inventory audit for Abobo."""
import json, math, sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

SOURCE_URL = "https://files.igs.org/pub/station/general/IGSNetwork.json"
PILOT = {"name": "Abobo pilot reference centre (screening only)", "latitude": 5.416, "longitude": -4.020}
OUT = Path("v829-igs-nearest-station-audit.json")
TIMEOUT = 60

def distance_km(lat1, lon1, lat2, lon2):
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2-lat1), math.radians(lon2-lon1)
    a = math.sin(dp/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return 2*r*math.asin(math.sqrt(min(1.0, a)))

def main():
    req = Request(SOURCE_URL, headers={"User-Agent":"ADI-Water-Leak-Finder-V8.29-read-only/1.0"})
    try:
        with urlopen(req, timeout=TIMEOUT) as response:
            raw = response.read(20_000_000)
            status = response.status
            final_url = response.geturl()
        catalog = json.loads(raw.decode("utf-8"))
        if not isinstance(catalog, dict) or len(catalog) < 100:
            raise ValueError("Unexpected IGS station catalogue structure or size")
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
        report = {
            "version":"V8.29", "source_url":SOURCE_URL, "source_status":"FAILED",
            "error":type(exc).__name__+": "+str(exc)[:400],
            "pilot":PILOT, "station_count":0, "nearest_stations":[],
            "decision":"IGS_CATALOG_UNAVAILABLE_NO_DISTANCE_AUDIT",
            "safety_invariants":{"gps_candidates_created":False,"source_rasters_modified":False,
              "main_branch_modified":False,"adi_commerce_modified":False,"production_deployment":False}
        }
        OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
        print(json.dumps(report,indent=2,ensure_ascii=False))
        return 2

    rows=[]
    malformed=0
    for code, item in catalog.items():
        try:
            lat=float(item["Latitude"]); lon=float(item["Longitude"])
            if not (-90 <= lat <= 90 and -180 <= lon <= 180): raise ValueError()
            d=distance_km(PILOT["latitude"],PILOT["longitude"],lat,lon)
            rows.append({
                "station_id":code, "country_or_region":item.get("CountryOrRegion"),
                "latitude_deg":lat, "longitude_deg":lon,
                "distance_from_pilot_km":round(d,3),
                "last_data_date":item.get("LastData") or None,
                "receiver":(item.get("Receiver") or {}).get("Name"),
                "antenna":(item.get("Antenna") or {}).get("Name"),
                "coordinate_source":"IGS public station JSON; latitude/longitude rounded in source",
                "xyz_ecef_m":{k:item.get(k) for k in ("X","Y","Z") if k in item}
            })
        except (KeyError, TypeError, ValueError):
            malformed+=1
    rows.sort(key=lambda x:x["distance_from_pilot_km"])
    nearby=[x for x in rows if x["distance_from_pilot_km"] <= 1000]
    local_country=[x for x in rows if x["country_or_region"]=="CIV"]
    report={
      "version":"V8.29","generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "mode":"READ_ONLY_OFFICIAL_IGS_STATION_PROXIMITY_SCREEN",
      "source":{"url":SOURCE_URL,"final_url":final_url,"http_status":status,
        "bytes_read":len(raw),"catalog_records":len(catalog),"records_with_valid_coordinates":len(rows),
        "malformed_or_missing_coordinate_records":malformed},
      "pilot":PILOT,
      "summary":{"nearest_station_id":rows[0]["station_id"] if rows else None,
        "nearest_station_distance_km":rows[0]["distance_from_pilot_km"] if rows else None,
        "stations_within_1000_km":len(nearby),
        "stations_listed_in_Cote_dIvoire":len(local_country),
        "local_abobo_control_point_confirmed":False,
        "independent_absolute_geolocation_accuracy_validated":False,
        "gps_candidates_created":False,
        "decision":"IGS_STATIONS_FOUND_BUT_NEAREST_REFERENCE_IS_REGIONAL_NOT_LOCAL_GROUND_CONTROL"},
      "nearest_stations":rows[:20],
      "cote_divoire_stations":local_country,
      "interpretation":[
        "Distances are great-circle screening distances from an approximate Abobo pilot centre, not survey measurements.",
        "IGS public JSON latitude/longitude fields are rounded; the listed ECEF coordinates and weekly SINEX solutions require separate epoch/frame/uncertainty review.",
        "An IGS continuously operating GNSS tracking station is not automatically a surveyed ground-control point at the radar scene.",
        "The nearest IGS station cannot validate local Sentinel-1 absolute geolocation without suitable independent control, reference-frame and uncertainty evidence.",
        "No IGS station coordinate is converted into a leak candidate or field target."
      ],
      "safety_invariants":{"station_coordinates_imported_into_candidate_layer":False,
        "gps_candidates_created":False,"leak_diagnosis":False,"source_rasters_modified":False,
        "reprojection":False,"resampling":False,"main_branch_modified":False,
        "adi_commerce_modified":False,"production_deployment":False}
    }
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps({"version":"V8.29","http_status":status,
      "catalog_records":len(catalog),"records_with_valid_coordinates":len(rows),
      "nearest_stations":rows[:10],"cote_divoire_stations":local_country,
      "stations_within_1000_km":len(nearby),"gps_candidates_created":False,
      "decision":report["summary"]["decision"]},indent=2,ensure_ascii=False))
    return 0

if __name__=="__main__":
    raise SystemExit(main())
