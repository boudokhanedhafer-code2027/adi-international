#!/usr/bin/env python3
"""V8.47: create a browsable exploratory map and evidence fiches from V8.45 outputs."""
import csv, json, math, html
from pathlib import Path
from datetime import datetime, timezone

REPORT = Path("v845-abobo-exploratory-change-report.json")
GEOJSON = Path("v845-abobo-exploratory-anomalies.geojson")
CSV = Path("v845-abobo-exploratory-anomalies.csv")
QA = Path("v843-abobo-circular-radiometry-report.json")
OUT = Path("v847-candidate-fiches")
CENTER = (-4.020, 5.416)
RADIUS_M = 1500.0
RADAR_LABEL = "Anomalie radar Sentinel-1 — à vérifier sur le terrain"
RADAR_CATEGORY = "SENTINEL1_RADAR_ANOMALY"

def esc(v):
    return html.escape(str(v))

def main():
    report=json.loads(REPORT.read_text(encoding="utf-8"))
    geo=json.loads(GEOJSON.read_text(encoding="utf-8"))
    qa=json.loads(QA.read_text(encoding="utf-8"))
    with CSV.open(newline="",encoding="utf-8") as f:
        rows=list(csv.DictReader(f))
    candidates=report.get("candidates",[])
    features=geo.get("features",[])
    n=len(candidates)
    if n != report.get("candidate_count") or n != len(features) or n != len(rows):
        raise RuntimeError("V8.47 input candidate counts disagree")
    if n == 0:
        raise RuntimeError("No candidate to map; refusing to create an empty success map")
    pair=qa.get("pair",{})
    scene_a=pair.get("scene_a",{})
    scene_b=pair.get("scene_b",{})
    OUT.mkdir(exist_ok=True)
    placemarks=[]
    markers=[]
    summary=[]
    for i,(c,feat,row) in enumerate(zip(candidates,features,rows),1):
        cid=f"ADI-SUS-{i:04d}"
        if c.get("id") != cid or row.get("id") != cid:
            raise RuntimeError(f"Candidate ID sequence mismatch at {cid}")
        lon,lat=feat["geometry"]["coordinates"]
        if not (math.isfinite(lon) and math.isfinite(lat) and -180<=lon<=180 and -90<=lat<=90):
            raise RuntimeError(f"Invalid WGS84 coordinate for {cid}")
        if abs(float(row["longitude"])-lon)>1e-8 or abs(float(row["latitude"])-lat)>1e-8:
            raise RuntimeError(f"CSV coordinate mismatch for {cid}")
        if c.get("coordinate_status")!="PROVISIONAL_RASTER_DERIVED_NOT_SURVEYED":
            raise RuntimeError(f"Missing provisional coordinate status for {cid}")
        if c.get("leak_confirmed") is not False or c.get("field_verification_required") is not True:
            raise RuntimeError(f"Unsafe interpretation flags for {cid}")
        fiche={
          "id":cid,"status":c["status"],"coordinate_status":c["coordinate_status"],
          "position":{"latitude":lat,"longitude":lon,"crs":"EPSG:4326 / WGS84",
                      "source":"centroid derived from EPSG:32630 raster affine transform",
                      "gps_accuracy_m":None,"surveyed":False},
          "cluster":{"pixel_count":c["pixel_count"],"area_m2_approx":c.get("area_m2_approx"),
                     "bbox_pixel_rc":c.get("bbox_pixel_rc")},
          "sar_change":{"vv_delta_db_median":c.get("vv_delta_db_median"),
                        "vh_delta_db_median":c.get("vh_delta_db_median"),
                        "vv_robust_z_median":c.get("vv_robust_z_median"),
                        "vh_robust_z_median":c.get("vh_robust_z_median")},
          "acquisitions":{"scene_a_id":scene_a.get("id"),"scene_a_datetime":scene_a.get("datetime"),
                          "scene_b_id":scene_b.get("id"),"scene_b_datetime":scene_b.get("datetime"),
                          "platform":pair.get("platform"),"orbit_state":pair.get("orbit_state"),
                          "relative_orbit":pair.get("relative_orbit")},
          "map_display_label":RADAR_LABEL,"map_category":RADAR_CATEGORY,"map_source_label":"Sentinel-1 SAR VV/VH",
          "leak_confirmed":False,"field_verification_required":True,"gps_accuracy_certified":False,
          "interpretation":"Anomalie radar Sentinel-1 : changement exploratoire de rétrodiffusion VV/VH entre deux dates; ne prouve pas une fuite, une conduite, une vanne ou du métal enterré.",
          "field_check":{"required":True,"result":"NOT_CHECKED"},
          "limitations":report.get("limitations",[]),
          "provenance":{"source_report":str(REPORT),"source_geojson":str(GEOJSON),
                        "source_raster":"v845-abobo-exploratory-change.tif"}
        }
        (OUT/f"{cid}.json").write_text(json.dumps(fiche,indent=2),encoding="utf-8")
        md=f"""# {cid}

- **Qualification cartographique :** {RADAR_LABEL} (Sentinel-1 SAR VV/VH)
- **Statut :** {fiche['status']}
- **Position provisoire :** {lat:.7f}, {lon:.7f} (WGS84)
- **Origine :** centroïde calculé depuis la transformation affine du raster EPSG:32630.
- **Précision GPS indépendante :** non certifiée.
- **Taille du groupe :** {c['pixel_count']} pixels (surface approximative {c.get('area_m2_approx',0):.1f} m²).
- **Variation médiane VV :** {c.get('vv_delta_db_median')} dB
- **Variation médiane VH :** {c.get('vh_delta_db_median')} dB
- **Z robuste médian VV / VH :** {c.get('vv_robust_z_median')} / {c.get('vh_robust_z_median')}
- **Acquisition A :** {scene_a.get('id')} — {scene_a.get('datetime')}
- **Acquisition B :** {scene_b.get('id')} — {scene_b.get('datetime')}

## Interprétation et vérification
Zone de changement de rétrodiffusion Sentinel-1 détectée par le filtre exploratoire VV/VH. Ce résultat ne démontre pas une fuite et ne détecte pas directement une conduite, une vanne ou du métal enterré. Vérification de terrain nécessaire.

**État terrain :** NON VÉRIFIÉ.
"""
        (OUT/f"{cid}.md").write_text(md,encoding="utf-8")
        popup=(f"<b>{cid}</b><br><b>{esc(RADAR_LABEL)}</b><br>Source : Sentinel-1 SAR VV/VH<br>"
               f"Pixels: {c['pixel_count']}<br>Position provisoire: {lat:.6f}, {lon:.6f}<br>"
               "Changement de rétrodiffusion radar — fuite non confirmée.<br>Contrôle terrain requis.")
        markers.append({"id":cid,"lat":lat,"lon":lon,"pixels":c["pixel_count"],"popup":popup,"label":RADAR_LABEL,"category":RADAR_CATEGORY})
        placemarks.append(f"""<Placemark><name>{cid}</name><description><![CDATA[{popup}]]></description><Style><IconStyle><color>ff2475e8</color><scale>1.1</scale></IconStyle></Style><Point><coordinates>{lon},{lat},0</coordinates></Point></Placemark>""")
        summary.append({"id":cid,"latitude":lat,"longitude":lon,"pixel_count":c["pixel_count"],
                        "coordinate_status":c["coordinate_status"],"field_check":"NOT_CHECKED"})
    map_html=f"""<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ADI WATER LEAK FINDER — V8.47</title><link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"><style>body{{font:15px Arial,sans-serif;margin:0;color:#18212b}}header{{padding:12px 16px;background:#f1f4f7}}#map{{height:68vh;min-height:420px}}.note{{padding:12px 16px;line-height:1.45}}.legend{{display:inline-flex;align-items:center;gap:8px;padding:8px 11px;margin:8px 0;background:#fff;border:1px solid #cbd5df;border-radius:6px}}.legend-dot{{width:12px;height:12px;border-radius:50%;background:#E87524;display:inline-block}}table{{border-collapse:collapse;width:100%}}td,th{{padding:7px;border-bottom:1px solid #ddd;text-align:left}}a{{color:#1456a0}}</style></head><body><header><h2>ADI WATER LEAK FINDER — Carte des anomalies radar Sentinel-1</h2><div>V8.78 • {n} zones candidates • centre Abobo • rayon 1 500 m</div><div class="legend"><span class="legend-dot"></span><strong>{esc(RADAR_LABEL)}</strong></div></header><div id="map"></div><section class="note"><b>Qualification :</b> chaque marqueur orange représente une <strong>{esc(RADAR_LABEL)}</strong> (VV/VH). Ces marqueurs indiquent des changements de rétrodiffusion radar à examiner. Ils ne prouvent pas une fuite et ne localisent pas directement les conduites ou vannes. Coordonnées provisoires dérivées du raster, précision GPS indépendante non certifiée. Vérification terrain requise.<p>Acquisition A : {esc(scene_a.get('datetime'))}<br>Acquisition B : {esc(scene_b.get('datetime'))}</p><table><thead><tr><th>ID</th><th>Latitude</th><th>Longitude</th><th>Pixels</th><th>Fiche</th></tr></thead><tbody>{''.join(f"<tr><td>{esc(x['id'])}</td><td>{x['latitude']:.7f}</td><td>{x['longitude']:.7f}</td><td>{x['pixel_count']}</td><td><a href='v847-candidate-fiches/{esc(x['id'])}.md'>Ouvrir</a></td></tr>" for x in summary)}</tbody></table></section><script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script><script>const map=L.map('map').setView([{CENTER[1]},{CENTER[0]}],15);L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png',{{maxZoom:19,attribution:'© OpenStreetMap'}}).addTo(map);L.circle([{CENTER[1]},{CENTER[0]}],{{radius:{RADIUS_M},color:'#315b86',fillOpacity:0.03}}).addTo(map);const pts={json.dumps(markers,ensure_ascii=False)};pts.forEach(p=>L.circleMarker([p.lat,p.lon],{{radius:7,color:"#E87524",fillColor:"#E87524",fillOpacity:0.9,weight:2}}).addTo(map).bindPopup(p.popup));if(pts.length)map.fitBounds(L.latLngBounds(pts.map(p=>[p.lat,p.lon])).pad(0.2));</script></body></html>"""
    Path("v847-abobo-candidate-map.html").write_text(map_html,encoding="utf-8")
    kml='<?xml version="1.0" encoding="UTF-8"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document><name>ADI WLF V8.47 — zones exploratoires</name>'+''.join(placemarks)+'</Document></kml>'
    Path("v847-abobo-candidate-map.kml").write_text(kml,encoding="utf-8")
    manifest={"version":"V8.47","generated_at_utc":datetime.now(timezone.utc).isoformat(),
      "candidate_count":n,"center":{"latitude":CENTER[1],"longitude":CENTER[0]},"radius_m":RADIUS_M,
      "acquisitions":{"scene_a":scene_a,"scene_b":scene_b,"platform":pair.get("platform"),
                      "orbit_state":pair.get("orbit_state"),"relative_orbit":pair.get("relative_orbit")},
      "outputs":{"html_map":"v847-abobo-candidate-map.html","kml":"v847-abobo-candidate-map.kml",
                 "geojson":"v845-abobo-exploratory-anomalies.geojson","geotiff":"v845-abobo-exploratory-change.tif",
                 "fiches_directory":str(OUT)},
      "candidates":summary,"all_coordinates_provisional":True,"gps_accuracy_certified":False,
      "leaks_confirmed":0,"field_verification_required":True,
      "integrity":{"source_candidates_reused_without_coordinate_edit":True,"synthetic_or_fabricated_points":False,
                   "main_modified":False,"commerce_modified":False,"production_deployed":False}}
    Path("v847-candidate-map-manifest.json").write_text(json.dumps(manifest,indent=2),encoding="utf-8")
    print(json.dumps({"status":"V847_MAP_AND_FICHES_CREATED","candidate_count":n,
      "html_map":"v847-abobo-candidate-map.html","kml":"v847-abobo-candidate-map.kml",
      "individual_fiches":n,"coordinates_provisional":True,"gps_accuracy_certified":False,
      "leaks_confirmed":0,"field_verification_required":True},indent=2))

if __name__=="__main__": main()

# V8.47 branch-trigger verification commit.
