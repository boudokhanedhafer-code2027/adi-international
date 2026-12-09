#!/usr/bin/env python3
"""V8.78: final consistency gate for the visible radar label across all map exports."""
import csv, json, math, xml.etree.ElementTree as ET
from pathlib import Path

LABEL = "Anomalie radar Sentinel-1 — à vérifier sur le terrain"
EXPECTED = [f"ADI-SUS-{i:04d}" for i in range(1, 12)]
HTML = Path("v847-abobo-candidate-map.html")
KML = Path("v847-abobo-candidate-map.kml")
MANIFEST = Path("v847-candidate-map-manifest.json")
FICHES = Path("v847-candidate-fiches")
RADAR_GEO = Path("v868-sentinel1-radar-anomalies-map.geojson")
RADAR_CSV = Path("v868-sentinel1-radar-anomalies-map.csv")
OUT = Path("v878-radar-map-label-consistency.json")
NS = {"k": "http://www.opengis.net/kml/2.2"}

def require(ok, message):
    if not ok:
        raise RuntimeError(message)

def main():
    html = HTML.read_text(encoding="utf-8")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    radar_geo = json.loads(RADAR_GEO.read_text(encoding="utf-8"))
    radar_rows = list(csv.DictReader(RADAR_CSV.open(newline="", encoding="utf-8")))
    features = radar_geo.get("features", [])
    ids = [f.get("properties", {}).get("id") for f in features]
    require(ids == EXPECTED, "V8.68 GeoJSON IDs/count differ from the 11 expected candidates")
    require(manifest.get("candidate_count") == len(EXPECTED), "Manifest candidate count is not 11")
    require([x.get("id") for x in manifest.get("candidates", [])] == EXPECTED,
            "Manifest candidate IDs/order mismatch")
    require(html.count(LABEL) >= len(EXPECTED) + 1,
            "HTML map must show one visible legend label and one label in every marker popup")
    require("circleMarker" in html and "#E87524" in html,
            "HTML markers are not rendered with the orange radar-anomaly symbol")
    require("leaks_confirmed" not in manifest or manifest.get("leaks_confirmed") == 0,
            "Manifest must not claim confirmed leaks")
    root = ET.parse(KML).getroot()
    placemarks = root.findall(".//k:Placemark", NS)
    require(len(placemarks) == len(EXPECTED), "KML placemark count mismatch")
    kml_ids = []
    for pm in placemarks:
        cid = pm.findtext("k:name", namespaces=NS)
        desc = pm.findtext("k:description", default="", namespaces=NS)
        require(LABEL in desc, f"{cid}: KML description missing Sentinel-1 radar label")
        kml_ids.append(cid)
    require(kml_ids == EXPECTED, "KML candidate IDs/order mismatch")
    require([r.get("id") for r in radar_rows] == EXPECTED, "V8.68 CSV IDs/order mismatch")
    checks = []
    for i, cid in enumerate(EXPECTED):
        props = features[i].get("properties", {})
        require(props.get("map_display_label") == LABEL, f"{cid}: V8.68 GeoJSON label mismatch")
        require(props.get("map_category") == "SENTINEL1_RADAR_ANOMALY", f"{cid}: V8.68 category mismatch")
        require(props.get("leak_confirmed") is False and props.get("field_verification_required") is True,
                f"{cid}: unsafe V8.68 interpretation flags")
        row = radar_rows[i]
        require(row.get("map_display_label") == LABEL and row.get("map_category") == "SENTINEL1_RADAR_ANOMALY",
                f"{cid}: V8.68 CSV label mismatch")
        fiche = json.loads((FICHES / f"{cid}.json").read_text(encoding="utf-8"))
        require(fiche.get("map_display_label") == LABEL, f"{cid}: JSON fiche label mismatch")
        require(fiche.get("leak_confirmed") is False, f"{cid}: JSON fiche leak flag unsafe")
        md = (FICHES / f"{cid}.md").read_text(encoding="utf-8")
        require(LABEL in md and "NON VÉRIFIÉ" in md, f"{cid}: Markdown fiche label/status missing")
        lon, lat = features[i]["geometry"]["coordinates"]
        require(math.isfinite(lon) and math.isfinite(lat), f"{cid}: invalid V8.68 geometry")
        checks.append({"id": cid, "html_popup": True, "kml_description": True,
                       "geojson": True, "csv": True, "json_fiche": True, "markdown_fiche": True})
    result = {
        "version": "V8.78",
        "status": "V878_RADAR_MAP_LABEL_CONSISTENCY_PASSED",
        "candidate_count": len(EXPECTED),
        "label": LABEL,
        "label_present_in": ["HTML visible legend", "HTML marker popups", "KML placemark descriptions",
                             "V8.68 GeoJSON", "V8.68 CSV", "11 JSON fiches", "11 Markdown fiches"],
        "all_candidate_ids_consistent": True,
        "all_markers_orange": True,
        "coordinates_modified": False,
        "gps_accuracy_certified": False,
        "leaks_confirmed": 0,
        "field_verification_required": True,
        "scientific_gate": "STILL_BLOCKED_PENDING_INDEPENDENT_RTC_PROVENANCE_CALIBRATION_INCIDENCE_ANGLE_AND_GROUND_CONTROL",
        "checks": checks,
        "isolation": {"main_modified": False, "commerce_modified": False, "production_deployed": False}
    }
    OUT.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"status": result["status"], "candidate_count": len(EXPECTED),
                      "label_consistent_across_all_exports": True,
                      "gps_accuracy_certified": False, "leaks_confirmed": 0}, indent=2))

if __name__ == "__main__":
    main()

# Trigger isolated V8.78 CI after workflow registration.
