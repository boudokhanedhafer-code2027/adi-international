#!/usr/bin/env python3
"""Unit tests for explicit STAC/GeoTIFF scale and offset handling."""
import importlib.util
from pathlib import Path
import unittest

SCRIPT = Path(__file__).with_name("water-leak-v813-radiometric-qa.py")
SPEC = importlib.util.spec_from_file_location("v813_radiometric_qa", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

class TransformTests(unittest.TestCase):
    def test_stac_scale_offset_take_precedence(self):
        got = MODULE.resolve_value_transform(0.5, 2.0, {"SCALE":"9"}, 1.0, 0.0)
        self.assertEqual((got["scale"], got["offset"]), (0.5, 2.0))
        self.assertTrue(got["scale_explicit"] and got["offset_explicit"])

    def test_explicit_geotiff_tags_are_applied(self):
        got = MODULE.resolve_value_transform(None, None, {"Scale":"0.25","OFFSET":"-3"}, 1.0, 0.0)
        self.assertEqual((got["scale"], got["offset"]), (0.25, -3.0))
        self.assertEqual(got["transform_source"], "GeoTIFF band tag")

    def test_identity_defaults_are_not_explicit(self):
        got = MODULE.resolve_value_transform(None, None, {}, 1.0, 0.0)
        self.assertEqual((got["scale"], got["offset"]), (1.0, 0.0))
        self.assertFalse(got["scale_explicit"])
        self.assertFalse(got["offset_explicit"])

    def test_linear_encoding_is_not_numeric_scale_factor(self):
        encoding = MODULE.classify_value_encoding(
            {"Scale": "linear", "SARPixelContent": "intensity", "Polarization": "VV"})
        transform = MODULE.resolve_value_transform(None, None,
            {"Scale": "linear", "SARPixelContent": "intensity"}, 1.0, 0.0)
        self.assertEqual(encoding["value_encoding"], "linear")
        self.assertEqual(encoding["sar_pixel_content"], "intensity")
        self.assertEqual(transform["scale"], 1.0)
        self.assertFalse(transform["scale_explicit"])

    def test_db_encoding_is_reported_without_conversion(self):
        encoding = MODULE.classify_value_encoding({"Scale": "dB"})
        self.assertEqual(encoding["value_encoding"], "db")
        transform = MODULE.resolve_value_transform(None, None, {"Scale": "dB"}, 1.0, 0.0)
        self.assertFalse(transform["scale_explicit"])

    def test_non_identity_rasterio_values_are_preserved(self):
        got = MODULE.resolve_value_transform(None, None, {}, 0.2, 4.0)
        self.assertEqual((got["scale"], got["offset"]), (0.2, 4.0))
        self.assertTrue(got["scale_explicit"] and got["offset_explicit"])

if __name__ == "__main__":
    unittest.main()
