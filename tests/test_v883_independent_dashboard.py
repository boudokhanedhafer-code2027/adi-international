import subprocess, sys, time, unittest
from pathlib import Path
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]
class ResponsiveDashboard(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.server=subprocess.Popen([sys.executable,"-m","http.server","8765","--bind","127.0.0.1"],cwd=ROOT,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);time.sleep(1)
  cls.pw=sync_playwright().start();cls.browser=cls.pw.chromium.launch()
 @classmethod
 def tearDownClass(cls):
  cls.browser.close();cls.pw.stop();cls.server.terminate();cls.server.wait(timeout=5)
 def test_desktop_data_and_search(self):
  page=self.browser.new_page(viewport={"width":1440,"height":1000});page.goto("http://127.0.0.1:8765/water-leak-finder-v883/",wait_until="networkidle")
  page.locator("#load-state").wait_for();self.assertIn("11 points",page.locator("#load-state").inner_text());self.assertEqual(page.locator(".candidate").count(),11)
  page.locator("#search").fill("ADI-SUS-0003");self.assertEqual(page.locator(".candidate").count(),1);page.locator(".candidate").click();self.assertIn("ADI-SUS-0003",page.locator("#detail-title").inner_text())
  page.screenshot(path="/tmp/v883-desktop.png",full_page=True);page.close()
 def test_mobile_no_horizontal_overflow_and_draft(self):
  page=self.browser.new_page(viewport={"width":390,"height":844},is_mobile=True);page.goto("http://127.0.0.1:8765/water-leak-finder-v883/",wait_until="networkidle")
  page.locator("#load-state").wait_for();self.assertEqual(page.locator(".candidate").count(),11)
  self.assertFalse(page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth"))
  page.locator("#observations").fill("Test d'interface uniquement.");page.locator("#field-form button[type=submit]").click();self.assertIn("Brouillon conservé",page.locator("#save-state").inner_text())
  page.screenshot(path="/tmp/v883-mobile.png",full_page=True);page.close()
if __name__=="__main__":unittest.main(verbosity=2)