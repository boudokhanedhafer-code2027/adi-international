#!/usr/bin/env python3
"""V8.13 isolated Copernicus STAC catalogue preflight.

This test discovers Sentinel-1 GRD catalogue metadata only. It does not
download imagery, generate RTC products, perform co-registration, or enable
GPS candidates. GRD is not treated as equivalent to the existing RTC inputs.
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

API = "https://stac.dataspace.copernicus.eu/v1/search"
BBOX = [-4.10, 5.37, -3.95, 5.50]
EXPECTED = [
    {"date": "2026-11-23", "time": "06:02:35Z", "rtc_reference": "S1C_IW_GRDH_1SDV_20261123T060223"},
    {"date": "2026-11-11", "time": "06:02:35Z", "rtc_reference": "S1C_IW_GRDH_1SDV_20261111T060223"},
]
REPORT = Path("v813-copernicus-catalog-preflight.json")


def parse_dt(value):
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def main():
    report = {
        "version": "V8.13-copernicus-stac-catalog-preflight",
        "area": "Abobo pilot, Abidjan, Côte d’Ivoire",
        "provider": "Copernicus Data Space Ecosystem STAC",
        "collection": "sentinel-1-grd",
        "catalogue_only": True,
        "imagery_downloaded": False,
        "rtc_generated": False,
        "coregistration_performed": False,
        "gps_candidates_enabled": False,
        "execution_status": "INCOMPLETE",
        "expected_acquisitions": EXPECTED,
        "results": [],
        "decision": "NO_SCIENTIFIC_CONCLUSION",
    }
    session = requests.Session()
    session.headers.update({"Accept": "application/geo+json", "User-Agent": "ADI-Water-Leak-Finder-V8.13-preflight/1.0"})
    try:
        for expected in EXPECTED:
            start = datetime.fromisoformat(expected["date"]).replace(tzinfo=timezone.utc)
            end = start + timedelta(days=1)
            payload = {
                "collections": ["sentinel-1-grd"],
                "bbox": BBOX,
                "datetime": f"{start.isoformat().replace('+00:00','Z')}/{end.isoformat().replace('+00:00','Z')}",
                "limit": 100,
            }
            response = session.post(API, json=payload, timeout=60)
            response.raise_for_status()
            body = response.json()
            features = body.get("features", [])
            matches = []
            for feature in features:
                props = feature.get("properties", {}) or {}
                dt = parse_dt(props.get("datetime") or feature.get("datetime"))
                platform = str(props.get("platform", "")).lower()
                pols = [str(x).upper() for x in (props.get("sar:polarizations") or [])]
                mode = str(props.get("sar:instrument_mode", "")).upper()
                orbit = str(props.get("sat:orbit_state", "")).lower()
                product_id = (
                    props.get("s1:product_identifier")
                    or props.get("productIdentifier")
                    or feature.get("id")
                )
                if dt and dt.date().isoformat() == expected["date"]:
                    matches.append({
                        "item_id": feature.get("id"),
                        "product_identifier": product_id,
                        "datetime": dt.isoformat(),
                        "platform": platform or None,
                        "polarizations": pols,
                        "instrument_mode": mode or None,
                        "orbit_state": orbit or None,
                        "relative_orbit": props.get("sat:relative_orbit"),
                        "geometry_present": bool(feature.get("geometry")),
                        "assets": sorted((feature.get("assets") or {}).keys()),
                    })
            # Narrow candidate window around the known 06:02 UTC acquisition.
            target = parse_dt(expected["date"] + "T" + expected["time"])
            candidates = []
            for item in matches:
                acquired = parse_dt(item["datetime"])
                if abs((acquired - target).total_seconds()) <= 2 * 3600:
                    candidates.append(item)
            valid = [
                item for item in candidates
                if "1c" in (item["platform"] or "")
                and item["instrument_mode"] == "IW"
                and item["orbit_state"] == "descending"
                and {"VV", "VH"}.issubset(set(item["polarizations"]))
            ]
            report["results"].append({
                "expected": expected,
                "items_returned_for_date": len(matches),
                "time_window_candidates": candidates,
                "metadata_compatible_candidates": valid,
                "catalogue_query_http_status": response.status_code,
            })
        report["execution_status"] = "COMPLETED"
        all_found = all(x["metadata_compatible_candidates"] for x in report["results"])
        report["catalogue_pair_metadata_found"] = all_found
        report["decision"] = (
            "CATALOGUE_PAIR_METADATA_FOUND_GRD_REQUIRES_SEPARATE_RTC_PROCESSING"
            if all_found else
            "EXACT_COMPATIBLE_GRD_PAIR_NOT_CONFIRMED"
        )
        report["note"] = (
            "Catalogue metadata only. A GRD result is not RTC. No pixel data, calibration, "
            "terrain correction, common-grid test, tie-point registration, leak conclusion, "
            "or GPS candidate was produced."
        )
        print("V8.13 COPERNICUS STAC CATALOGUE PREFLIGHT")
        print("EXECUTION_STATUS: COMPLETED")
        print("PAIR_METADATA_FOUND:", str(all_found).lower())
        print("GPS_CANDIDATES_ENABLED: false")
    except Exception as exc:
        report["failure"] = {"type": type(exc).__name__, "message": str(exc)}
        report["decision"] = "CATALOGUE_PREFLIGHT_INCOMPLETE"
        print("CATALOGUE_PREFLIGHT_INCOMPLETE:", json.dumps(report["failure"]))
    finally:
        report["generated_at_utc"] = datetime.now(timezone.utc).isoformat()
        REPORT.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print("REPORT_WRITTEN:", REPORT)
    return 0 if report["execution_status"] == "COMPLETED" else 2


if __name__ == "__main__":
    sys.exit(main())
