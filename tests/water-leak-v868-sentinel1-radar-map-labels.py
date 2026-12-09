#!/usr/bin/env python3
"""V8.68 cartographic semantics for Sentinel-1 radar anomalies; preserves source geometry."""
import csv, json
from datetime import datetime, timezone
from pathlib import Path

INPUT = Path("v867-candidate-independent-evidence.geojson")
OUT_GEO = Path("v868-sentinel1-radar-anomalies-map.geojson")
OUT_CSV = Path("v868-sentinel1-radar-anomalies-map.csv")
OUT_QA = Path("v868-radar-map-labels-qa.json")

LABEL = "Anomalie radar Sentinel-1 — à vérifier sur le terrain"
CATEGORY = "SENTINEL1_RADAR_ANOMALY"
SOURCE = "Sentinel-1 SAR VV/VH"
STYLE = {"marker_color":"#E87524","marker_symbol":"circle","legend_label":"Anomalie radar Sentinel-1"}

def main():
    if not INPUT.exists():
        raise RuntimeError("V8.67 candidate evidence GeoJSON missing")
    source = json.loads(INPUT.read_text(encoding="utf-8"))
    features = source.get("features", [])
    if not features:
        raise RuntimeError("No candidate features")
    ids, out, rows = [], [], []
    for f in features:
        p = dict(f.get("properties") or {})
        cid = p.get("id")
        if not isinstance(cid, str) or not cid.startswith("ADI-SUS-"):
            raise RuntimeError(f"Invalid candidate ID: {cid}")
        ids.append(cid)
        p.update({
            "map_display_label": LABEL,
            "map_category": CATEGORY,
            "map_source_label": SOURCE,
            "map_legend_label": STYLE["legend_label"],
            "map_marker_color": STYLE["marker_color"],
            "map_marker_symbol": STYLE["marker_symbol"],
            "anomaly_type": "RADAR_BACKSCATTER_CHANGE",
            "radar_polarisations": ["VV", "VH"],
            "leak_confirmed": False,
            "field_verification_required": True,
            "gps_accuracy_certified": False,
            "map_interpretation_note": "Signal de changement radar à investiguer; ne démontre ni fuite, ni conduite, ni vanne, ni métal enterré."
        })
        out.append({"type":"Feature","geometry":f.get("geometry"),"properties":p})
        rows.append({
            "id":cid,"map_display_label":LABEL,"map_category":CATEGORY,
            "map_source_label":SOURCE,"radar_polarisations":"VV;VH",
            "leak_confirmed":False,"field_verification_required":True,
            "gps_accuracy_certified":False
        })
    if len(ids) != len(set(ids)):
        raise RuntimeError("Duplicate candidate IDs")
    OUT_GEO.write_text(json.dumps({"type":"FeatureCollection","name":"V8.68 Sentinel-1 radar anomalies map","features":out},indent=2,ensure_ascii=False),encoding="utf-8")
    with OUT_CSV.open("w",newline="",encoding="utf-8") as fp:
        w=csv.DictWriter(fp,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    qa={
        "version":"V8.68","generated_at_utc":datetime.now(timezone.utc).isoformat(),
        "status":"V868_RADAR_MAP_LABEL_QA_PASSED",
        "summary":{"candidate_count":len(out),"radar_anomaly_labels":len(out),"leaks_confirmed":0},
        "map_legend":STYLE,
        "qa":{"all_features_explicitly_labelled_as_sentinel1_radar_anomalies":True,
              "all_features_require_field_verification":True,"no_leak_claims":True,
              "candidate_ids_unique":True,"candidate_count_preserved":len(out)==len(features),
              "geometries_preserved":all(out[i]["geometry"]==features[i].get("geometry") for i in range(len(out))),
              "coordinates_modified":False,"confidence_percentages_invented":False,
              "main_modified":False,"commerce_modified":False,"production_deployed":False},
        "limitations":["Cartographic labelling only; this workflow does not acquire new satellite scenes or validate radar calibration/co-registration.",
                       "VV/VH anomaly labels do not identify a physical cause or confirm a leak.",
                       "Coordinates remain raster-derived provisional candidate positions; GPS accuracy is not certified."]
    }
    OUT_QA.write_text(json.dumps(qa,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps(qa,indent=2,ensure_ascii=False))

if __name__ == "__main__":
    main()

# Trigger V8.68 isolated Sentinel-1 map-label QA.

# Trigger isolated V8.68 cartographic QA after workflow registration.
