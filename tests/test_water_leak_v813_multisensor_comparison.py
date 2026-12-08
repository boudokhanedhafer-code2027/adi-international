import importlib.util
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "water-leak-finder" / "multisensor" / "comparison.py"
SPEC = importlib.util.spec_from_file_location("adi_multisensor_comparison", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

class MultiSensorComparisonTests(unittest.TestCase):
    def record(self, sensor="sentinel-1", **overrides):
        data = {
            "sensor": sensor, "collection": "test-collection",
            "acquired_at": "2026-11-23T06:02:00Z",
            "bbox_wgs84": [-4.1, 5.3, -3.9, 5.5],
            "crs": "EPSG:32630", "pixel_size_m": 20,
            "bands_or_polarizations": ["VV", "VH"],
        }
        data.update(overrides)
        return data

    def test_supported_sensors_are_registered(self):
        self.assertEqual(
            set(MODULE.SUPPORTED_SENSORS),
            {"sentinel-1", "nisar", "sentinel-2", "landsat-8-9", "swarm"},
        )

    def test_cross_sensor_never_compares_raw_pixels_or_enables_gps(self):
        result = MODULE.compare_acquisitions(
            self.record("sentinel-1"),
            self.record("nisar", collection="NISAR_L1", bands_or_polarizations=["HH", "HV"]),
        )
        self.assertEqual(result["comparison_mode"], "CROSS_SENSOR_CONTEXT_ONLY")
        self.assertFalse(result["pixel_values_comparable"])
        self.assertFalse(result["gps_candidates_enabled"])

    def test_overlap_is_only_footprint_evidence(self):
        result = MODULE.compare_acquisitions(
            self.record(),
            self.record("sentinel-2", collection="sentinel-2-l2a"),
        )
        self.assertTrue(result["footprint_overlap"])
        self.assertEqual(result["decision"], "CROSS_SENSOR_CONTEXT_ONLY")
        self.assertIn("A footprint overlap does not prove usable common pixels or geometric co-registration.", result["limitations"])

    def test_missing_metadata_is_not_filled_in(self):
        normalized = MODULE.normalize_acquisition({"sensor": "landsat-8-9"})
        self.assertFalse(normalized["metadata_complete"])
        self.assertIsNone(normalized["acquired_at"])
        self.assertEqual(normalized["radiometric_status"], "NOT_VALIDATED")

    def test_swarm_role_is_regional_context_only(self):
        self.assertEqual(
            MODULE.SUPPORTED_SENSORS["swarm"]["role"],
            "regional_magnetic_context",
        )

    def test_unknown_sensor_is_rejected(self):
        with self.assertRaises(ValueError):
            MODULE.normalize_acquisition({"sensor": "unknown"})


    def test_two_valid_distinct_sensors_start_preliminary_prospecting(self):
        def validated(sensor, collection):
            return self.record(
                sensor, collection=collection, maturity="VALIDATED",
                radiometric_status="VALIDATED", geometric_status="VALIDATED",
            )
        result = MODULE.assess_preliminary_prospecting(
            [validated("sentinel-1", "s1-rtc"), validated("sentinel-2", "s2-l2a")],
            [-4.05, 5.35, -3.95, 5.45],
        )
        self.assertEqual(result["decision"], "START_PRELIMINARY_PROSPECTING")
        self.assertTrue(result["preliminary_prospecting_enabled"])
        self.assertFalse(result["gps_candidates_enabled"])
        self.assertFalse(result["pixel_fusion_enabled"])

    def test_one_sensor_is_not_enough(self):
        record = self.record(
            "sentinel-1", maturity="VALIDATED",
            radiometric_status="VALIDATED", geometric_status="VALIDATED",
        )
        result = MODULE.assess_preliminary_prospecting(
            [record], [-4.05, 5.35, -3.95, 5.45]
        )
        self.assertEqual(result["decision"], "WAIT_FOR_SECOND_VALID_SENSOR")

    def test_unvalidated_or_nonoverlapping_records_are_rejected(self):
        good = self.record(
            "sentinel-1", maturity="VALIDATED",
            radiometric_status="VALIDATED", geometric_status="VALIDATED",
        )
        bad = self.record(
            "sentinel-2", collection="s2", maturity="VALIDATED",
            radiometric_status="NOT_VALIDATED", geometric_status="VALIDATED",
        )
        result = MODULE.assess_preliminary_prospecting(
            [good, bad], [-4.05, 5.35, -3.95, 5.45]
        )
        self.assertFalse(result["preliminary_prospecting_enabled"])
        self.assertIn("RADIOMETRIC_QA_NOT_VALIDATED", result["rejected_records"][0]["reason"] if result["rejected_records"] else result["rejected_records"][-1]["reason"])

if __name__ == "__main__":
    unittest.main()
