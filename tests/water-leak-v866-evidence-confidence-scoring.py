#!/usr/bin/env python3
"""V8.66 transparent confidence schema. Never fabricate percentages.
Scores remain null unless independent, traceable evidence is supplied.
"""
import csv, json
from datetime import datetime, timezone
from pathlib import Path

IN_GEO = Path("v865-candidate-cause-hypotheses.geojson")
IN_JSON = Path("v865-buried-utility-cause-hypotheses.json")
OUT_GEO = Path("v866-candidate-confidence.geojson")
OUT_CSV = Path("v866-candidate-confidence.csv")
OUT_JSON = Path("v866-confidence-methodology-and-qa.json")

CAUSES = [
    "soil_moisture", "metal_or_valve", "embedded_drainage_channel",
    "pipe_sleeve_or_duct", "inspection_chamber_or_hatch",
    "buried_intervention_or_trench", "water_leak"
]

def main():
    for path in (IN_GEO, IN_JSON):
        if not path.exists():
            raise RuntimeError(f"Required V8.65 input missing: {path}")
    source = json.loads(IN_JSON.read_text(encoding="utf-8"))
    fc = json.loads(IN_GEO.read_text(encoding="utf-8"))
    features = fc.get("features", [])
    expected = source.get("summary", {}).get("candidate_count_output")
    if expected != len(features):
        raise RuntimeError(f"V8.65 count mismatch: expected={expected}, found={len(features)}")

    ids, out_features, rows = [], [], []
    for feature in features:
        props = dict(feature.get("properties") or {})
        cid = props.get("id")
        if not isinstance(cid, str) or not cid.startswith("ADI-SUS-"):
            raise RuntimeError(f"Invalid candidate ID: {cid!r}")
        ids.append(cid)
        geom = feature.get("geometry") or {}
        if geom.get("type") != "Point" or len(geom.get("coordinates", [])) != 2:
            raise RuntimeError(f"Invalid geometry for {cid}")
        hypotheses = props.get("possible_causes") or []
        by_code = {h.get("code"): h for h in hypotheses}
        if not set(CAUSES).issubset(by_code):
            raise RuntimeError(f"Missing cause hypothesis for {cid}")
        enriched_causes = []
        row = {"id": cid, "longitude": geom["coordinates"][0], "latitude": geom["coordinates"][1],
               "anomaly_detection_confidence_percent": None,
               "anomaly_confidence_status": "NOT_CALCULABLE_INSUFFICIENT_VALIDATED_INPUTS",
               "score_type": "EVIDENCE_COMPATIBILITY_NOT_CALIBRATED_PROBABILITY"}
        for code in CAUSES:
            item = dict(by_code[code])
            item.update({
                "confidence_percent": None,
                "confidence_status": "NOT_CALCULABLE_INSUFFICIENT_INDEPENDENT_EVIDENCE",
                "score_type": "EVIDENCE_COMPATIBILITY_NOT_CALIBRATED_PROBABILITY",
                "evidence_source_ids": [],
                "supporting_evidence": [],
                "contradicting_evidence": [],
                "calibration_status": "NOT_CALIBRATED",
                "required_before_numeric_score": [
                    "traceable independent evidence source ID",
                    "candidate-specific measured observation",
                    "documented scoring rubric and weights",
                    "validation against labelled field-verified cases"
                ]
            })
            enriched_causes.append(item)
            row[code + "_confidence_percent"] = None
            row[code + "_confidence_status"] = item["confidence_status"]
        props.update({
            "confidence_model_version": "V8.66",
            "anomaly_detection_confidence_percent": None,
            "anomaly_confidence_status": "NOT_CALCULABLE_INSUFFICIENT_VALIDATED_INPUTS",
            "confidence_score_type": "EVIDENCE_COMPATIBILITY_NOT_CALIBRATED_PROBABILITY",
            "possible_causes": enriched_causes,
            "confidence_interpretation": "A numeric percentage is withheld until independent candidate-specific evidence and validation exist.",
            "leak_confirmed": False,
            "field_verification_required": True
        })
        out_features.append({"type": "Feature", "geometry": feature["geometry"], "properties": props})
        rows.append(row)
    if len(ids) != len(set(ids)):
        raise RuntimeError("Duplicate candidate IDs")
    if len(out_features) != expected:
        raise RuntimeError("Output candidate count mismatch")

    out_fc = {"type": "FeatureCollection", "name": "V8.66 candidate confidence (evidence-gated)", "features": out_features}
    OUT_GEO.write_text(json.dumps(out_fc, indent=2, ensure_ascii=False), encoding="utf-8")
    fields = list(rows[0].keys()) if rows else ["id", "longitude", "latitude"]
    with OUT_CSV.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)

    result = {
        "version": "V8.66",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "V866_CONFIDENCE_SCHEMA_QA_PASSED",
        "summary": {
            "candidate_count": len(out_features),
            "cause_families_per_candidate": len(CAUSES),
            "cause_confidence_values_calculated": 0,
            "cause_confidence_values_withheld": len(out_features) * len(CAUSES),
            "anomaly_detection_confidence_values_calculated": 0,
            "anomaly_detection_confidence_values_withheld": len(out_features),
            "leaks_confirmed": 0
        },
        "methodology": {
            "numeric_scale": "0-100 percent reserved for future evidence-compatibility score",
            "current_numeric_values": "null / Non calculable — données indépendantes insuffisantes",
            "score_type": "EVIDENCE_COMPATIBILITY_NOT_CALIBRATED_PROBABILITY",
            "not_a_probability": True,
            "not_a_leak_probability": True,
            "calibration_status": "NOT_CALIBRATED",
            "rule": "Never convert missing evidence into 0%; never infer a cause from Sentinel-1 VV/VH change alone.",
            "future_numeric_score_gate": [
                "independent traceable source",
                "candidate-specific observation",
                "published weighted rubric with missing-data handling",
                "validation/calibration on labelled field-verified cases",
                "uncertainty and contradictory evidence reported"
            ]
        },
        "qa": {
            "candidate_ids_unique": True,
            "candidate_count_matches_v865": True,
            "all_seven_cause_families_present": True,
            "all_unsubstantiated_percentages_null": True,
            "no_percentages_fabricated": True,
            "geometries_copied_unchanged": True,
            "candidate_order_unchanged": True,
            "candidate_coordinates_modified": False,
            "ranking_modified": False,
            "leaks_confirmed": 0,
            "main_modified": False,
            "commerce_modified": False,
            "production_deployed": False
        },
        "outputs": {"geojson": str(OUT_GEO), "csv": str(OUT_CSV)}
    }
    OUT_JSON.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(result, indent=2, ensure_ascii=False))

if __name__ == "__main__":
    main()

# V8.66 execution trigger: confidence values remain evidence-gated and null when unsupported.
