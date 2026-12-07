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

    def test_safe_url_parts_invalid(self):
        self.assertEqual(mod.safe_url_parts("not a url"), {"host": None, "path": "not a url"})

    def test_zip_signature(self):
        self.assertTrue(mod.is_zip_signature(b"PK\\x03\\x04rest"))
        self.assertFalse(mod.is_zip_signature(b"<?xm"))

    def test_xml_error_parser(self):
        xml = b"""<?xml version="1.0"?><Error><Code>AccessDenied</Code><Message>Request has expired</Message><RequestId>abc123</RequestId></Error>"""
        parsed = mod.parse_error_xml(xml)
        self.assertEqual(parsed["code"], "AccessDenied")
        self.assertEqual(parsed["message"], "Request has expired")
        self.assertTrue(parsed["xml_parseable"])

    def test_two_targets(self):
        self.assertEqual(len(mod.TARGETS), 2)
        self.assertTrue(all(x.startswith("S1C_IW_GRDH_1SDV_") for x in mod.TARGETS))


if __name__ == "__main__":
    unittest.main()
