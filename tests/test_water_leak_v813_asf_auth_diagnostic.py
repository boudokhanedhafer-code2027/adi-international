import unittest
from pathlib import Path
import importlib.util

PATH = Path(__file__).with_name("water_leak_v813_asf_auth_diagnostic.py")
SPEC = importlib.util.spec_from_file_location("asf_auth_diag", PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

class AuthDiagnosticTests(unittest.TestCase):
    def test_targets_are_https_asf_archive_urls(self):
        self.assertEqual(len(MODULE.TARGETS), 2)
        for _, url in MODULE.TARGETS:
            self.assertTrue(url.startswith("https://datapool.asf.alaska.edu/"))

    def test_probe_never_returns_credentials_or_response_body(self):
        class FakeResponse:
            status_code = 206
            headers = {"Content-Type": "application/zip", "Content-Range": "bytes 0-3/100"}
            history = []
            url = "https://datapool.asf.alaska.edu/file.zip"
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def iter_content(self, chunk_size): yield b"PK\\x03\\x04"
        class FakeSession:
            def get(self, *args, **kwargs): return FakeResponse()
        result = MODULE.probe(FakeSession(), MODULE.TARGETS[0][1])
        self.assertEqual(result["http_status"], 206)
        self.assertTrue(result["zip_signature_valid"])
        self.assertNotIn("body", result)
        self.assertNotIn("password", result)

    def test_probe_records_http_401_without_raising(self):
        class FakeResponse:
            status_code = 401
            headers = {"Content-Type": "text/html"}
            history = []
            url = "https://datapool.asf.alaska.edu/file.zip"
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def iter_content(self, chunk_size): yield b"<!DO"
        class FakeSession:
            def get(self, *args, **kwargs): return FakeResponse()
        result = MODULE.probe(FakeSession(), MODULE.TARGETS[0][1])
        self.assertEqual(result["http_status"], 401)
        self.assertFalse(result["zip_signature_valid"])

if __name__ == "__main__":
    unittest.main()
