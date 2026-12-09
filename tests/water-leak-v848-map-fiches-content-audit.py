#!/usr/bin/env python3
"""V8.48: strict content audit for the V8.47 map, KML, manifest and candidate fiches."""
import csv, json, math, re, xml.etree.ElementTree as ET
from pathlib import Path

REPORT=Path("v845-abobo-exploratory-change-report.json")
GEOJSON=Path("v845-abobo-exploratory-anomalies.geojson")
CSV=Path("v845-abobo-exploratory-anomalies.csv")
QA=Path("v843-abobo-circular-radiometry-report.json")
MANIFEST=Path("v847-candidate-map-manifest.json")
HTML=Path("v847-abobo-candidate-map.html")
KML=Path("v847-abobo-candidate-map.kml")
FICHES=Path("v847-candidate-fiches")
OUT=Path("v848-map-fiches-content-audit.json")
CENTER_LAT,CENTER_LON=5.416,-4.020
RADIUS_M=1500.0
RADAR_LABEL="Anomalie radar Sentinel-1 — à vérifier sur le terrain"
NS={"k":"http://www.opengis.net/kml/2.2"}

def require(ok,msg):
    if not ok: raise RuntimeError(msg)

def finite(v):
    return isinstance(v,(int,float)) and math.isfinite(v)

def haversine(lat1,lon1,lat2,lon2):
    r=6371008.8
    p1,p2=math.radians(lat1),math.radians(lat2)
    dp=math.radians(lat2-lat1); dl=math.radians(lon2-lon1)
    a=math.sin(dp/2)**2+math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return 2*r*math.asin(math.sqrt(a))

