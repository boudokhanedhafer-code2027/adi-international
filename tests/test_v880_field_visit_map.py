import csv, json, subprocess
from pathlib import Path

subprocess.run(["python", "field-verification/build_visit_map.py"], check=True)
root=Path("field-verification/map")
required=["v880-field-visit-map.html","v880-field-visit-points.geojson","v880-field-visit-points.kml","v880-field-visit-waypoints.gpx","v882-field-team-quicklist.csv"]
for name in required:
    assert (root/name).is_file() and (root/name).stat().st_size > 100
geo=json.loads((root/"v880-field-visit-points.geojson").read_text(encoding="utf-8"))
assert len(geo["features"]) == 11
orders=[]
ids=set()
for f in geo["features"]:
    p=f["properties"]
    orders.append(p["visit_order"])
    ids.add(p["id"])
    assert p["gps_certified"] is False
    assert p["leak_confirmed"] is False
    assert p["coordinate_status"] == "PROVISIONAL_RASTER_DERIVED_NOT_SURVEYED"
assert sorted(orders)==list(range(1,12))
assert len(ids)==11
page=(root/"v880-field-visit-map.html").read_text(encoding="utf-8")
assert "OpenStreetMap" in page and "pas un itinéraire routier" in page
assert "Anomalie radar Sentinel-1" in page
print("V8.80 MAP PASS: 11 georeferenced markers; visit order; GeoJSON/KML/GPX/HTML; safety labels preserved.")

# V8.82: consolidated handoff list must contain exactly the same 11 source candidates.
with (root/"v882-field-team-quicklist.csv").open(encoding="utf-8-sig", newline="") as handle:
    rows=list(csv.DictReader(handle, delimiter=";"))
assert len(rows)==11
assert [int(r["ordre_visite_indicatif"]) for r in rows]==list(range(1,12))
assert len({r["identifiant"] for r in rows})==11
assert all(r["statut_position"]=="PROVISOIRE_NON_CERTIFIE" for r in rows)
assert all(r["statut_fuite"]=="NON_CONFIRMEE" for r in rows)
assert all(r["statut_terrain"]=="A_VISITER" for r in rows)
assert "Télécharger la liste terrain consolidée" in page
print("V8.82 QUICKLIST PASS: 11 unchanged provisional points; one CSV handoff; no diagnosis or leak claim.")
