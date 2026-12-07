import unittest
from importlib.machinery import SourceFileLoader

mod = SourceFileLoader(
    "asf_access_preflight",
    "tests/water-leak-v813-asf-grd-access-preflight.py",
).load_module()


class AccessPreflightTests(unittest.TestCase):
    def test_safe_host(self):
        self.assertEqual(mod.safe_host("https://datapool.asf.alaska.edu/file.zip"), "datapool.asf.alaska.edu")

    def test_safe_host_invalid(self):
        self.assertIsNone(mod.safe_host("not a url"))

    def test_two_targets(self):
        self.assertEqual(len(mod.TARGETS), 2)
        self.assertTrue(all(x.startswith("S1C_IW_GRDH_1SDV_") for x in mod.TARGETS))


if __name__ == "__main__":
    unittest.main()
