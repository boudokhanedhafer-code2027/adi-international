#!/usr/bin/env python3
"""V8.65 evidence-gated hypotheses for buried/encased utilities.
Read-only with respect to V8.45 candidates: copies their geometries unchanged.
SAR change alone cannot identify moisture, metal, valves, ducts, channels or leaks.
"""
import csv, json
from datetime import datetime, timezone
from pathlib import Path

GEO = Path("v845-abobo-exploratory-anomalies.geojson")
REPORT = Path("v845-abobo-exploratory-change-report.json")
OUT_JSON = Path("v865-buried-utility-cause-hypotheses.json")
OUT_GEO = Path("v865-candidate-cause-hypotheses.geojson")
OUT_CSV = Path("v865-candidate-cause-hypotheses.csv")

HYPOTHESES = [
    ("soil_moisture", "Humidité anormale du sol", "NOT_ASSESSED",
     "Sentinel-1 change is non-specific; needs independent moisture/precipitation or field evidence."),
    ("metal_or_valve", "Objet métallique ou vanne enterrée", "NOT_ASSESSED",
     "Satellite SAR does not identify metal type or a buried valve; requires plans and suitable field instrument."),
    ("embedded_drainage_channel", "Caniveau encastré ou couvert", "NOT_ASSESSED",
     "Requires visible imagery, drainage plans, records or field inspection."),
    ("pipe_sleeve_or_duct", "Fourreau, gaine ou tutelle de conduite", "NOT_ASSESSED",
     "Requires utility plans, as-built documents, construction records or field verification."),
    ("inspection_chamber_or_hatch", "Regard, trappe de visite ou chambre de vanne", "NOT_ASSESSED",
     "Only visible imagery or authoritative asset records can support this hypothesis."),
    ("buried_intervention_or_trench", "Ancienne intervention ou tranchée rebouchée", "NOT_ASSESSED",
     "Requires historical imagery, works/repair records or field inspection."),
    ("water_leak", "Fuite d'eau", "NOT_CONFIRMED",
     "No satellite-only diagnosis; professional field verification and network/operator evidence required.")
]

