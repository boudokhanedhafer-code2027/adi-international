# ADI WATER LEAK FINDER — V8.74 Field Map Interface

Isolated interface branch: `water-leak-v874-field-map-interface`.

## Included
- Mobile-first responsive map and candidate list.
- 11 V8.73 candidate locations embedded from the V8.73 GeoJSON export.
- Candidate fiche with provisional coordinates, VV/VH deltas, pixel count and optical sample counts.
- Search and filters, GeoJSON import, JSON observation import, CSV export.
- Explicit status: raster-derived provisional positions, GPS accuracy uncertified, no leak confirmation, no cause assessment, no numeric confidence.

## Open locally
Open `water-leak-finder/interface-v874/index.html` in a modern browser. Internet access is needed for Leaflet and OpenStreetMap tiles. Candidate list and details are available without map tiles.

## Replace/import data
Use **Importer GeoJSON V8.73** to load a new FeatureCollection with Point geometries and candidate properties. JSON observation records may be imported for inspection, but the GeoJSON is required to replace map positions.

## Scientific safeguards
Sentinel-1 VV/VH describes surface radar-backscatter change only. Optical observations are surface context only. Neither identifies buried pipes, valves, metal or a leak. Field verification and independent evidence remain required. No production deployment is configured by this interface workflow.

## Scope
This branch is isolated from `main`, the ADI INTERNATIONAL commerce site and production deployment. No merge or production publication is performed.
