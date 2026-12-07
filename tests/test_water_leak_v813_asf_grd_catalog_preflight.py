import unittest

from importlib.machinery import SourceFileLoader

mod = SourceFileLoader(
    "asf_grd_preflight",
    "tests/water-leak-v813-asf-grd-catalog-preflight.py",
).load_module()


class ASFGRDCatalogPreflightTests(unittest.TestCase):
    def test_normalize_geojson_features(self):
        payload = {"type": "FeatureCollection", "features": [{"properties": {}}]}
        self.assertEqual(len(mod.normalize_features(payload)), 1)

    def test_normalize_list_response(self):
        self.assertEqual(len(mod.normalize_features([{"fileName": "scene"}])), 1)

    def test_compact_feature_extracts_metadata(self):
        row = mod.compact_feature({
            "properties": {
                "fileName": "S1C_IW_GRDH_1SDV_example",
                "startTime": "2026-11-23T06:02:23Z",
                "platform": "Sentinel-1C",
                "flightDirection": "DESCENDING",
                "relativeOrbit": 37,
                "polarization": ["VV", "VH"],
                "processingLevel": "GRD_HD",
            }
        })
        self.assertEqual(row["granule_name"], "S1C_IW_GRDH_1SDV_example")
        self.assertEqual(row["relative_orbit"], 37)
        self.assertEqual(row["polarization"], ["VV", "VH"])

    def test_unknown_payload_rejected(self):
        with self.assertRaises(ValueError):
            mod.normalize_features({"unexpected": "shape"})


if __name__ == "__main__":
    unittest.main()
