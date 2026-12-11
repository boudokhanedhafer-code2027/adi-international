from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from threading import Thread
from functools import partial
from playwright.sync_api import sync_playwright
import os

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "water-leak-finder-v884-android"

class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

def main():
    handler = partial(QuietHandler, directory=str(ROOT))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/water-leak-finder-v884-android/index.html"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            for width, height in [(1365, 900), (390, 844)]:
                page = browser.new_page(viewport={"width": width, "height": height})
                page.goto(url, wait_until="domcontentloaded")
                page.wait_for_function("document.querySelector('#total')?.textContent === '11'")
                assert page.locator("#list .candidate").count() == 11
                assert page.locator("#detail-title").inner_text().startswith("Fiche ADI-SUS-")
                assert page.locator("header span").inner_text() == "Version autonome Android"

                # A single coordinate must be rejected.
                page.locator("#lat").fill("5.41")
                page.locator("#field-form button[type=submit]").click()
                assert "Saisis ensemble" in page.locator("#save-state").inner_text()
                assert page.locator("#visited").inner_text() == "0"

                # A valid paired position is accepted and persisted locally.
                page.locator("#lat").fill("5.41")
                page.locator("#lon").fill("-4.02")
                page.locator("#accuracy").fill("5")
                page.locator("#field-form button[type=submit]").click()
                assert page.locator("#visited").inner_text() == "1"
                page.reload(wait_until="domcontentloaded")
                page.wait_for_function("document.querySelector('#total')?.textContent === '11'")
                assert page.locator("#visited").inner_text() == "1"
                assert "restauré" in page.locator("#save-state").inner_text()
                page.close()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()

if __name__ == "__main__":
    main()
