#!/usr/bin/env python3
"""Read-only STAC footprint availability audit for a supplied WGS84 point.
No raster download, physical-feature inference, or candidate GPS creation.
"""
import json
from datetime import datetime, timezone
from urllib.parse import urljoin
import requests

LAT, LON = 35.629417, 10.787255
ROOT = "https://planetarycomputer.microsoft.com/api/stac/v1"
COLLECTIONS = ["sentinel-1-rtc", "sentinel-2-l2a", "landsat-c2-l2"]
OUT = "v813-multisensor-point-35629417-10787255.json"
POINT = {"type": "Point", "coordinates": [LON, LAT]}

def ring_contains(ring, x, y):
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if ((yi > y) != (yj > y)) and (x < (xj-xi)*(y-yi)/(yj-yi+1e-30)+xi):
            inside = not inside
        j = i
    return inside

def contains(geom, x, y):
    if not geom:
        return False
    typ, coords = geom.get("type"), geom.get("coordinates", [])
    if typ == "Polygon":
        return bool(coords) and ring_contains(coords[0], x, y) and not any(
            ring_contains(r, x, y) for r in coords[1:])
    if typ == "MultiPolygon":
        return any(contains({"type": "Polygon", "coordinates": p}, x, y) for p in coords)
    return False

def query_collection(session, collection, date_range):
    payload = {"collections": [collection], "intersects": POINT,
               "datetime": date_range, "limit": 100}
    url, method, body = ROOT + "/search", "POST", payload
    pages, items = 0, []
    while url and pages < 10:
        pages += 1
        if method == "POST":
            response = session.post(url, json=body, timeout=60)
        else:
            response = session.get(url, timeout=60)
        response.raise_for_status()
        page = response.json()
        items.extend(page.get("features", []))
        nxt = next((link for link in page.get("links", []) if link.get("rel") == "next"), None)
        if not nxt:
            url = None
        else:
            url = urljoin(url, nxt["href"])
            method = nxt.get("method", "GET").upper()
            body = nxt.get("body")
    scenes = []
    for item in items:
        if contains(item.get("geometry"), LON, LAT):
            props = item.get("properties", {})
            scenes.append({
                "id": item.get("id"),
                "datetime": props.get("datetime") or props.get("start_datetime"),
                "platform": props.get("platform"),
                "orbit_state": props.get("sat:orbit_state"),
                "relative_orbit": props.get("sat:relative_orbit"),
                "cloud_cover_percent": props.get("eo:cloud_cover"),
                "assets_available": sorted((item.get("assets") or {}).keys())
            })
    scenes.sort(key=lambda x: x.get("datetime") or "", reverse=True)
    return {"collection": collection, "pages_read": pages,
            "items_returned": len(items), "scenes_covering_exact_point": len(scenes),
            "scenes": scenes[:30], "status": "FOOTPRINTS_FOUND" if scenes else "NO_FOOTPRINT_FOUND"}

def main():
    end = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    date_range = "2015-01-01T00:00:00Z/" + end
    session = requests.Session()
    session.headers.update({"Accept": "application/geo+json, application/json",
        "User-Agent": "ADI-Water-Leak-Finder-V8.13-read-only-coverage-audit/1.0"})
    results = []
    for collection in COLLECTIONS:
        try:
            results.append(query_collection(session, collection, date_range))
        except Exception as exc:
            results.append({"collection": collection, "status": "CATALOG_QUERY_ERROR",
                            "error": type(exc).__name__ + ": " + str(exc),
                            "scenes_covering_exact_point": None})
    report = {
        "project": "ADI WATER LEAK FINDER",
        "module": "V8.13 multi-sensor exact-point catalogue coverage",
        "point_wgs84": {"latitude": LAT, "longitude": LON, "crs": "EPSG:4326"},
        "catalogue": ROOT, "date_range_utc": date_range,
        "results": results,
        "interpretation": [
            "This is a catalogue-footprint check only; no raster pixels were downloaded or analyzed.",
            "A scene footprint is not proof of usable pixel coverage or sufficient image quality.",
            "No leak, pipe, valve, drain, or suspect GPS marker is inferred or created.",
            "Sentinel-2 cloud cover is scene metadata, not a point-level cloud assessment.",
            "This Tunisia point is independent of the Abobo pilot."
        ]
    }
    with open(OUT, "w", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
