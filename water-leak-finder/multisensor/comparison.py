"""ADI WATER LEAK FINDER V8.13 — conservative multi-sensor comparison core.

This module compares acquisition metadata only. It never creates leak candidates,
GPS points, or cross-sensor pixel arithmetic.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

SUPPORTED_SENSORS = {
    "sentinel-1": {"family": "sar", "role": "surface_radar", "catalogue": "Microsoft Planetary Computer STAC sentinel-1-rtc"},
    "nisar": {"family": "sar", "role": "surface_radar", "catalogue": "ASF DAAC NISAR L-band"},
    "sentinel-2": {"family": "optical", "role": "multispectral_surface", "catalogue": "Microsoft Planetary Computer STAC sentinel-2-l2a"},
    "landsat-8-9": {"family": "optical_thermal", "role": "multispectral_thermal_surface", "catalogue": "Microsoft Planetary Computer STAC landsat-c2-l2"},
    "swarm": {"family": "magnetic", "role": "regional_magnetic_context", "catalogue": "ESA VirES HAPI SW_OPER_MAGA_LR_1B"},
}

def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return None

def normalize_acquisition(record: dict[str, Any]) -> dict[str, Any]:
    """Return a safe normalized metadata record; missing evidence stays missing."""
    sensor = str(record.get("sensor", "")).strip().lower()
    if sensor not in SUPPORTED_SENSORS:
        raise ValueError("sensor must be one of: " + ", ".join(SUPPORTED_SENSORS))
    acquired = _parse_datetime(record.get("acquired_at"))
    bbox = record.get("bbox_wgs84")
    bbox_ok = (
        isinstance(bbox, (list, tuple)) and len(bbox) == 4
        and all(isinstance(v, (int, float)) for v in bbox)
        and -180 <= bbox[0] < bbox[2] <= 180
        and -90 <= bbox[1] < bbox[3] <= 90
    )
    return {
        "sensor": sensor,
        "collection": record.get("collection"),
        "acquired_at": acquired.isoformat().replace("+00:00", "Z") if acquired else None,
        "maturity": str(record.get("maturity", "UNKNOWN")).upper(),
        "crs": record.get("crs"),
        "pixel_size_m": record.get("pixel_size_m"),
        "bands_or_polarizations": sorted(record.get("bands_or_polarizations") or []),
        "bbox_wgs84": list(bbox) if bbox_ok else None,
        "radiometric_status": str(record.get("radiometric_status", "NOT_VALIDATED")).upper(),
        "geometric_status": str(record.get("geometric_status", "NOT_VALIDATED")).upper(),
        "common_grid_status": str(record.get("common_grid_status", "NOT_VALIDATED")).upper(),
        "metadata_complete": bool(acquired and bbox_ok and record.get("collection")),
        "sensor_definition": SUPPORTED_SENSORS[sensor],
    }

def _bbox_overlap(a: list[float] | None, b: list[float] | None) -> bool | None:
    if not a or not b:
        return None
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])

def compare_acquisitions(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    """Compare provenance/coverage metadata without mixing unlike sensor pixels."""
    a, b = normalize_acquisition(left), normalize_acquisition(right)
    overlap = _bbox_overlap(a["bbox_wgs84"], b["bbox_wgs84"])
    ta, tb = _parse_datetime(a["acquired_at"]), _parse_datetime(b["acquired_at"])
    delta_hours = abs((ta - tb).total_seconds()) / 3600 if ta and tb else None
    same_sensor = a["sensor"] == b["sensor"]
    same_collection = a["collection"] == b["collection"]
    same_crs = bool(a["crs"] and b["crs"] and a["crs"] == b["crs"])
    same_resolution = bool(
        a["pixel_size_m"] is not None and b["pixel_size_m"] is not None
        and a["pixel_size_m"] == b["pixel_size_m"]
    )
    same_grid_claimed = (
        a["common_grid_status"] == "VALIDATED"
        and b["common_grid_status"] == "VALIDATED"
        and same_crs and same_resolution
    )
    cross_sensor = not same_sensor
    return {
        "left": a,
        "right": b,
        "footprint_overlap": overlap,
        "acquisition_time_difference_hours": delta_hours,
        "same_sensor": same_sensor,
        "same_collection": same_collection,
        "same_crs": same_crs,
        "same_native_pixel_size": same_resolution,
        "common_grid_evidence_present": same_grid_claimed,
        "comparison_mode": "CROSS_SENSOR_CONTEXT_ONLY" if cross_sensor else "SAME_SENSOR_QA_ONLY",
        "pixel_values_comparable": False if cross_sensor else same_grid_claimed,
        "radiometric_gate": "NOT_VALIDATED",
        "geometric_gate": "NOT_VALIDATED",
        "gps_candidates_enabled": False,
        "decision": (
            "METADATA_ONLY_NO_OVERLAP" if overlap is False else
            "METADATA_ONLY_INCOMPLETE" if overlap is None or not a["metadata_complete"] or not b["metadata_complete"] else
            "CROSS_SENSOR_CONTEXT_ONLY" if cross_sensor else
            "SAME_SENSOR_QA_REQUIRED"
        ),
        "limitations": [
            "Cross-sensor raw pixel values are never compared directly.",
            "Native resolutions, bands, calibration conventions and acquisition times remain sensor-specific.",
            "A footprint overlap does not prove usable common pixels or geometric co-registration.",
            "Swarm is regional magnetic context, not a locator for individual buried pipes, valves or metal objects.",
            "No satellite observation in this module proves a water leak.",
            "No GPS suspect point is generated or enabled.",
        ],
    }
