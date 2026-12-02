# ADI WATER LEAK FINDER V8.13 — Surface access-feature prospects

## Purpose
Add a separate inventory layer for visible surface infrastructure that may provide access to water-network assets. This layer is **not** a leak-detection layer and must never be merged into the leak-suspect score.

## Feature classes
- `VALVE_CHAMBER_COVER`: visible cover that may provide access to a valve chamber.
- `INSPECTION_HATCH`: visible inspection/access hatch; contents are unknown until field inspection.
- `MANHOLE_OR_ACCESS_COVER`: circular or rectangular access cover; network type is unknown.
- `RECESSED_DRAIN_CHANNEL`: visible recessed/open channel or channel with a visible grate.
- `DRAIN_GRATE`: visible grate or inlet; do not infer a buried channel route beyond visible evidence.
- `SURFACE_DRAIN_LINE`: visible surface channel/linear drainage feature only.

## Critical sensor limits
- Sentinel-1 RTC at approximately 10 m and Sentinel-2 at 10 m/20 m are **not sufficient to identify individual small covers, valves, hatches or narrow embedded channels reliably**. They may provide broad context only.
- Use suitably dated, georeferenced high-resolution aerial/satellite imagery (preferably sub-metre) for visual prospecting. Street-level photographs or a field survey are needed to confirm the object and its function.
- A concealed or fully buried channel cannot be claimed as detected from optical imagery. Only visible surface evidence may be mapped.
- Radar backscatter anomalies are not proof of a valve, manhole, channel or water leak.

## Evidence and output schema
Each prospect must carry:
- stable ID: `ADI-ACC-0001`, `ADI-ACC-0002`, ... (separate namespace from `ADI-SUS-####`);
- `feature_class`, `status`, `source_id`, `acquisition_datetime`, `ground_sample_distance_m`, `crs`, `geometry`;
- `visual_evidence` (brief description and image/pixel reference), `confidence` (low/medium/high), `review_notes`;
- `field_verification` (not_checked / confirmed / rejected), `verified_by`, `verified_at` when applicable.

## Status lifecycle
1. `PROSPECT`: visual clue only; display as an unconfirmed prospect.
2. `IMAGE_REVIEWED`: reviewed by a human against source imagery; still not field-confirmed.
3. `FIELD_CONFIRMED`: field team confirms the visible object and its function.
4. `REJECTED`: false positive, unrelated infrastructure, or unusable geometry.

Never label a prospect as a valve unless the valve itself/function is confirmed. A cover alone is only a possible access cover.

## Mapping and coordinate gates
- Coordinates must come from the source imagery's verified georeferencing and be inside the requested study area.
- Record source resolution and positional uncertainty. If positional uncertainty is unknown or exceeds the display tolerance, show an approximate area/footprint rather than a precise point.
- Do not manufacture coordinates, interpolate hidden network routes, or create markers from synthetic/demo data.
- Keep access-feature prospects visually and analytically separate from `ADI-SUS` leak candidates.
- No automatic work order, excavation instruction, purchase, or field action is triggered by a prospect.

## Initial Abobo test plan
1. Use high-resolution, georeferenced imagery for Abobo if a lawful/public source is available.
2. Run a visual-object review for covers, hatches, grates and visibly open/recessed channels.
3. Save each reviewed feature with its source, resolution, uncertainty and status.
4. Compare a sample against field photographs or an authorized site survey before claiming detection performance.
5. If suitable high-resolution imagery is unavailable, leave this module in `DATA_REQUIRED`; do not substitute 10 m Sentinel pixels or synthetic markers.

## Current release state
This document defines the V8.13 scope only. It does not claim that any object has been detected in Abobo. The existing Sentinel-1 co-registration and cross-date radiometric gates remain unchanged and continue to block leak-candidate GPS output.
