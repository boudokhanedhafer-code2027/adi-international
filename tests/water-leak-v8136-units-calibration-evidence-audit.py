#!/usr/bin/env python3
"""V8.13.6 read-only audit of explicit units and calibration evidence.
Builds on the V8.13.4 raster metadata audit. Does not alter rasters,
resample data, certify calibration, create GPS candidates, or diagnose leaks.
"""
import importlib.util, json, math, re
from datetime import datetime, timezone
from pathlib import Path

BASE=Path("tests/water-leak-v8134-radiometric-geometric-audit.py")
OUT=Path("v8136-units-calibration-evidence-audit.json")
UNIT_KEY=re.compile(r"(^|_)(unit|units|measurement_unit|physical_unit|quantity_unit)(_|$)",re.I)
CAL_KEY=re.compile(r"calibrat|radiometr|noise.correct|beta0|gamma0|sigma0|backscatter",re.I)
QA_KEYS=("QA_GEOMETRIC_ACCURACY_BIAS_X","QA_GEOMETRIC_ACCURACY_BIAS_Y",
         "QA_GEOMETRIC_ACCURACY_STDDEV_X","QA_GEOMETRIC_ACCURACY_STDDEV_Y")

def load_base():
    spec=importlib.util.spec_from_file_location("v8134_audit",BASE)
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

def walk(obj,prefix=""):
    found=[]
    if isinstance(obj,dict):
        for key,value in obj.items():
            path=f"{prefix}.{key}" if prefix else str(key)
            if isinstance(value,(dict,list)):
                found.extend(walk(value,path))
            else:
                found.append((path,str(key),value))
    elif isinstance(obj,list):
        for i,value in enumerate(obj):
            found.extend(walk(value,f"{prefix}[{i}]"))
    return found

def main():
    base=load_base()
    base_code=base.main()
    prior=getattr(base,"report",{})
    products=prior.get("products",[])
    rows=[]
    for p in products:
        raster=p.get("raster",{})
        tags=[]
        for group in ("dataset_tags","band_tags"):
            tags.extend(walk(raster.get(group,{}),group))
        unit_entries=[{"path":path,"key":key,"value":value}
                      for path,key,value in tags if UNIT_KEY.search(key) and value not in (None,"","none","null")]
        calibration_entries=[{"path":path,"key":key,"value":value}
                             for path,key,value in tags if CAL_KEY.search(key)]
        qa=p.get("provider_geometric_accuracy_metadata_evidence",{})
        qa_fields={}
        for key in QA_KEYS:
            value=qa.get(key)
            try: finite=math.isfinite(float(value))
            except (TypeError,ValueError): finite=False
            qa_fields[key]={"value":value,"numeric_finite":finite,
                            "unit_explicitly_documented":False}
        driver_unit=raster.get("unit")
        rows.append({
            "product":p.get("provider_product_name"),
            "acquisition_time":p.get("acquisition_time"),
            "polarization":p.get("polarization"),
            "raster_driver_unit":driver_unit,
            "raster_driver_unit_documented":bool(driver_unit),
            "explicit_unit_metadata_entries":unit_entries,
            "explicit_unit_metadata_found":bool(unit_entries) or bool(driver_unit),
            "calibration_or_radiometric_metadata_entries":calibration_entries,
            "calibration_metadata_present":bool(calibration_entries),
            "independent_calibration_proof_present":False,
            "geometric_qa_fields":qa_fields,
            "geometric_qa_values_all_finite":all(v["numeric_finite"] for v in qa_fields.values()),
            "geometric_qa_units_established":False
        })
    all_units=bool(rows) and all(x["explicit_unit_metadata_found"] for x in rows)
    all_cal_meta=bool(rows) and all(x["calibration_metadata_present"] for x in rows)
    all_qa=bool(rows) and all(x["geometric_qa_values_all_finite"] for x in rows)
    complete=(base_code==0 and len(rows)==8 and all_qa)
    report={
      "version":"V8.13.6-units-calibration-evidence-audit-1.0",
      "generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "mode":"READ_ONLY_METADATA_EVIDENCE_GAP_AUDIT",
      "source_v8134_decision":prior.get("decision"),
      "source_rasters_modified":False,"resampling":"NONE",
      "gps_candidates_enabled":False,"leak_diagnosis_enabled":False,
      "summary":{
        "rasters_audited":len(rows),
        "rasters_with_explicit_unit_metadata":sum(x["explicit_unit_metadata_found"] for x in rows),
        "explicit_unit_metadata_documented_all":all_units,
        "rasters_with_radiometric_or_calibration_metadata":sum(x["calibration_metadata_present"] for x in rows),
        "radiometric_metadata_present_all":all_cal_meta,
        "geometric_qa_values_finite_all":all_qa,
        "geometric_qa_units_established":False,
        "independent_radiometric_calibration_certified":False,
        "absolute_geolocation_accuracy_certified":False
      },
      "products":rows,
      "decision":"EVIDENCE_GAP_INVENTORY_COMPLETED_REVIEW_REQUIRED" if complete else "EVIDENCE_GAP_AUDIT_INCOMPLETE",
      "interpretation":{
        "units":"Only explicit unit tags or raster-driver units are counted. Missing units remain undocumented; no unit is inferred from numeric values or conventions.",
        "calibration":"Presence of provider metadata is not independent proof that calibration is correct. This audit does not recompute or certify calibration.",
        "geometry":"Finite provider QA values are recorded, but their units and absolute field accuracy remain unestablished.",
        "scope":"This is an evidence inventory, not a validation of leaks, pipes, valves, or buried metal."
      },
      "limitations":[
        "A missing unit tag cannot be replaced by an assumed unit.",
        "Gamma0/backscatter metadata does not by itself certify independent radiometric calibration.",
        "Provider geometric QA metadata does not replace independent ground-control validation.",
        "No GPS candidates, leak diagnosis, source edits, or resampling."
      ]
    }
    OUT.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps(report,indent=2,ensure_ascii=False))
    return 0 if complete else 2

if __name__=="__main__":
    raise SystemExit(main())

# Trigger V8.13.6 workflow after workflow definition was committed.