def main():
    for p in (GEO, REPORT):
        if not p.exists():
            raise RuntimeError(f"Required V8.45 input missing: {p}")
    fc = json.loads(GEO.read_text(encoding="utf-8"))
    src_report = json.loads(REPORT.read_text(encoding="utf-8"))
    features = fc.get("features", [])
    expected = src_report.get("candidate_count")
    ids = []
    enriched = []
    rows = []
    for feature in features:
        props = dict(feature.get("properties") or {})
        cid = props.get("id")
        geom = feature.get("geometry") or {}
        if not isinstance(cid, str) or not cid.startswith("ADI-SUS-"):
            raise RuntimeError(f"Invalid candidate identifier: {cid!r}")
        if geom.get("type") != "Point" or not isinstance(geom.get("coordinates"), list) or len(geom["coordinates"]) != 2:
            raise RuntimeError(f"Candidate {cid} has invalid Point geometry")
        lon, lat = geom["coordinates"]
        if not (-180 <= lon <= 180 and -90 <= lat <= 90):
            raise RuntimeError(f"Candidate {cid} coordinates outside WGS84 bounds")
        ids.append(cid)
        # Record only what the upstream workflow actually measured.
        evidence = {
            "observed_signal": "Two-date Sentinel-1 VV/VH backscatter change candidate",
            "vv_delta_db_median": props.get("vv_delta_db_median"),
            "vh_delta_db_median": props.get("vh_delta_db_median"),
            "vv_robust_z_median": props.get("vv_robust_z_median"),
            "vh_robust_z_median": props.get("vh_robust_z_median"),
            "pixel_count": props.get("pixel_count"),
            "source_candidate_status": props.get("status"),
            "independent_optical_visual_review": "NOT_AVAILABLE_IN_THIS_PIPELINE",
            "independent_moisture_product": "NOT_CHECKED",
            "utility_network_plan": "NOT_CHECKED",
            "historical_work_records": "NOT_CHECKED",
            "field_instrument_reading": "NOT_AVAILABLE"
        }
        hypotheses = [
            {"code": code, "label_fr": label, "status": status, "confidence": None,
             "reason": reason, "required_evidence": "Independent source or field verification"}
            for code, label, status, reason in HYPOTHESES
        ]
        new_props = dict(props)
        new_props.update({
            "cause_screen_version": "V8.65",
            "cause_screen_status": "HYPOTHESES_UNASSESSED",
            "observed_evidence": evidence,
            "possible_causes": hypotheses,
            "priority": "NOT_RANKED",
            "leak_confirmed": False,
            "field_verification_required": True,
            "interpretation": "SAR surface-change lead only; no buried asset or leak identified."
        })
        enriched.append({"type": "Feature", "geometry": feature["geometry"], "properties": new_props})
        rows.append({
            "id": cid, "longitude": lon, "latitude": lat,
            "observed_signal": evidence["observed_signal"],
            "soil_moisture": "NOT_ASSESSED", "metal_or_valve": "NOT_ASSESSED",
            "embedded_drainage_channel": "NOT_ASSESSED", "pipe_sleeve_or_duct": "NOT_ASSESSED",
            "inspection_chamber_or_hatch": "NOT_ASSESSED",
            "buried_intervention_or_trench": "NOT_ASSESSED",
            "water_leak": "NOT_CONFIRMED", "priority": "NOT_RANKED",
            "field_verification_required": True
        })
    if expected != len(features):
        raise RuntimeError(f"Candidate count mismatch: report={expected}, GeoJSON={len(features)}")
    if len(ids) != len(set(ids)):
        raise RuntimeError("Duplicate candidate IDs")
    out_fc = {"type": "FeatureCollection", "name": "V8.65 evidence-gated candidate hypotheses",
              "features": enriched}
    OUT_GEO.write_text(json.dumps(out_fc, indent=2, ensure_ascii=False), encoding="utf-8")
    with OUT_CSV.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else
            ["id","longitude","latitude","observed_signal","soil_moisture","metal_or_valve",
             "embedded_drainage_channel","pipe_sleeve_or_duct","inspection_chamber_or_hatch",
             "buried_intervention_or_trench","water_leak","priority","field_verification_required"])
        writer.writeheader()
        writer.writerows(rows)
    result = {
        "version": "V8.65",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "V865_EVIDENCE_GATED_HYPOTHESIS_SCREEN_COMPLETE",
        "summary": {
            "candidate_count_input": len(features), "candidate_count_output": len(enriched),
            "unique_ids": len(set(ids)), "cause_families": len(HYPOTHESES),
            "hypotheses_assessed_from_independent_evidence": 0,
            "hypotheses_left_unassessed_per_candidate": len(HYPOTHESES)-1,
            "leaks_confirmed": 0, "priority_ranked": False
        },
        "cause_families": [{"code": x[0], "label_fr": x[1], "default_status": x[2]} for x in HYPOTHESES],
        "method": "Attach explicit unassessed cause hypotheses to existing SAR leads; preserve geometries and all upstream measurements unchanged.",
        "limitations": [
            "Sentinel-1 VV/VH backscatter change is non-specific and cannot identify buried metal, valve, pipe, duct, encased channel, inspection hatch or leak.",
            "No independent optical visual classification, soil-moisture product, utility plan, works record or field measurement was ingested in this run.",
            "No cause confidence or severity score is fabricated; all unsupported causes remain NOT_ASSESSED.",
            "Coordinates are inherited unchanged from V8.45 provisional raster-derived points, not surveyed GPS positions."
        ],
        "outputs": {"geojson": str(OUT_GEO), "csv": str(OUT_CSV)},
        "integrity": {
            "input_candidate_geometries_copied_unchanged": True,
            "candidate_ids_unchanged": True, "candidate_ranking_modified": False,
            "candidate_coordinates_modified": False, "synthetic_data_used": False,
            "coordinates_fabricated": False, "leaks_confirmed": 0,
            "main_modified": False, "commerce_modified": False, "production_deployed": False
        }
    }
    OUT_JSON.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(result, indent=2, ensure_ascii=False))

if __name__ == "__main__":
    main()
