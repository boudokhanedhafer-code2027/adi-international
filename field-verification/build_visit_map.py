import json, math, html
from pathlib import Path

ROOT = Path("field-verification")
DATA = json.loads((ROOT / "v879-field-dossier.json").read_text(encoding="utf-8"))
OUT = ROOT / "map"
OUT.mkdir(parents=True, exist_ok=True)
CENTER = (5.416, -4.020)
LABEL = "Anomalie radar Sentinel-1 — à vérifier sur le terrain"

def distance(a, b):
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    dlat, dlon = lat2-lat1, lon2-lon1
    h = math.sin(dlat/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin(dlon/2)**2
    return 6371000 * 2 * math.asin(math.sqrt(h))

candidates = DATA["candidates"]
remaining = list(candidates)
current = CENTER
ordered = []
while remaining:
    nxt = min(remaining, key=lambda c: distance(current, (c["coordinate"]["latitude"], c["coordinate"]["longitude"])))
    ordered.append(nxt)
    remaining.remove(nxt)
    current = (nxt["coordinate"]["latitude"], nxt["coordinate"]["longitude"])

features = []
for order, c in enumerate(ordered, 1):
    p = c["coordinate"]
    r = c["radar"]
    features.append({
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [p["longitude"], p["latitude"]]},
        "properties": {
            "id": c["id"], "visit_order": order, "label": LABEL,
            "coordinate_status": p["status"], "gps_certified": False,
            "leak_confirmed": False, "cause_status": "NOT_ASSESSED",
            "scene_a_datetime": r["scene_a_datetime"], "scene_b_datetime": r["scene_b_datetime"],
            "vv_delta_db_median": r["vv_delta_db_median"], "vh_delta_db_median": r["vh_delta_db_median"],
            "pixel_count": r["pixel_count"], "area_m2_approx": r["area_m2_approx"],
            "field_status": "PENDING_FIELD_TEAM"
        }
    })
geo = {"type":"FeatureCollection","name":"ADI WLF V8.80 — points provisoires de visite terrain",
       "metadata":{"visit_order_method":"Nearest-neighbour by straight-line distance from Abobo reference centre; not a road route.",
                   "center_latitude":CENTER[0],"center_longitude":CENTER[1],
                   "coordinate_status":"PROVISIONAL_RASTER_DERIVED_NOT_SURVEYED",
                   "gps_certified":False,"leak_confirmed":False},
       "features":features}
(OUT/"v880-field-visit-points.geojson").write_text(json.dumps(geo,ensure_ascii=False,indent=2),encoding="utf-8")

placemarks=[]
for f in features:
    p=f["properties"]; lon,lat=f["geometry"]["coordinates"]
    desc=f'{LABEL}; ordre indicatif {p["visit_order"]}; position raster provisoire; GPS non certifié; fuite non confirmée; VV Δ {p["vv_delta_db_median"]:.2f} dB; VH Δ {p["vh_delta_db_median"]:.2f} dB.'
    placemarks.append(f'<Placemark><name>{p["visit_order"]:02d} — {p["id"]}</name><description>{html.escape(desc)}</description><Point><coordinates>{lon},{lat},0</coordinates></Point></Placemark>')
kml='<?xml version="1.0" encoding="UTF-8"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document><name>ADI WLF V8.80 — visites terrain</name>'+''.join(placemarks)+'</Document></kml>'
(OUT/"v880-field-visit-points.kml").write_text(kml,encoding="utf-8")

gpx=['<?xml version="1.0" encoding="UTF-8"?>','<gpx version="1.1" creator="ADI WATER LEAK FINDER V8.80" xmlns="http://www.topografix.com/GPX/1/1">']
for f in features:
    p=f["properties"]; lon,lat=f["geometry"]["coordinates"]
    gpx.append(f'<wpt lat="{lat}" lon="{lon}"><name>{p["visit_order"]:02d} {p["id"]}</name><desc>{LABEL}; coordonnées provisoires, GPS non certifié, fuite non confirmée.</desc></wpt>')
gpx.append('</gpx>')
(OUT/"v880-field-visit-waypoints.gpx").write_text(''.join(gpx),encoding="utf-8")

markers=[]
for f in features:
    p=f["properties"]; lon,lat=f["geometry"]["coordinates"]
    markers.append({"id":p["id"],"order":p["visit_order"],"lat":lat,"lon":lon,
                    "vv":p["vv_delta_db_median"],"vh":p["vh_delta_db_median"],
                    "pixels":p["pixel_count"],"area":p["area_m2_approx"]})
