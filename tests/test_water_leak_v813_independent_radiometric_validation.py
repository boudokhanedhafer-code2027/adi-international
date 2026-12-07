import importlib.util
from pathlib import Path
import unittest
import numpy as np

SCRIPT = Path(__file__).with_name("water-leak-v813-independent-radiometric-validation.py")
SPEC = importlib.util.spec_from_file_location("v813_independent", SCRIPT)
M = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)

class IndependentRadiometryTests(unittest.TestCase):
    def manifest(self):
        return {"product_id":"test", "processor":"ESA SNAP", "processor_version":"test-version",
                "dem":"documented DEM", "calibration_applied":True,
                "value_encoding":"gamma0_linear", "units":"dimensionless",
                "lineage_complete":True}

    def test_manifest_requires_explicit_evidence(self):
        self.assertTrue(M.validate_manifest(self.manifest()))
        bad = self.manifest()
        bad["lineage_complete"] = False
        with self.assertRaises(ValueError): M.validate_manifest(bad)

    def test_linear_gamma0_comparison(self):
        result = M.compare_arrays(np.array([[1., 2.], [3., 4.]]),
                                  np.array([[1.1, 2.1], [3.1, 4.1]]))
        self.assertEqual(result["common_valid_pixels"], 4)
        self.assertAlmostEqual(result["bias_candidate_minus_reference"], 0.1)
        self.assertAlmostEqual(result["correlation"], 1.0)

    def test_invalid_pixels_are_excluded(self):
        result = M.compare_arrays(np.array([[1., 0.], [np.nan, 4.]]),
                                  np.array([[1., 2.], [3., 4.]]))
        self.assertEqual(result["common_valid_pixels"], 2)

    def test_grid_shape_mismatch_fails_closed(self):
        with self.assertRaises(ValueError):
            M.compare_arrays(np.ones((2, 2)), np.ones((3, 2)))

if __name__ == "__main__":
    unittest.main()
