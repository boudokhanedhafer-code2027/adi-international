import unittest
from importlib.machinery import SourceFileLoader

mod = SourceFileLoader(
    "asf_access_preflight",
    "tests/water-leak-v813-asf-grd-access-preflight.py",
).load_module()


class AccessPreflightTests(unittest.TestCase):
    def test_safe_url_parts(self):
        self.assertEqual(
            mod.safe_url_parts("https://datapool.asf.alaska.edu/path/file.zip?token=secret"),
            {"host": "datapool.asf.alaska.edu", "path": "/path/file.zip"},
        )

    def test_build_product_url_from_metadata_url(self):
        metadata = (
            "https://datapool.asf.alaska.edu/METADATA_GRD_HD/SC/"
            "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_A9A2.iso.xml"
        )
        expected = (
            "https://datapool.asf.alaska.edu/GRD_HD/SC/"
            "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_A9A2.zip"
        )
        self.assertEqual(mod.build_product_url(metadata), expected)

    def test_build_product_url_rejects_unexpected_path(self):
        with self.assertRaises(ValueError):
            mod.build_product_url("https://datapool.asf.alaska.edu/other/file.xml")

    def test_zip_signature(self):
        self.assertTrue(mod.is_zip_signature(b"PK\x03\x04rest"))
        self.assertFalse(mod.is_zip_signature(b"<?xm"))

    def test_two_targets(self):
        self.assertEqual(len(mod.TARGETS), 2)
        self.assertTrue(all(x.startswith("S1C_IW_GRDH_1SDV_") for x in mod.TARGETS))


if __name__ == "__main__":
    unittest.main()
