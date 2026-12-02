import io
import json
import shutil
import tempfile
from pathlib import Path

import numpy as np

from pressdesk.web import create_app
from pressdesk import rails
from pressdesk import images


def png_bytes(array):
    return io.BytesIO(images.png(array))


def make_photo(win, rail=None, height=120, width=160):
    img = np.full((height, width, 3), 250, np.uint8)
    for m in rails.FRAME_MARKS:
        img[m["y"], m["x"]] = m["rgb"]
    for i, col in enumerate(rails.STATION_COLUMNS):
        lo, hi = win[i]
        img[rails.LOWER_ROW, col] = (lo, lo, lo)
        img[rails.UPPER_ROW, col] = (hi, hi, hi)
        if rail is not None:
            c = rail[i]
            img[rails.RAIL_ROW, col] = (c, c, c)
    return img


def plate(size=(120, 160)):
    return np.zeros(size, np.uint8)


class Api:
    def __init__(self, client):
        self.client = client

    def get(self, path):
        r = self.client.get("/press" + path)
        return r.status_code, (r.get_json() if r.is_json else r.data)

    def post_json(self, path, payload):
        r = self.client.post("/press" + path, json=payload)
        return r.status_code, (r.get_json() if r.is_json else r.data)

    def post_files(self, path, files, form=None):
        data = {**(form or {})}
        for field, (name, content) in files.items():
            data[field] = (content, name)
        r = self.client.post("/press" + path, data=data, content_type="multipart/form-data")
        return r.status_code, (r.get_json() if r.is_json else r.data)


