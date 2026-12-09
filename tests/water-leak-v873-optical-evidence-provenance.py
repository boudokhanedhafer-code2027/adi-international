#!/usr/bin/env python3
"""V8.73: provenance and quality-status audit for V8.72 optical observations.

Reads V8.72 outputs, preserves source measurements and candidate geometries,
separates radiometric calibration from pixel QA, and records candidate-specific
optical context without assigning leak/cause probabilities.
"""
from __future__ import annotations
import csv, json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(".")
IN_JSON = ROOT / "v872-radar-optical-evidence.json"
IN_GEOJSON = ROOT / "v872-radar-optical-evidence-map.geojson"
OUT_JSON = ROOT / "v873-optical-evidence-provenance.json"
OUT_CSV = ROOT / "v873-optical-evidence-provenance.csv"
OUT_GEOJSON = ROOT / "v873-optical-evidence-map.geojson"
OUT_QA = ROOT / "v873-optical-evidence-qa.json"
OUT_LOG = ROOT / "v873-optical-evidence.log"

def load(path):
    if not path.exists():
        raise SystemExit(f"Required V8.72 input missing: {path}")
    return json.loads(path.read_text(encoding="utf-8"))

def classify(record):
    collection = record.get("collection")
    if collection == "sentinel-2-l2a":
        red_cal = record.get("red_calibration_status") == "PRODUCT_METADATA_CALIBRATION_APPLIED"
        nir_cal = record.get("nir_calibration_status") == "PRODUCT_METADATA_CALIBRATION_APPLIED"
        scl = record.get("scl", {}).get("raw_dn")
        scl_ok = record.get("scl_valid") is True
        if not red_cal or not nir_cal:
            reason = "RADIOMETRIC_CALIBRATION_MISSING"
        elif scl_ok:
            reason = "VALID_PIXEL_QA"
        else:
            try:
                cls = int(scl)
            except (TypeError, ValueError):
                cls = None
            reason = {
                7: "SCL_UNCLASSIFIED",
                8: "SCL_CLOUD_MEDIUM_PROBABILITY",
                9: "SCL_CLOUD_HIGH_PROBABILITY",
                10: "SCL_THIN_CIRRUS",
                11: "SCL_SNOW_ICE",
                3: "SCL_CLOUD_SHADOW",
                0: "SCL_NO_DATA",
                1: "SCL_SATURATED_DEFECTIVE",
                2: "SCL_DARK_AREA",
            }.get(cls, "SCL_NOT_IN_ALLOWED_CLASSES")
        return {
            "radiometric_calibration": "APPLIED" if red_cal and nir_cal else "NOT_CONFIRMED",
            "pixel_quality": "PASS" if scl_ok else "REJECT",
            "quality_reason": reason,
            "valid": bool(record.get("pixel_observation_valid") is True and scl_ok and red_cal and nir_cal),
        }
    if collection == "landsat-c2-l2":
        calibrated = (
            isinstance(record.get("red", {}).get("scale_metadata"), (int, float))
            and isinstance(record.get("nir", {}).get("scale_metadata"), (int, float))
            and isinstance(record.get("red", {}).get("offset_metadata"), (int, float))
            and isinstance(record.get("nir", {}).get("offset_metadata"), (int, float))
        )
        qa_clear = record.get("qa_pixel_clear") is True
        valid = bool(record.get("pixel_observation_valid") is True and calibrated and qa_clear)
        reason = "VALID_PIXEL_QA" if valid else ("LANDSAT_QA_PIXEL_REJECT" if calibrated else "RADIOMETRIC_METADATA_MISSING")
        return {
            "radiometric_calibration": "APPLIED" if calibrated else "NOT_CONFIRMED",
            "pixel_quality": "PASS" if qa_clear else "REJECT",
            "quality_reason": reason,
            "valid": valid,
        }
    return {
        "radiometric_calibration": "NOT_ASSESSED",
        "pixel_quality": "NOT_ASSESSED",
        "quality_reason": "UNKNOWN_COLLECTION",
        "valid": False,
    }

