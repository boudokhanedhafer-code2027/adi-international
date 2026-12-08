import unittest
from importlib.machinery import SourceFileLoader

mod = SourceFileLoader(
    "asf_grd_download_inspection",
    "tests/water-leak-v813-asf-grd-download-inspection.py",
).load_module()


class DownloadInspectionTests(unittest.TestCase):
    def test_metadata_url_maps_to_archive(self):
        metadata = (
            "https://datapool.asf.alaska.edu/METADATA_GRD_HD/SC/"
            "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_A9A2.iso.xml"
        )
        url = mod.build_product_url(metadata)
        self.assertEqual(
            url,
            "https://datapool.asf.alaska.edu/GRD_HD/SC/"
            "S1C_IW_GRDH_1SDV_20261111T060223_20261111T060248_010285_01489E_A9A2.zip",
        )

    def test_rejects_non_metadata_url(self):
        with self.assertRaises(ValueError):
            mod.build_product_url("https://datapool.asf.alaska.edu/other/file.xml")

    def test_two_target_acquisitions(self):
        self.assertEqual(len(mod.TARGETS), 2)
        self.assertTrue(all("S1C_IW_GRDH_1SDV_" in x for x in mod.TARGETS))


if __name__ == "__main__":
    unittest.main()