def main():
    root = Path(tempfile.mkdtemp(prefix="pressdesk-test-"))
    try:
        app = create_app(root)
        api = Api(app.test_client())

        code, health = api.get("/health")
        assert code == 200 and health["status"] == "ready"

        # Create a sheet with two plates.
        files = {"plate_a": ("a.png", png_bytes(plate())),
                 "plate_b": ("b.png", png_bytes(plate()))}
        code, sheet = api.post_files("/sheets", files, {"title": "走纸试样 A"})
        assert code == 201, sheet
        sid = sheet["id"]
        revision = sheet["revision"]

        # Analysis before any photo -> 400.
        code, body = api.get(f"/sheets/{sid}/rail-analysis")
        assert code == 400, body

        # Add the sample proof photo (front-direct feasible card).
        sample = make_photo([(40, 80), (60, 100), (80, 140)])
        code, sheet = api.post_files(f"/sheets/{sid}/photo",
                                     {"photo": ("sample.png", png_bytes(sample))},
                                     {"revision": str(revision)})
        assert code == 200, sheet
        revision = sheet["revision"]

        code, analysis = api.get(f"/sheets/{sid}/rail-analysis")
        assert code == 200, analysis
        assert analysis["status"] == "ready", analysis["status"]
        assert analysis["commitments"]["direct_ports"] == ["front"]
        lock = analysis["lock"]
        print("analysis lock:", lock)

        # Saving with a stale revision must conflict.
        code, body = api.post_json(f"/sheets/{sid}/rail-orders",
                                   {"revision": revision + 9, "title": "导轨单 1"})
        assert code == 409, body

        code, order = api.post_json(f"/sheets/{sid}/rail-orders",
                                    {"revision": revision, "title": "导轨单 1"})
        assert code == 201, order
        oid = order["id"]
        assert order["status"] == "open"
        assert order["sample_photo"]["sha256"] == sheet["photo"]["sha256"]
        # Original-coordinate geometry must be frozen onto the order.
        assert order["geometry"]["columns"] == [20, 60, 100]
        assert order["geometry"]["lower_row"] == 23 and order["geometry"]["upper_row"] == 38
        assert order["geometry"]["rail_row"] == 58

        code, rows = api.get(f"/sheets/{sid}/rail-orders")
        assert code == 200 and any(row["id"] == oid for row in rows)

        # Installed-rail photo: re-lock exactly at the chosen lock.
        codes = tuple(int(round(mm * 40 + 40)) for mm in
                      (lock["front_mm"], lock["middle_mm"], lock["rear_mm"]))
        install = make_photo([(40, 80), (60, 100), (80, 140)], rail=codes)
        code, verdict_doc = api.post_files(
            f"/sheets/{sid}/rail-orders/{oid}/verify",
            {"photo": ("install.png", png_bytes(install))})
        assert code == 201, verdict_doc
        assert verdict_doc["verdict"]["status"] == "released"
        assert verdict_doc["order"]["status"] == "released"
        vid = verdict_doc["verification"]["id"]

        # Verification photo is retrievable at original size.
        r = app.test_client().get(
            f"/press/sheets/{sid}/rail-orders/{oid}/verifications/{vid}/photo.png")
        assert r.status_code == 200 and len(r.data) > 0

        # A bent re-lock is rejected.
        bad = make_photo([(40, 80), (60, 100), (80, 140)], rail=(codes[0], codes[0], codes[2]))
        code, body = api.post_files(
            f"/sheets/{sid}/rail-orders/{oid}/verify",
            {"photo": ("bad.png", png_bytes(bad))})
        assert code == 422 and body["type"] == "card_reject", body

        # A covered rail code is pending.
        pending = make_photo([(40, 80), (60, 100), (80, 140)], rail=codes)
        pending[rails.RAIL_ROW, 60] = (240, 240, 240)
        code, body = api.post_files(
            f"/sheets/{sid}/rail-orders/{oid}/verify",
            {"photo": ("pending.png", png_bytes(pending))})
        assert code == 428 and body["type"] == "card_pending", body

        # A wrong frame mark is rejected.
        wrong = make_photo([(40, 80), (60, 100), (80, 140)], rail=codes)
        wrong[75, 108] = (0, 0, 0)
        code, body = api.post_files(
            f"/sheets/{sid}/rail-orders/{oid}/verify",
            {"photo": ("wrong.png", png_bytes(wrong))})
        assert code == 422, body

        # Manual-only card cannot be saved as an order.
        mfiles = {"plate_a": ("a2.png", png_bytes(plate())),
                  "plate_b": ("b2.png", png_bytes(plate()))}
        code, sheet2 = api.post_files("/sheets", mfiles, {"title": "走纸试样 B"})
        sid2, rev2 = sheet2["id"], sheet2["revision"]
        manual = make_photo([(80, 120), (80, 120), (80, 120)])
        code, sheet2 = api.post_files(f"/sheets/{sid2}/photo",
                                      {"photo": ("m.png", png_bytes(manual))},
                                      {"revision": str(rev2)})
        assert code == 200
        code, analysis2 = api.get(f"/sheets/{sid2}/rail-analysis")
        assert analysis2["status"] == "manual"
        code, body = api.post_json(f"/sheets/{sid2}/rail-orders",
                                   {"revision": sheet2["revision"], "title": "x"})
        assert code == 400, body

        # Pending card (240 on a clearance code) analysis is 200 with pending status.
        pend_card = make_photo([(40, 80), (60, 100), (80, 140)])
        pend_card[rails.LOWER_ROW, 20] = (240, 240, 240)
        code, sheet3doc = api.post_files("/sheets", {
            "plate_a": ("a3.png", png_bytes(plate())),
            "plate_b": ("b3.png", png_bytes(plate()))}, {"title": "走纸试样 C"})
        sid3, rev3 = sheet3doc["id"], sheet3doc["revision"]
        code, sheet3doc = api.post_files(f"/sheets/{sid3}/photo",
                                         {"photo": ("p.png", png_bytes(pend_card))},
                                         {"revision": str(rev3)})
        assert code == 200
        code, analysis3 = api.get(f"/sheets/{sid3}/rail-analysis")
        assert code == 200 and analysis3["status"] == "pending"
        code, body = api.post_json(f"/sheets/{sid3}/rail-orders",
                                   {"revision": sheet3doc["revision"], "title": "x"})
        assert code == 400

        # Existing proof flow still works (regression).
        code, rep = api.post_json(f"/sheets/{sid}/reports",
                                  {"revision": sheet["revision"], "settings": sheet["settings"],
                                   "zone": None, "point": None, "title": "ordinary proof"})
        assert code == 201, rep

        print("ALL HTTP TESTS PASSED")
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()