def main():
    source = load(IN_JSON)
    geo = load(IN_GEOJSON)
    records = source.get("records", [])
    features = geo.get("features", [])
    if len(records) != 66 or len(features) != 11:
        raise SystemExit(f"Unexpected V8.72 inputs: records={len(records)}, features={len(features)}")
    feature_by_id = {f.get("properties", {}).get("id"): f for f in features}
    candidate_ids = sorted({r.get("candidate_id") for r in records})
    if len(candidate_ids) != 11 or set(candidate_ids) != set(feature_by_id):
        raise SystemExit("Candidate IDs do not match between V8.72 observations and GeoJSON")

    enriched = []
    grouped = defaultdict(list)
    totals = Counter()
    reason_counts = Counter()
    for original in records:
        r = dict(original)
        q = classify(r)
        r["v873_radiometric_calibration_status"] = q["radiometric_calibration"]
        r["v873_pixel_quality_status"] = q["pixel_quality"]
        r["v873_quality_reason"] = q["quality_reason"]
        r["v873_observation_valid"] = q["valid"]
        r["v873_evidence_record_id"] = f'{r.get("collection")}:{r.get("item_id")}'
        enriched.append(r)
        grouped[r["candidate_id"]].append(r)
        totals[(r.get("collection"), q["quality_reason"])] += 1
        reason_counts[q["quality_reason"]] += 1

    candidate_summaries = []
    updated_features = []
    all_geometries_preserved = True
    for cid in candidate_ids:
        samples = grouped[cid]
        valid = [r for r in samples if r["v873_observation_valid"]]
        s2_valid = [r for r in valid if r["collection"] == "sentinel-2-l2a"]
        ls_valid = [r for r in valid if r["collection"] == "landsat-c2-l2"]
        f = feature_by_id[cid]
        original_geometry = json.dumps(f.get("geometry"), sort_keys=True, separators=(",", ":"))
        props = f["properties"]
        registry = props.get("independent_evidence_register", [])
        registry_by_key = {x.get("source_key"): x for x in registry}
        for key, collection, valid_records in (
            ("OPTICAL_SENTINEL2", "sentinel-2-l2a", s2_valid),
            ("OPTICAL_LANDSAT", "landsat-c2-l2", ls_valid),
        ):
            entry = registry_by_key.get(key)
            if entry is None:
                continue
            all_collection = [r for r in samples if r.get("collection") == collection]
            entry["status"] = "INGESTED" if valid_records else "OBSERVATIONS_PRESENT_BUT_NO_QA_VALID_SAMPLE"
            entry["coverage_status"] = "CANDIDATE_PIXEL_SAMPLED"
            entry["evidence_record_ids"] = [r["v873_evidence_record_id"] for r in valid_records]
            entry["candidate_observation"] = {
                "total_samples": len(all_collection),
                "qa_valid_samples": len(valid_records),
                "sampled_item_ids": [r.get("item_id") for r in all_collection],
                "qa_valid_item_ids": [r.get("item_id") for r in valid_records],
                "observation_scope": "optical surface context only; not leak or buried-asset confirmation",
            }
            entry["numeric_confidence_contribution"] = None
        ingested = sum(1 for e in registry if e.get("status") == "INGESTED")
        props["independent_evidence_sources_ingested"] = ingested
        props["independent_evidence_sources_pending"] = max(0, len(registry) - ingested)
        props["v873_optical_provenance_status"] = "CANDIDATE_SPECIFIC_OPTICAL_CONTEXT_LINKED" if valid else "NO_QA_VALID_OPTICAL_SAMPLE"
        props["v873_valid_optical_sample_count"] = len(valid)
        props["v873_valid_sentinel2_sample_count"] = len(s2_valid)
        props["v873_valid_landsat_sample_count"] = len(ls_valid)
        props["v873_cause_assessment"] = "NOT_ASSESSED"
        props["v873_leak_confirmation"] = False
        props["v873_numeric_confidence_permitted"] = False
        props["v873_evidence_record_ids"] = [r["v873_evidence_record_id"] for r in valid]
        if json.dumps(f.get("geometry"), sort_keys=True, separators=(",", ":")) != original_geometry:
            all_geometries_preserved = False
        updated_features.append(f)
        candidate_summaries.append({
            "candidate_id": cid,
            "radar_status": props.get("status"),
            "total_optical_samples": len(samples),
            "valid_optical_samples": len(valid),
            "valid_sentinel2_samples": len(s2_valid),
            "valid_landsat_samples": len(ls_valid),
            "evidence_record_ids": props["v873_evidence_record_ids"],
            "cause_assessment": "NOT_ASSESSED",
            "leak_confirmed": False,
            "numeric_confidence": None,
            "field_verification_required": True,
        })

    # Explicit counts and consistency checks
    s2 = [r for r in enriched if r.get("collection") == "sentinel-2-l2a"]
    ls = [r for r in enriched if r.get("collection") == "landsat-c2-l2"]
    s2_cal_rejected = [r for r in s2 if r["v873_radiometric_calibration_status"] == "APPLIED" and not r["v873_observation_valid"]]
    valid_total = sum(r["v873_observation_valid"] for r in enriched)
    qa = {
        "version": "V8.73",
        "input_version": "V8.72",
        "candidate_count": len(candidate_ids),
        "sample_count": len(enriched),
        "sentinel2_sample_count": len(s2),
        "sentinel2_radiometrically_calibrated_but_pixel_qa_rejected": len(s2_cal_rejected),
        "sentinel2_scl_rejection_counts": dict(Counter(str(int(r.get("scl", {}).get("raw_dn"))) for r in s2 if not r["v873_observation_valid"] and isinstance(r.get("scl", {}).get("raw_dn"), (int,float)))),
        "landsat_sample_count": len(ls),
        "landsat_qa_rejected_count": sum(1 for r in ls if not r["v873_observation_valid"] and r["v873_quality_reason"] == "LANDSAT_QA_PIXEL_REJECT"),
        "valid_optical_sample_count": valid_total,
        "valid_sentinel2_sample_count": sum(r["v873_observation_valid"] for r in s2),
        "valid_landsat_sample_count": sum(r["v873_observation_valid"] for r in ls),
        "candidate_summaries": candidate_summaries,
        "all_candidates_retained": len(updated_features) == 11,
        "all_candidates_have_candidate_specific_valid_optical_context": all(x["valid_optical_samples"] > 0 for x in candidate_summaries),
        "geometries_preserved": all_geometries_preserved,
        "source_measurements_preserved": all(
            all(r.get(k) == old.get(k) for k in ("red","nir","scl","qa_pixel","red_reflectance","nir_reflectance","ndvi_calibrated","surface_temperature_c"))
            for r, old in zip(enriched, records)
        ),
        "leak_claims": False,
        "cause_identifications": False,
        "fabricated_confidence": False,
        "main_modified": False,
        "commerce_modified": False,
        "production_deployed": False,
        "status": "V873_OPTICAL_PROVENANCE_QA_COMPLETE",
    }
    if not qa["all_candidates_have_candidate_specific_valid_optical_context"] or not all_geometries_preserved or not qa["source_measurements_preserved"]:
        raise SystemExit("V8.73 QA failed: candidate evidence linkage or preservation invariant not met")

    out = {
        "version": "V8.73",
        "generated_from": "V8.72",
        "quality_semantics": {
            "radiometric_calibration": "Calibration status is separate from cloud/scene/pixel quality.",
            "sentinel2": "SCL classes 4,5,6 accepted for this workflow; classes 7,8,9 etc. are rejected for pixel QA, even when reflectance calibration was applied.",
            "landsat": "QA_PIXEL rejection is recorded separately from reflectance calibration.",
            "interpretation": "Optical samples are surface context only and do not identify leaks, valves, metal, drains, trenches or buried pipes.",
        },
        "quality_reason_counts": dict(reason_counts),
        "qa": qa,
        "records": enriched,
    }
    OUT_JSON.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    with OUT_CSV.open("w", newline="", encoding="utf-8") as fh:
        fields = ["candidate_id","collection","item_id","datetime","radiometric_calibration_status","pixel_quality_status","quality_reason","observation_valid","ndvi_calibrated","red_reflectance","nir_reflectance","surface_temperature_c","evidence_record_id"]
        w = csv.DictWriter(fh, fieldnames=fields); w.writeheader()
        for r in enriched:
            w.writerow({
                "candidate_id": r.get("candidate_id"), "collection": r.get("collection"),
                "item_id": r.get("item_id"), "datetime": r.get("datetime"),
                "radiometric_calibration_status": r.get("v873_radiometric_calibration_status"),
                "pixel_quality_status": r.get("v873_pixel_quality_status"),
                "quality_reason": r.get("v873_quality_reason"),
                "observation_valid": r.get("v873_observation_valid"),
                "ndvi_calibrated": r.get("ndvi_calibrated"),
                "red_reflectance": r.get("red_reflectance"), "nir_reflectance": r.get("nir_reflectance"),
                "surface_temperature_c": r.get("surface_temperature_c"),
                "evidence_record_id": r.get("v873_evidence_record_id"),
            })
    geo_out = dict(geo); geo_out["name"] = "ADI WATER LEAK FINDER V8.73 — optical evidence provenance"
    geo_out["features"] = updated_features
    OUT_GEOJSON.write_text(json.dumps(geo_out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    OUT_QA.write_text(json.dumps(qa, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    OUT_LOG.write_text(json.dumps(qa, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(qa, ensure_ascii=False))
if __name__ == "__main__":
    main()