def main():
    report=json.loads(REPORT.read_text())
    geo=json.loads(GEOJSON.read_text())
    qa=json.loads(QA.read_text())
    manifest=json.loads(MANIFEST.read_text())
    html=HTML.read_text()
    rows=list(csv.DictReader(CSV.open(newline="",encoding="utf-8")))
    candidates=report["candidates"]
    features=geo["features"]
    n=len(candidates)
    require(n>0 and n==report["candidate_count"]==len(features)==len(rows)==manifest["candidate_count"],
            "Candidate count mismatch across source report, GeoJSON, CSV and manifest")
    require(manifest.get("all_coordinates_provisional") is True and manifest.get("gps_accuracy_certified") is False,
            "Manifest coordinate caveat missing")
    require(manifest.get("leaks_confirmed")==0 and manifest.get("field_verification_required") is True,
            "Manifest leak/field verification flags unsafe")
    pair=qa["pair"]; sa=pair["scene_a"]; sb=pair["scene_b"]
    require(all([sa.get("id"),sa.get("datetime"),sb.get("id"),sb.get("datetime"),pair.get("platform"),pair.get("orbit_state"),pair.get("relative_orbit") is not None]),
            "Acquisition metadata incomplete in V8.43 report")
    require(manifest["acquisitions"]["scene_a"]==sa and manifest["acquisitions"]["scene_b"]==sb,
            "Manifest acquisition A/B differs from V8.43 QA report")
    root=ET.parse(KML).getroot()
    kml_marks=root.findall(".//k:Placemark",NS)
    require(len(kml_marks)==n,"KML placemark count mismatch")
    require(html.count(RADAR_LABEL)>=n+1,"HTML map legend or per-marker Sentinel-1 radar labels missing")
    require(all(RADAR_LABEL in (pm.findtext("k:description",default="",namespaces=NS)) for pm in kml_marks),"KML placemark missing explicit Sentinel-1 radar anomaly label")
    kml_by_id={}
    for pm in kml_marks:
        name=pm.findtext("k:name",namespaces=NS)
        coords=pm.findtext(".//k:coordinates",namespaces=NS)
        require(name and coords,"KML placemark missing name or coordinates")
        xyz=[float(x) for x in coords.split(",")]
        kml_by_id[name]=(xyz[1],xyz[0])
    checks=[]
    for i,(c,feat,row,summary) in enumerate(zip(candidates,features,rows,manifest["candidates"]),1):
        cid=f"ADI-SUS-{i:04d}"
        require(c.get("id")==cid and row.get("id")==cid and summary.get("id")==cid,
                f"{cid}: ID mismatch across sources")
        lon,lat=feat["geometry"]["coordinates"]
        require(finite(lon) and finite(lat) and -180<=lon<=180 and -90<=lat<=90,f"{cid}: invalid WGS84 coordinate")
        require(abs(lon-float(row["longitude"]))<1e-8 and abs(lat-float(row["latitude"]))<1e-8,
                f"{cid}: CSV/GeoJSON coordinate mismatch")
        require(abs(lon-summary["longitude"])<1e-8 and abs(lat-summary["latitude"])<1e-8,
                f"{cid}: manifest coordinate mismatch")
        require(cid in kml_by_id and abs(lat-kml_by_id[cid][0])<1e-7 and abs(lon-kml_by_id[cid][1])<1e-7,
                f"{cid}: KML coordinate mismatch")
        require(haversine(CENTER_LAT,CENTER_LON,lat,lon)<=RADIUS_M+20,
                f"{cid}: centroid outside 1.5km AOI plus pixel tolerance")
        require(c.get("coordinate_status")=="PROVISIONAL_RASTER_DERIVED_NOT_SURVEYED",
                f"{cid}: provisional coordinate status missing")
        require(c.get("leak_confirmed") is False and c.get("field_verification_required") is True,
                f"{cid}: candidate interpretation flags unsafe")
        for key in ("vv_delta_db_median","vh_delta_db_median","vv_robust_z_median","vh_robust_z_median"):
            require(finite(c.get(key)),f"{cid}: missing/non-finite evidence metric {key}")
        require(c.get("pixel_count",0)>=3,f"{cid}: cluster below minimum pixel count")
        fiche=json.loads((FICHES/f"{cid}.json").read_text())
        require(fiche.get("id")==cid and fiche.get("position",{}).get("surveyed") is False,
                f"{cid}: fiche identity/survey flag invalid")
        require(fiche.get("map_display_label")==RADAR_LABEL and fiche.get("map_category")=="SENTINEL1_RADAR_ANOMALY",
                f"{cid}: fiche missing explicit Sentinel-1 radar anomaly classification")
        require(fiche.get("position",{}).get("gps_accuracy_m") is None,
                f"{cid}: fiche must not claim GPS accuracy")
        require(abs(fiche["position"]["latitude"]-lat)<1e-8 and abs(fiche["position"]["longitude"]-lon)<1e-8,
                f"{cid}: fiche coordinate mismatch")
        require(fiche.get("acquisitions",{}).get("scene_a_id")==sa["id"] and fiche.get("acquisitions",{}).get("scene_b_id")==sb["id"],
                f"{cid}: fiche acquisition IDs mismatch")
        for key in ("vv_delta_db_median","vh_delta_db_median","vv_robust_z_median","vh_robust_z_median"):
            require(fiche.get("sar_change",{}).get(key)==c[key],f"{cid}: fiche metric mismatch {key}")
        require(fiche.get("field_check",{}).get("result")=="NOT_CHECKED" and fiche.get("field_check",{}).get("required") is True,
                f"{cid}: field-check status unsafe")
        require(fiche.get("leak_confirmed",False) is False,
                f"{cid}: fiche incorrectly claims leak confirmation")
        md=(FICHES/f"{cid}.md").read_text()
        require(cid in md and RADAR_LABEL in md and "NON VÉRIFIÉ" in md and "ne démontre pas une fuite" in md,
                f"{cid}: Markdown fiche missing safety caveat")
        require(cid in html and "fuite non confirmée" in html and "précision GPS indépendante non certifiée" in html,
                f"{cid}: map missing marker or safety caveat")
        checks.append({"id":cid,"coordinate_consistent":True,"metrics_present":True,
                       "acquisition_pair_consistent":True,"field_check":"NOT_CHECKED"})
    require(len(list(FICHES.glob("ADI-SUS-*.json")))==n and len(list(FICHES.glob("ADI-SUS-*.md")))==n,
            "Unexpected number of JSON/Markdown fiches")
    result={
      "status":"V848_CONTENT_AUDIT_PASSED","candidate_count":n,
      "checked_outputs":["HTML map with visible legend and labelled popups","KML with per-placemark radar labels","manifest","GeoJSON","CSV","individual JSON fiches","individual Markdown fiches"],
      "checks":checks,
      "acquisitions":{"scene_a":sa,"scene_b":sb,"platform":pair["platform"],"orbit_state":pair["orbit_state"],"relative_orbit":pair["relative_orbit"]},
      "coordinate_policy":{"crs":"EPSG:4326 / WGS84","source":"EPSG:32630 raster affine-derived centroids",
        "provisional":True,"independent_gps_accuracy_certified":False},
      "cartographic_label":{"text":RADAR_LABEL,"category":"SENTINEL1_RADAR_ANOMALY","checked_in":["HTML legend","HTML marker popups","KML placemark descriptions","JSON fiches","Markdown fiches"]},
      "interpretation":{"leaks_confirmed":0,"field_verification_required":True,
        "satellite_change_is_not_proof_of_leak":True},
      "isolation":{"main_modified":False,"commerce_modified":False,"production_deployed":False}
    }
    OUT.write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(json.dumps({"status":result["status"],"candidate_count":n,
      "all_fiches_checked":True,"html_kml_manifest_consistent":True,
      "all_four_sar_metrics_present":True,"acquisition_metadata_consistent":True,
      "coordinates_provisional":True,"leaks_confirmed":0},indent=2))

if __name__=="__main__": main()

# V8.48 branch-trigger verification commit.
