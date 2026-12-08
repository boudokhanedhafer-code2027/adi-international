#!/usr/bin/env python3
"""V8.13.7 read-only OPERA specification evidence audit.
Re-runs V8.13.6 against the same native rasters, then records what the
official RTC-S1 specification does and does not establish. No source raster
changes, resampling, GPS candidates, or leak diagnosis.
"""
import json
from datetime import datetime, timezone
from pathlib import Path
import importlib.util

BASE = Path("tests/water-leak-v8136-units-calibration-evidence-audit.py")
BASE_REPORT = Path("v8136-units-calibration-evidence-audit.json")
OUT = Path("v8137-opera-spec-evidence-audit.json")

SPEC = {
    "document_title": "Product Specification Document for the OPERA Radiometric Terrain-Corrected SAR Backscatter from Sentinel-1",
    "document_id": "JPL D-108758 Rev B",
    "version": "1.0.3",
    "date": "2024-03-21",
    "url": "https://d2pn8kiwq2w21t.cloudfront.net/documents/ProductSpec_RTC-S1.pdf",
    "sections": {
        "product_overview": "2.2",
        "processing_metadata": "4.5.4",
        "geometric_qa": "4.5.5"
    },
    "official_sources": [
        "https://hyp3-docs.asf.alaska.edu/hyp3-docs/guides/opera_rtc_product_guide/",
        "https://www.jpl.nasa.gov/go/opera/products/rtc-product/"
    ]
}

def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

def main():
    base = load_module(BASE, "v8136_evidence_audit")
    base_code = base.main()
    if not BASE_REPORT.exists():
        raise RuntimeError("V8.13.6 report was not generated")
    prior = json.loads(BASE_REPORT.read_text(encoding="utf-8"))
    products = prior.get("products", [])
    rows = []
    for p in products:
        tags = p.get("calibration_or_radiometric_metadata_entries", [])
        tag_text = " ".join(str(x.get("key", "")) + " " + str(x.get("value", "")) for x in tags).lower()
        gamma0_seen = "gamma0" in tag_text or "gamma_0" in tag_text
        linear_seen = "linear" in tag_text
        qa = p.get("geometric_qa_fields", {})
        qa_finite = all(bool(qa.get(k, {}).get("numeric_finite")) for k in (
            "QA_GEOMETRIC_ACCURACY_BIAS_X",
            "QA_GEOMETRIC_ACCURACY_BIAS_Y",
            "QA_GEOMETRIC_ACCURACY_STDDEV_X",
            "QA_GEOMETRIC_ACCURACY_STDDEV_Y"
        ))
        rows.append({
            "product": p.get("product"),
            "gamma0_convention_seen_in_raster_metadata": gamma0_seen,
            "linear_expression_seen_in_raster_metadata": linear_seen,
            "all_four_provider_geometric_qa_values_finite": qa_finite,
            "driver_unit_present": bool(p.get("raster_driver_unit")),
            "provider_geometric_qa_units_explicit_in_raster": False,
            "independent_calibration_proof": False
        })

    # Product-level statements are sourced from the cited specification/guide.
    # These do not substitute for metadata attached to an individual raster.
    spec_findings = {
        "rtc_s1_product_semantics": {
            "finding": "RTC-S1 imagery represents gamma0 backscatter power; the ASF product guide describes pixel values as gamma0 power.",
            "representation": "linear power values, not dB values as stored",
            "source": SPEC["official_sources"][0],
            "scope": "product specification/guide; not independent calibration validation of these specific raster files"
        },
        "processing_chain": {
            "finding": "The specification describes radiometric calibration and thermal-noise correction before radiometric terrain correction to gamma0.",
            "source": SPEC["url"] + "#page=13",
            "scope": "documented processing design; not independent reprocessing or calibration verification"
        },
        "geometric_qa_fields": {
            "finding": "The four QA fields are estimates of localization-error bias and standard deviation in easting/northing directions.",
            "units": "The cited GeoTIFF QA field descriptions in section 4.5.5 do not state a unit; this audit therefore leaves the units unspecified.",
            "source": SPEC["url"] + "#page=24",
            "scope": "field definitions only; not a ground-control measurement for this Abobo AOI"
        },
        "absolute_accuracy": {
            "finding": "The product specification's QA fields alone do not certify absolute positional accuracy for the exact acquisitions and AOI audited here.",
            "required_evidence": "product-specific validation evidence and/or independent ground-control comparison",
            "source": SPEC["url"] + "#page=24"
        }
    }
    complete = (
        base_code == 0 and len(products) == 8 and len(rows) == 8
        and all(r["gamma0_convention_seen_in_raster_metadata"] for r in rows)
        and all(r["linear_expression_seen_in_raster_metadata"] for r in rows)
        and all(r["all_four_provider_geometric_qa_values_finite"] for r in rows)
    )
    report = {
        "version": "V8.13.7-opera-spec-evidence-audit-1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "READ_ONLY_PRODUCT_SPECIFICATION_CONFORMANCE_AND_EVIDENCE_AUDIT",
        "source_v8136_decision": prior.get("decision"),
        "source_v8136_summary": prior.get("summary", {}),
        "official_specification": SPEC,
        "specification_findings": spec_findings,
        "per_raster_checks": rows,
        "summary": {
            "rasters_checked": len(rows),
            "gamma0_metadata_seen_all": bool(rows) and all(r["gamma0_convention_seen_in_raster_metadata"] for r in rows),
            "linear_expression_metadata_seen_all": bool(rows) and all(r["linear_expression_seen_in_raster_metadata"] for r in rows),
            "provider_qa_values_finite_all": bool(rows) and all(r["all_four_provider_geometric_qa_values_finite"] for r in rows),
            "gamma0_power_representation_documented_by_product_guide": True,
            "qa_geometric_units_explicit_in_spec_section_4_5_5": False,
            "independent_radiometric_calibration_certified": False,
            "absolute_geolocation_accuracy_certified_for_this_aoi": False
        },
        "decision": "SPECIFICATION_EVIDENCE_AUDIT_COMPLETED_REVIEW_REQUIRED" if complete else "SPECIFICATION_EVIDENCE_AUDIT_INCOMPLETE",
        "safety_gates": {
            "source_rasters_modified": False,
            "resampling": "NONE",
            "gps_candidates_enabled": False,
            "leak_diagnosis_enabled": False,
            "production_deployment": False,
            "main_branch_modified": False
        },
        "interpretation": [
            "The product guide identifies the imagery as gamma0 power in linear representation; do not label the stored raster values as dB.",
            "The GeoTIFF driver can omit a unit tag while the product specification still defines the product-level quantity; retain both facts separately.",
            "The four geometric QA fields describe easting/northing localization error estimates, but section 4.5.5 does not specify their units.",
            "A documented processing chain is not an independent calibration certificate for the audited samples.",
            "No field candidate or leak conclusion can be derived from this metadata audit."
        ]
    }
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if complete else 2

if __name__ == "__main__":
    raise SystemExit(main())

# Re-trigger isolated V8.13.7 evidence audit after workflow registration.
