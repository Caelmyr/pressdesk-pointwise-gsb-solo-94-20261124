import io
import shutil
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

from pressdesk.web import create_app
from pressdesk import rails


def card_photo(win, rail=None, size=(120, 160)):
    img = np.full((*size, 3), 250, np.uint8)
    for m in rails.FRAME_MARKS:
        img[m["y"], m["x"]] = m["rgb"]
    for i, col in enumerate(rails.STATION_COLUMNS):
        lo, hi = win[i]
        img[rails.LOWER_ROW, col] = (lo, lo, lo)
        img[rails.UPPER_ROW, col] = (hi, hi, hi)
        if rail is not None:
            img[rails.RAIL_ROW, col] = tuple([rail[i]] * 3)
    return img


def save_png(path, array):
    Image.fromarray(array).save(path)


def main():
    root = Path(tempfile.mkdtemp(prefix="pressdesk-ui-"))
    work = Path(tempfile.mkdtemp(prefix="pressdesk-ui-files-"))
    try:
        app = create_app(root)
        server = app.test_client()
        # Seed via the WSGI API so the UI starts with a sheet and photo already present.
        def post_files(route, files, form=None):
            data = {**(form or {})}
            for field, (name, content) in files.items():
                data[field] = (io.BytesIO(content), name)
            return server.post("/press" + route, data=data,
                               content_type="multipart/form-data")

        blank = np.zeros((120, 160), np.uint8)
        a_png, b_png = work / "a.png", work / "b.png"
        save_png(a_png, blank)
        save_png(b_png, blank)
        r = post_files("/sheets", {"plate_a": ("a.png", a_png.read_bytes()),
                                   "plate_b": ("b.png", b_png.read_bytes())},
                       {"title": "新纸批走纸试样"})
        assert r.status_code == 201, r.get_json()
        sheet = r.get_json()
        sid, revision = sheet["id"], sheet["revision"]

        sample = card_photo([(40, 80), (60, 100), (80, 140)])
        sample_png = work / "sample.png"
        save_png(sample_png, sample)
        r = post_files(f"/sheets/{sid}/photo",
                       {"photo": ("sample.png", sample_png.read_bytes())},
                       {"revision": str(revision)})
        assert r.status_code == 200
        sheet = r.get_json()

        from playwright.sync_api import sync_playwright
        # Run the real server on an ephemeral port.
        import threading
        from waitress import serve
        from werkzeug.serving import make_server

        httpd = make_server("127.0.0.1", 0, app, threaded=True)
        port = httpd.server_port
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch()
                page = browser.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("console", lambda m: errors.append(m.text)
                        if m.type == "error" and "status of" not in m.text else None)
                page.goto(f"http://127.0.0.1:{port}/")
                page.wait_for_selector("#workspace:not([hidden])")
                panel = page.locator(".rail-panel")
                assert panel.is_visible(), "rail panel must show once a photo exists"
                assert "导轨单" in panel.inner_text()

                page.click("#railAnalyze")
                page.wait_for_selector("#railResult .rail-headline.ok")
                headline = page.locator("#railResult .rail-headline").inner_text()
                assert "可开机长单" in headline, headline
                assert "读标口" in page.locator("#railResult .commit").inner_text()
                stations = page.locator(".rail-station")
                assert stations.count() == 3
                assert "0.00 mm" in stations.first.inner_text()

                # Save the order through the Save-proof dialog.
                page.click("#railSave")
                page.wait_for_selector("#railOrderDialog[open]")
                page.fill("#railOrderForm input[name=title]", "本批导轨单")
                page.click("#railOrderForm button[type=submit]")
                page.wait_for_selector("#railVerifyResult .rail-headline.warn")
                assert page.locator("#railOrderSelect option").count() >= 2

                # Fetch the chosen lock from the stored order through the API.
                order = server.get(f"/press/sheets/{sid}/rail-orders").get_json()[0]
                lock = order["lock"]
                codes = tuple(int(round(mm * 40 + 40)) for mm in
                              (lock["front_mm"], lock["middle_mm"], lock["rear_mm"]))
                install = card_photo([(40, 80), (60, 100), (80, 140)], rail=codes)
                install_png = work / "install.png"
                save_png(install_png, install)

                # Upload the separately shot installed-rail photo.
                page.set_input_files("#railVerifyFile", str(install_png))
                page.wait_for_selector("#railVerifyResult .rail-headline.ok")
                verify_text = page.locator("#railVerifyResult").inner_text()
                assert "已放行" in verify_text, verify_text

                # A bent re-lock must surface a rejection status message, not release.
                bent = card_photo([(40, 80), (60, 100), (80, 140)],
                                  rail=(codes[0], codes[0], codes[2]))
                bent_png = work / "bent.png"
                save_png(bent_png, bent)
                page.set_input_files("#railVerifyFile", str(bent_png))
                page.wait_for_function(
                    "document.getElementById('status').classList.contains('error')")
                status_text = page.locator("#status").inner_text()
                assert "退单（松销）" in status_text and "直导轨" in status_text, status_text
                # Order stays released from the earlier pass; the failed attempt is not a release.
                assert "已放行" in page.locator("#railVerifyResult .rail-headline").inner_text()

                # Covered rail code -> pending message.
                covered = card_photo([(40, 80), (60, 100), (80, 140)], rail=codes)
                covered[rails.RAIL_ROW, 60] = (240, 240, 240)
                covered_png = work / "covered.png"
                save_png(covered_png, covered)
                page.set_input_files("#railVerifyFile", str(covered_png))
                page.wait_for_function(
                    "document.getElementById('status').textContent.includes('待补')")
                assert "待补" in page.locator("#status").inner_text()

                assert not errors, errors
                browser.close()
        finally:
            httpd.shutdown()
        print("ALL UI TESTS PASSED")
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
