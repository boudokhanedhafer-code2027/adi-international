#!/usr/bin/env python3
"""V8.28 read-only discovery of authoritative geodetic reference sources.

This audit checks public source availability and catalog relevance only. It does
not assert that any station/control mark is located in the Abobo pilot AOI.
Global GNSS stations, distant SAR corner reflectors, DEMs and image tie-points
are not substitutes for local surveyed ground control.
"""
import json
import re
import sys
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from pathlib import Path

OUT = Path("v828-official-geodetic-source-discovery.json")
TIMEOUT = 35

SOURCES = [
    {
        "id": "IGS_NETWORK_STATION_CATALOG",
        "url": "https://igs.org/network-resources/",
        "authority": "International GNSS Service",
        "purpose": "Official global GNSS station metadata and station-list discovery",
        "required_terms": ["station", "JSON", "network.igs.org"],
        "limitations": "A global tracking station is not automatically a local surveyed control point; coordinates, epoch, monument stability, uncertainty and distance to Abobo must be assessed individually."
    },
    {
        "id": "IGS_STATION_MAP",
        "url": "https://network.igs.org/",
        "authority": "International GNSS Service",
        "purpose": "Interactive station metadata and geographic station map",
        "required_terms": ["station", "SINEX"],
        "limitations": "Interactive map availability does not itself provide a validated local control point or independent Sentinel-1 geolocation check."
    },
    {
        "id": "NASA_CDDIS_IGS_FINAL_COORDINATES",
        "url": "https://data.nasa.gov/dataset/global-navigation-satellite-system-gnss-final-combined-station-positions-velocities-no-cov-85007",
        "authority": "NASA CDDIS / IGS",
        "purpose": "Officially described combined GNSS station position and velocity product in SINEX",
        "required_terms": ["station", "SINEX", "CDDIS"],
        "limitations": "Global product metadata is not a list of Abobo-area surveyed marks. Station-level files and reference-frame epoch/covariance must be checked before use."
    },
    {
        "id": "ESA_SENTINEL1_GEOMETRIC_CALIBRATION_REPORT",
        "url": "https://sentiwiki.copernicus.eu/__attachments/1681272/DI-MPC-APR-0715%20-%20Sentinel-1%20Annual%20Performance%20Report%202024%20-%202.1.pdf?inst-v=aa4d6a19-10ba-4d86-8ad9-b06c3f577f80",
        "authority": "European Space Agency / Copernicus Sentinel-1",
        "purpose": "Documented geometric calibration and validation corner-reflector observatories",
        "required_terms": ["corner reflector", "Wettzell", "Yarragadee"],
        "limitations": "The cited calibration sites are not evidence of a reflector near Abobo. Their published coordinates and visibility must not be transferred to the pilot."
    },
    {
        "id": "COTE_IVOIRE_NATIONAL_GEOINFORMATION_AUTHORITY",
        "url": "https://www.un.org/geospatial/en/data/civ",
        "authority": "UN Geospatial directory listing Côte d'Ivoire's BNETD Centre d'Information Géographique et du Numérique",
        "purpose": "Identify the national geospatial authority/contact route for authoritative local geodetic records",
        "required_terms": ["Côte d'Ivoire", "BNETD", "Centre d'Information Géographique"],
        "limitations": "This directory entry is a contact/authority reference, not a downloadable cadastral or geodetic control-point dataset."
    }
]

class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.links = []
    def handle_data(self, data):
        s = re.sub(r"\\s+", " ", data).strip()
        if s:
            self.parts.append(s)
    def handle_starttag(self, tag, attrs):
        if tag.lower() == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)

def fetch(source):
    req = Request(source["url"], headers={"User-Agent": "ADI-Water-Leak-Finder-V8.28-read-only-audit/1.0"})
    try:
        with urlopen(req, timeout=TIMEOUT) as response:
            raw = response.read(8_000_000)
            status = getattr(response, "status", 200)
            content_type = response.headers.get("Content-Type", "")
            final_url = response.geturl()
        if "pdf" in content_type.lower() or source["url"].lower().endswith(".pdf"):
            text = raw.decode("latin-1", errors="ignore")
            # Lightweight binary-text probe only; no PDF coordinate extraction.
        else:
            parser = TextExtractor()
            parser.feed(raw.decode("utf-8", errors="replace"))
            text = " ".join(parser.parts)
        lower = text.lower()
        terms = {term: (term.lower() in lower) for term in source["required_terms"]}
        return {
            **source, "http_status": status, "final_url": final_url,
            "content_type": content_type, "bytes_read": len(raw),
            "required_term_checks": terms,
            "catalog_relevance_probe": "TERMS_FOUND" if any(terms.values()) else "NO_REQUIRED_TERMS_IN_TEXT_PROBE",
            "discovered_links": parser.links[:30] if "parser" in locals() else [],
            "error": None
        }
    except HTTPError as exc:
        return {**source, "http_status": exc.code, "error": "HTTPError: " + str(exc)[:300],
                "required_term_checks": {}, "discovered_links": []}
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        return {**source, "http_status": None, "error": type(exc).__name__ + ": " + str(exc)[:300],
                "required_term_checks": {}, "discovered_links": []}

def main():
    results = [fetch(s) for s in SOURCES]
    reachable = sum(1 for r in results if r.get("http_status") and 200 <= r["http_status"] < 400)
    report = {
        "version": "V8.28",  # isolated source-discovery audit revision
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "READ_ONLY_OFFICIAL_SOURCE_DISCOVERY",
        "pilot": "Abobo, Côte d'Ivoire",
        "sources_checked": results,
        "summary": {
            "sources_checked": len(results),
            "sources_reachable": reachable,
            "local_abobo_control_points_confirmed": 0,
            "local_sentinel1_corner_reflectors_confirmed": 0,
            "station_coordinates_imported": False,
            "absolute_geolocation_accuracy_calculated": False,
            "gps_candidates_created": False,
            "decision": "AUTHORITATIVE_SOURCE_ROUTES_IDENTIFIED_LOCAL_CONTROL_STILL_UNCONFIRMED"
        },
        "interpretation": [
            "IGS provides global GNSS station metadata and SINEX coordinate products; a station must be individually located and assessed.",
            "ESA documents established Sentinel-1 geometric calibration sites, but their existence does not establish a reflector in Abobo.",
            "The BNETD CIGN directory entry identifies a national authority route, not a local point dataset.",
            "No public source-page response alone constitutes field-survey evidence or validates absolute geolocation accuracy."
        ],
        "safety_invariants": {
            "source_rasters_modified": False, "reprojection": False, "resampling": False,
            "gps_candidates_created": False, "leak_diagnosis": False,
            "main_branch_modified": False, "adi_commerce_modified": False,
            "production_deployment": False
        }
    }
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({
        "version": report["version"],
        "sources_checked": len(results),
        "sources_reachable": reachable,
        "source_statuses": [{"id": r["id"], "http_status": r.get("http_status"), "error": r.get("error")} for r in results],
        "local_abobo_control_points_confirmed": 0,
        "gps_candidates_created": False,
        "decision": report["summary"]["decision"],
        "main_branch_modified": False,
        "adi_commerce_modified": False,
        "production_deployment": False
    }, indent=2, ensure_ascii=False))
    return 0 if reachable >= 3 else 2

if __name__ == "__main__":
    raise SystemExit(main())
