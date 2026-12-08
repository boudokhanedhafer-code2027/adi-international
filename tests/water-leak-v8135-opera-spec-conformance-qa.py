#!/usr/bin/env python3
"""V8.13.5 read-only OPERA RTC-S1 specification-conformance QA.
Audits provider QA metadata against NASA/JPL product-spec descriptions.
No source modification, resampling, GPS candidate generation, or leak diagnosis.
"""
import importlib.util, json, math
from datetime import datetime, timezone
from pathlib import Path

BASE=Path("tests/water-leak-v8134-radiometric-geometric-audit.py")
OUT=Path("v8135-opera-spec-conformance-qa.json")
SPEC_URL="https://d2pn8kiwq2w21t.cloudfront.net/documents/ProductSpec_RTC-S1.pdf"
SPEC_VERSION="JPL D-108758 Rev B, Version 1.0.3, 2024-03-21"
QA_FIELDS={
 "QA_GEOMETRIC_ACCURACY_BIAS_X":"Estimated localization-error bias in easting direction",
 "QA_GEOMETRIC_ACCURACY_BIAS_Y":"Estimated localization-error bias in northing direction",
 "QA_GEOMETRIC_ACCURACY_STDDEV_X":"Estimated localization-error standard deviation in easting direction",
 "QA_GEOMETRIC_ACCURACY_STDDEV_Y":"Estimated localization-error standard deviation in northing direction",
}
def load_base():
    spec=importlib.util.spec_from_file_location("v8134_audit",BASE)
    mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod
def flatten(obj,out=None):
    out={} if out is None else out
    if isinstance(obj,dict):
        for k,v in obj.items():
            if isinstance(v,dict): flatten(v,out)
            else: out[str(k).upper()]=v
    return out
def main():
    base=load_base()
    code=base.main()
    # V8.13.4 main() populates its module-level report; it only writes the JSON
    # file in its own __main__ entry point. Reuse that in-memory report here.
    prior=getattr(base,"report",{})
    products=prior.get("products",[])
    audited=[]
    for p in products:
        flat=flatten(p.get("provider_geometric_accuracy_metadata_evidence",{}))
        fields={}
        for key,description in QA_FIELDS.items():
            raw=flat.get(key)
            try: value=float(raw)
            except (TypeError,ValueError): value=None
            fields[key]={"value":raw,"numeric_finite":value is not None and math.isfinite(value),
                         "official_description":description}
        radiometric=flatten(p.get("radiometric_metadata_evidence",{}))
        out_norm=str(radiometric.get("PROCESSING_INFORMATION_OUTPUT_BACKSCATTER_NORMALIZATION_CONVENTION","")).lower()
        out_expr=str(radiometric.get("PROCESSING_INFORMATION_OUTPUT_BACKSCATTER_EXPRESSION_CONVENTION","")).lower()
        gamma_ok="gamma" in out_norm and "0" in out_norm
        linear_ok="linear" in out_expr
        audited.append({
          "burst_id":p.get("provider_product_name"),"acquisition_time":p.get("acquisition_time"),
          "polarization":p.get("polarization"),"geometric_qa_fields":fields,
          "geometric_qa_all_numeric_finite":all(x["numeric_finite"] for x in fields.values()),
          "geometric_qa_units":"NOT_SPECIFIED_IN_PRODUCT_SPECIFICATION_OR_RASTER_TAGS; DO_NOT_INFER",
          "radiometric_metadata":{"output_normalization_convention":radiometric.get("PROCESSING_INFORMATION_OUTPUT_BACKSCATTER_NORMALIZATION_CONVENTION"),
             "output_expression_convention":radiometric.get("PROCESSING_INFORMATION_OUTPUT_BACKSCATTER_EXPRESSION_CONVENTION"),
             "gamma0_documentation_matches":gamma_ok,"linear_expression_documented":linear_ok,
             "raster_driver_unit":p.get("raster",{}).get("unit")},
          "georeferencing_metadata_pass":p.get("georeferencing_metadata_pass",False)
        })
    all_qa=bool(audited) and all(x["geometric_qa_all_numeric_finite"] for x in audited)
    all_geo=bool(audited) and all(x["georeferencing_metadata_pass"] for x in audited)
    gamma=bool(audited) and all(x["radiometric_metadata"]["gamma0_documentation_matches"] for x in audited)
    linear=bool(audited) and all(x["radiometric_metadata"]["linear_expression_documented"] for x in audited)
    complete=(code==0 and len(audited)==8 and all_qa and all_geo and gamma and linear)
    report={
      "version":"V8.13.5-OPERA-spec-conformance-qa-1.0",
      "generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "mode":"READ_ONLY_PROVIDER_METADATA_AND_OFFICIAL_SPEC_CONFORMANCE",
      "source_specification":{"title":"OPERA RTC-S1 Product Specification Document",
        "version":SPEC_VERSION,"url":SPEC_URL,
        "relevant_sections":["4.5.5 / Table 4-5: geometric QA field definitions",
          "2.2: RTC-S1 gamma0 normalization","4.5.4: output normalization and expression metadata"]},
      "source_rasters_modified":False,"resampling":"NONE","gps_candidates_enabled":False,
      "leak_diagnosis_enabled":False,"independent_radiometric_calibration_certified":False,
      "absolute_geolocation_accuracy_certified":False,
      "summary":{"rasters_audited":len(audited),"all_four_geometric_qa_fields_numeric_finite":all_qa,
        "georeferencing_metadata_pass_all":all_geo,"gamma0_metadata_matches_spec":gamma,
        "linear_backscatter_expression_documented":linear,
        "geometric_qa_units_established":False,
        "radiometric_driver_unit_documented_all":bool(audited) and all(x["radiometric_metadata"]["raster_driver_unit"] for x in audited)},
      "products":audited,
      "interpretation":{
        "geometric_qa_fields":"The official specification defines the four fields as easting/northing localization-error bias and standard deviation. It does not state their units in Table 4-5; this report deliberately does not infer metres or convert values.",
        "gamma0":"The product specification states RTC-S1 imagery is normalized to gamma0. Product-specific metadata is checked against that documented convention.",
        "linear_values":"The product-specific output expression metadata is recorded and checked for a linear expression. A missing GeoTIFF unit tag remains missing; no extra unit is invented.",
        "limits":"Provider QA metadata and product documentation are not an independent ground-control assessment of each image. No leak, pipe, valve, or buried-metal inference is supported."
      },
      "decision":"SPEC_CONFORMANCE_METADATA_AUDIT_COMPLETED_REVIEW_REQUIRED" if complete else "SPEC_CONFORMANCE_AUDIT_INCOMPLETE_OR_REVIEW_REQUIRED",
      "limitations":["QA field units are not specified by the cited Table 4-5 and are not inferred.",
        "A product specification and provider metadata do not replace independent calibration/validation.",
        "No resampling, source modification, GPS candidates, leak classification, or field diagnosis."]
    }
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps(report,indent=2,ensure_ascii=False))
    return 0 if complete else 2
if __name__=="__main__":
    raise SystemExit(main())

# V8.13.5 push trigger: execute isolated specification-conformance audit.
