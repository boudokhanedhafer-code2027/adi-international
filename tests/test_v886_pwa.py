import json
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PWA = ROOT / "water-leak-finder-v886-pwa"

class V886PwaPackageTests(unittest.TestCase):
    def test_manifest_is_valid_and_standalone(self):
        manifest = json.loads((PWA / "manifest.webmanifest").read_text(encoding="utf-8"))
        self.assertEqual(manifest["name"], "ADI WATER LEAK FINDER")
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual(manifest["start_url"], "./")
        self.assertTrue((PWA / "icons" / "icon.svg").is_file())

    def test_launcher_embeds_existing_v885_dashboard(self):
        html = (PWA / "index.html").read_text(encoding="utf-8")
        self.assertIn('rel="manifest"', html)
        self.assertIn('src="../water-leak-finder-v884-android/index.html"', html)
        self.assertIn('navigator.serviceWorker.register("./sw.js")', html)

    def test_service_worker_caches_shell_and_dashboard_document(self):
        sw = (PWA / "sw.js").read_text(encoding="utf-8")
        self.assertIn("water-leak-finder-v884-android/index.html", sw)
        self.assertIn("caches.open(CACHE_NAME)", sw)
        self.assertIn("request.method !== " + '"GET"', sw)

if __name__ == "__main__":
    unittest.main()
