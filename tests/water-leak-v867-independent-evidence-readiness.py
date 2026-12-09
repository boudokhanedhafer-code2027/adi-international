#!/usr/bin/env python3
"""V8.67 independent evidence readiness register; does not fabricate observations."""
import csv, json
from datetime import datetime, timezone
from pathlib import Path

INPUT = Path("v866-candidate-confidence.geojson")
OUT_GEO = Path("v867-candidate-independent-evidence.geojson")
OUT_CSV = Path("v867-candidate-independent-evidence.csv")
OUT_JSON = Path("v867-independent-evidence-readiness-qa.json")

SOURCES = [
 {"source_key":"OPTICAL_SENTINEL2","family":"optical_surface_context","purpose":"Inspect visible surface, vegetation and land-cover changes near candidate","status":"NOT_INGESTED","required_fields":["product_id","acquisition_datetime","processing_level","cloud_fraction_or_quality_mask","crs","pixel_size","candidate_coverage","visual_or_spectral_observation"]},
 {"source_key":"OPTICAL_LANDSAT","family":"optical_thermal_surface_context","purpose":"Independent optical/thermal temporal context; thermal signal is not proof of a buried leak","status":"NOT_INGESTED","required_fields":["product_id","acquisition_datetime","collection_and_level","cloud_and_QA_mask","surface_temperature_quality","crs","pixel_size","candidate_coverage"]},
 {"source_key":"SOIL_MOISTURE","family":"soil_moisture","purpose":"Independent soil-moisture context at its native spatial and temporal resolution","status":"NOT_INGESTED","required_fields":["provider","product_id","acquisition_datetime","depth_or_layer","native_resolution","quality_flag","value_and_unit","candidate_coverage"]},
 {"source_key":"RAINFALL_WEATHER","family":"meteorological_confounders","purpose":"Assess rainfall and antecedent wet-weather confounding between acquisitions","status":"NOT_INGESTED","required_fields":["provider","station_or_grid_id","time_window","rainfall_amount_and_unit","quality_flag","spatial_distance_or_coverage"]},
 {"source_key":"UTILITY_AS_BUILT_PLANS","family":"utility_network_records","purpose":"Check authorized network plans for known pipes, valves, ducts and chambers","status":"NOT_INGESTED","required_fields":["document_id","issuer_or_owner","revision_date","coordinate_reference_system","georeferencing_method","coverage","authorization_or_provenance"]},
 {"source_key":"WORKS_AND_TRENCH_HISTORY","family":"historical_interventions","purpose":"Check dated public/owner records for trenches, repairs and buried works","status":"NOT_INGESTED","required_fields":["record_id","issuing_entity","event_date","work_type","mapped_geometry_or_address","source_document","provenance"]},
 {"source_key":"FIELD_OBSERVATION","family":"field_verification","purpose":"Independent observations by qualified field personnel; required before leak confirmation","status":"NOT_INGESTED","required_fields":["inspection_id","observer_or_team_id","inspection_datetime","instrument_or_method","calibration_record_if_applicable","measured_result","georeferenced_position_and_accuracy","photo_or_record_reference"]}
]

def main():
 if not INPUT.exists(): raise RuntimeError("V8.66 candidate GeoJSON missing")
 fc=json.loads(INPUT.read_text(encoding="utf-8"))
 features=fc.get("features",[])
 if not features: raise RuntimeError("No candidate features in V8.66 input")
 ids=[]; out=[]; rows=[]
 for feature in features:
  props=dict(feature.get("properties") or {})
  cid=props.get("id")
  if not isinstance(cid,str) or not cid.startswith("ADI-SUS-"): raise RuntimeError(f"Invalid candidate id: {cid}")
  ids.append(cid)
  register=[]
  for source in SOURCES:
   register.append({**source,"evidence_record_ids":[],"candidate_observation":None,"coverage_status":"NOT_CHECKED","numeric_confidence_contribution":None})
  props.update({
   "evidence_readiness_version":"V8.67",
   "independent_evidence_register":register,
   "independent_evidence_sources_ingested":0,
   "independent_evidence_sources_pending":len(SOURCES),
   "anomaly_detection_confidence_percent":None,
   "anomaly_confidence_status":"NOT_CALCULABLE_INSUFFICIENT_INDEPENDENT_EVIDENCE",
   "cause_confidence_numeric_values_permitted":False,
   "leak_confirmed":False,
   "field_verification_required":True,
   "evidence_readiness_note":"This register defines evidence needed; it does not assert that any source has been downloaded, inspected or matched to this candidate."
  })
  out.append({"type":"Feature","geometry":feature.get("geometry"),"properties":props})
  rows.append({"id":cid,"independent_sources_ingested":0,"independent_sources_pending":len(SOURCES),"optical_sentinel2":"NOT_INGESTED","optical_landsat":"NOT_INGESTED","soil_moisture":"NOT_INGESTED","rainfall_weather":"NOT_INGESTED","utility_as_built_plans":"NOT_INGESTED","works_trench_history":"NOT_INGESTED","field_observation":"NOT_INGESTED","anomaly_confidence_percent":None,"leak_confirmed":False})
 if len(ids)!=len(set(ids)): raise RuntimeError("Duplicate candidate IDs")
 OUT_GEO.write_text(json.dumps({"type":"FeatureCollection","name":"V8.67 independent evidence readiness","features":out},indent=2,ensure_ascii=False),encoding="utf-8")
 with OUT_CSV.open("w",newline="",encoding="utf-8") as f:
  w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
 result={
  "version":"V8.67","generated_at_utc":datetime.now(timezone.utc).isoformat(),"status":"V867_EVIDENCE_READINESS_QA_PASSED",
  "summary":{"candidate_count":len(out),"independent_source_families_registered":len(SOURCES),"independent_source_records_ingested":0,"source_families_pending_per_candidate":len(SOURCES),"numeric_confidence_scores_calculated":0,"leaks_confirmed":0},
  "source_register":SOURCES,
  "qa":{"candidate_ids_unique":True,"candidate_count_preserved":True,"geometries_preserved":True,"coordinates_modified":False,"ranking_modified":False,"no_external_evidence_claimed":True,"no_percentages_fabricated":True,"all_sources_explicitly_not_ingested":True,"main_modified":False,"commerce_modified":False,"production_deployed":False},
  "limitations":["Source registry is a readiness specification, not a completed external-data ingestion.","Soil-moisture products may be too coarse for individual pipes or valves; native resolution and coverage must be reported.","Utility plans and works records require authorized, provenance-checked source documents.","Field verification is still required; remote data cannot confirm a leak."]
 }
 OUT_JSON.write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf-8")
 print(json.dumps(result,indent=2,ensure_ascii=False))

if __name__=="__main__": main()

# Trigger V8.67 isolated evidence-readiness execution.