js=json.dumps(markers,ensure_ascii=False)
maphtml=f'''<!doctype html>
<html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ADI WATER LEAK FINDER — Carte des visites terrain V8.80</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<style>
body{{font:15px Arial,sans-serif;margin:0;color:#18212b}}header{{padding:12px 16px;background:#f1f4f7}}
#map{{height:62vh;min-height:420px}}.note{{padding:12px 16px;line-height:1.45}}
table{{border-collapse:collapse;width:100%}}td,th{{padding:7px;border-bottom:1px solid #ddd;text-align:left}}
.marker{{background:#E87524;color:#fff;border:2px solid white;border-radius:50%;width:28px;height:28px;
display:flex;align-items:center;justify-content:center;font-weight:bold;box-shadow:0 1px 4px #555}}
.warning{{padding:10px;background:#fff4e5;border-left:4px solid #d97706;margin:8px 0}}
</style></head><body><header><h2>ADI WATER LEAK FINDER — Carte des visites terrain</h2>
<div>V8.80 • 11 points • Abobo • {LABEL}</div>
<div class="warning">Points de repérage provisoires issus du raster : GPS non certifié, aucune fuite confirmée. L'ordre numéroté est une proposition de proximité à vol d'oiseau, pas un itinéraire routier.</div></header>
<div id="map"></div><section class="note"><p><a href="v882-field-team-quicklist.csv" download>Télécharger la liste terrain consolidée (CSV)</a></p><h3>Ordre indicatif des visites</h3>
<table><thead><tr><th>Ordre</th><th>ID</th><th>Latitude</th><th>Longitude</th><th>VV Δ dB</th><th>VH Δ dB</th><th>Statut</th></tr></thead><tbody>
{''.join(f'<tr><td>{m["order"]:02d}</td><td>{m["id"]}</td><td>{m["lat"]:.7f}</td><td>{m["lon"]:.7f}</td><td>{m["vv"]:.2f}</td><td>{m["vh"]:.2f}</td><td>À vérifier</td></tr>' for m in markers)}
</tbody></table><p>Acquisition A : 2026-12-05 06:02 UTC • Acquisition B : 2026-11-23 06:02 UTC.</p>
<p>Fond cartographique OpenStreetMap chargé en ligne. Exporter le GeoJSON, KML ou GPX pour QGIS, QField ou un GPS compatible.</p></section>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script><script>
const pts={js}; const map=L.map('map').setView([{CENTER[0]},{CENTER[1]}],15);
L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png',{{maxZoom:19,attribution:'© OpenStreetMap'}}).addTo(map);
const bounds=[];
pts.forEach(p=>{{const icon=L.divIcon({{className:'',html:'<div class="marker">'+p.order+'</div>',iconSize:[28,28],iconAnchor:[14,14]}});
const popup='<b>'+p.order+'. '+p.id+'</b><br>{LABEL}<br>Lat : '+p.lat.toFixed(7)+'<br>Lon : '+p.lon.toFixed(7)+'<br>VV Δ : '+p.vv.toFixed(2)+' dB<br>VH Δ : '+p.vh.toFixed(2)+' dB<br>GPS non certifié • fuite non confirmée';
L.marker([p.lat,p.lon],{{icon}}).addTo(map).bindPopup(popup);bounds.push([p.lat,p.lon]);}});
L.circle([{CENTER[0]},{CENTER[1]}],{{radius:1500,color:'#315b86',fillOpacity:0.02}}).addTo(map);
if(bounds.length)map.fitBounds(bounds,{{padding:[24,24]}});
</script></body></html>'''
(OUT/"v880-field-visit-map.html").write_text(maphtml,encoding="utf-8")
print(f"Generated {len(features)} mapped points and {len(ordered)} visit sequence entries.")

# V8.82 — one-page field-team quick list (same provisional source points; no new coordinates).
import csv
with (OUT / "v882-field-team-quicklist.csv").open("w", newline="", encoding="utf-8-sig") as handle:
    writer = csv.writer(handle, delimiter=";")
    writer.writerow(["ordre_visite_indicatif", "identifiant", "latitude_provisoire", "longitude_provisoire",
                     "delta_VV_dB", "delta_VH_dB", "nombre_pixels", "surface_approximative_m2",
                     "statut_position", "statut_fuite", "statut_terrain", "qualification"])
    for f in features:
        p = f["properties"]
        lon, lat = f["geometry"]["coordinates"]
        writer.writerow([p["visit_order"], p["id"], f"{lat:.7f}", f"{lon:.7f}",
                         f"{p['vv_delta_db_median']:.3f}", f"{p['vh_delta_db_median']:.3f}",
                         p["pixel_count"], p["area_m2_approx"], "PROVISOIRE_NON_CERTIFIE",
                         "NON_CONFIRMEE", "A_VISITER", LABEL])
