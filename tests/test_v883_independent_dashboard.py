import json, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]
class FieldReportExchange(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.server=subprocess.Popen([sys.executable,"-m","http.server","8765","--bind","127.0.0.1"],cwd=ROOT,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);time.sleep(1)
  cls.pw=sync_playwright().start();cls.browser=cls.pw.chromium.launch()
 @classmethod
 def tearDownClass(cls):
  cls.browser.close();cls.pw.stop();cls.server.terminate();cls.server.wait(timeout=5)
 def new_page(self,width=1440,height=1000):
  p=self.browser.new_page(viewport={"width":width,"height":height},is_mobile=width<500);p.goto("http://127.0.0.1:8765/water-leak-finder-v883/",wait_until="networkidle");p.locator("#load-state").wait_for();return p
 def test_desktop_data_and_search(self):
  p=self.new_page();self.assertIn("11 points",p.locator("#load-state").inner_text());self.assertEqual(p.locator(".candidate").count(),11);p.locator("#search").fill("ADI-SUS-0003");self.assertEqual(p.locator(".candidate").count(),1);p.locator(".candidate").click();self.assertIn("ADI-SUS-0003",p.locator("#detail-title").inner_text());p.screenshot(path="/tmp/v884-desktop.png",full_page=True);p.close()
 def test_mobile_and_add_report(self):
  p=self.new_page(390,844);self.assertFalse(p.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth"));p.locator("#observations").fill("Contrôle interface uniquement");p.locator("#field-form button[type=submit]").click();self.assertIn("ajouté",p.locator("#save-state").inner_text());self.assertEqual(p.locator("#visited").inner_text(),"1");p.screenshot(path="/tmp/v884-mobile.png",full_page=True);p.close()
 def test_import_valid_report_and_duplicate(self):
  p=self.new_page();data={"version":"V8.84","storage":"FIELD_REPORT_EXPORT","records":[{"record_id":"test-001","candidate_id":"ADI-SUS-0001","status":"VISITED_NO_CONCLUSION","recorded_at":"2026-12-10T10:00:00Z","observations":"Rapport de test","measured_position":{"latitude":5.41,"longitude":-4.02,"accuracy_m":5},"gps_certified":False,"leak_confirmed":False}]}
  with tempfile.NamedTemporaryFile("w",suffix=".json",delete=False,encoding="utf-8") as f:json.dump(data,f);path=f.name
  p.locator("#import-file").set_input_files(path);self.assertIn("1 ajouté",p.locator("#import-state").inner_text());self.assertEqual(p.locator("#visited").inner_text(),"1")
  p.locator("#import-file").set_input_files(path);self.assertIn("1 doublon",p.locator("#import-state").inner_text());self.assertEqual(p.locator("#visited").inner_text(),"1");p.close();Path(path).unlink()
 def test_reject_untrusted_confirmation(self):
  p=self.new_page();data={"version":"V8.84","records":[{"record_id":"bad-001","candidate_id":"ADI-SUS-0001","status":"LEAK_CONFIRMED","recorded_at":"2026-12-10T10:00:00Z","gps_certified":True,"leak_confirmed":True}]}
  with tempfile.NamedTemporaryFile("w",suffix=".json",delete=False,encoding="utf-8") as f:json.dump(data,f);path=f.name
  p.locator("#import-file").set_input_files(path);self.assertIn("Import refusé",p.locator("#import-state").inner_text());self.assertEqual(p.locator("#visited").inner_text(),"0");p.close();Path(path).unlink()
if __name__=="__main__":unittest.main(verbosity=2)