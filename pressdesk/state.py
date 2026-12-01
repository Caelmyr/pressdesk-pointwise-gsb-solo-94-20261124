"""Settings validation and on-disk sheet and proof records."""

from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
from threading import RLock
from uuid import uuid4

from werkzeug.exceptions import NotFound

from image_lab.validation import Conflict, Invalid

from . import images

HEX = re.compile(r"#[0-9A-Fa-f]{6}")
KEY = re.compile(r"[0-9a-f]{16}")
LIMIT = 10 ** 9
ORDER_STEP = 32
DEFAULTS = {"dx": 0, "dy": 0, "threshold": 128, "ink_a": "#d45436",
            "ink_b": "#287f8d", "paper": "#f1e8d6", "zones": []}


def name(value, default=""):
    return (str(value).strip()[:90] if value is not None else "") or default


def integer(value, low, high, title):
    if type(value) is not int or not low <= value <= high:
        raise Invalid(f"{title} must be a whole number from {low} to {high}.")
    return value


def coordinates(point, width, height):
    if not isinstance(point, list) or len(point) != 2:
        raise Invalid("A probe needs an image x and y.")
    return [integer(point[0], 0, width - 1, "X"), integer(point[1], 0, height - 1, "Y")]


def color(value, title):
    if not isinstance(value, str) or HEX.fullmatch(value) is None:
        raise Invalid(f"{title} must use a six-digit RGB color.")
    return value.lower()


def settings(record, changes):
    if not isinstance(changes, dict):
        raise Invalid("The proof setup must be a JSON object.")
    data = {**record["settings"], **changes}
    width, height = record["width"], record["height"]
    zones = data["zones"]
    if not isinstance(zones, list) or len(zones) > 8:
        raise Invalid("You can keep up to eight inspection zones.")
    normalized = []
    for zone in zones:
        if not isinstance(zone, dict):
            raise Invalid("An inspection zone needs a name and rectangle.")
        key = zone.get("id")
        if not isinstance(key, str) or KEY.fullmatch(key) is None or any(p["id"] == key for p in normalized):
            raise Invalid("Each inspection zone needs a unique identifier.")
        bounds = zone.get("bounds")
        if not isinstance(bounds, list) or len(bounds) != 4:
            raise Invalid("Click opposite corners of the inspection zone.")
        x0 = integer(bounds[0], 0, width - 1, "Left")
        y0 = integer(bounds[1], 0, height - 1, "Top")
        x1 = integer(bounds[2], x0 + 1, width, "Right")
        y1 = integer(bounds[3], y0 + 1, height, "Bottom")
        normalized.append({"id": key, "name": name(zone.get("name"), "Inspection zone"),
                           "bounds": [x0, y0, x1, y1]})
    return {
        "dx": integer(data["dx"], -32, 32, "X shift"),
        "dy": integer(data["dy"], -32, 32, "Y shift"),
        "threshold": integer(data["threshold"], 1, 255, "Ink threshold"),
        "ink_a": color(data["ink_a"], "Warm ink"),
        "ink_b": color(data["ink_b"], "Cool ink"),
        "paper": color(data["paper"], "Paper"),
        "zones": normalized,
    }


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def proof_validity(orders, proofs):
    """Map proof id to (valid, reason).

    A proof signs off the orders applied since the previous proof. When one of
    those orders is withdrawn the proof no longer counts as evidence, even
    where its signed ink amounts still match.
    """
    withdrawn = {order["seq"]: order["title"] for order in orders if order.get("status") == "withdrawn"}
    validity = {}
    previous_after = -1
    for proof in sorted(proofs, key=lambda row: row.get("seq", -1)):
        after = proof.get("after_seq", -1)
        voided = [withdrawn[seq] for seq in sorted(withdrawn) if previous_after < seq <= after]
        reason = f'Signed under withdrawn order "{voided[0]}".' if voided else ""
        validity[proof["id"]] = (not voided, reason)
        previous_after = max(previous_after, after)
    return validity


def read(path):
    try:
        return json.loads(path.read_bytes())
    except FileNotFoundError:
        raise NotFound("That sheet or saved proof could not be found.") from None


def write(path, data):
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        temp.write_bytes(data)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def put(path, document):
    write(path, json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode())


def available_key(value):
    if not isinstance(value, str) or KEY.fullmatch(value) is None:
        raise NotFound("That sheet or saved proof could not be found.")
    return value


class Library:
    def __init__(self, root):
        self.root = Path(root) / "sheets"
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = RLock()

    def directory(self, sheet):
        return self.root / available_key(sheet)

    def list(self):
        rows = [read(p) for p in self.root.glob("*/sheet.json")]
        return sorted(rows, key=lambda row: (row["updated_at"], row["id"]), reverse=True)

    def create(self, title, plate_a, plate_b, labels, synthetic=False):
        if plate_a.shape != plate_b.shape:
            raise Invalid("Both plates must have the same pixel dimensions.")
        height, width = plate_a.shape
        sheet = uuid4().hex[:16]
        directory = self.directory(sheet)
        record = {"id": sheet, "title": name(title, "Two-ink sheet"), "width": width, "height": height,
                  "synthetic": synthetic, "labels": labels, "updated_at": timestamp(), "revision": 0,
                  "settings": DEFAULTS, "photo": None, "orders": [], "warm_file": "plate-a.png"}
        if synthetic:
            record["settings"] = {**DEFAULTS, "zones": [
                {"id": "0000000000000001", "name": "Feather seam", "bounds": [263, 75, 325, 201]},
                {"id": "0000000000000002", "name": "Paper hairline", "bounds": [268, 90, 310, 193]},
            ]}
        directory.mkdir()
        try:
            write(directory / "plate-a.png", images.png(255 - plate_a))
            write(directory / "plate-b.png", images.png(255 - plate_b))
            put(directory / "sheet.json", record)
        except OSError:
            shutil.rmtree(directory)
            raise
        return record

    def sheet(self, sheet):
        return read(self.directory(sheet) / "sheet.json")

    @contextmanager
    def edit(self, sheet, revision):
        expected = integer(revision, 0, LIMIT, "Sheet revision")
        with self.lock:
            record = self.sheet(sheet)
            if expected != record["revision"]:
                raise Conflict("The sheet changed. Reopen it before saving again.")
            yield record
            record["revision"] += 1
            record["updated_at"] = timestamp()
            put(self.directory(sheet) / "sheet.json", record)

    def save(self, sheet, revision, changes):
        with self.edit(sheet, revision) as record:
            record["settings"] = settings(record, changes)
        return record

    def add_photo(self, sheet, revision, photo, label, origin=None):
        with self.edit(sheet, revision) as record:
            if photo.shape[:2] != (record["height"], record["width"]):
                raise Invalid("The proof photo must have the same displayed dimensions as the plates.")
            data = images.png(photo)
            hash_value = sha256(data).hexdigest()
            path = self.directory(sheet) / f"photo-{hash_value}.png"
            if not path.exists():
                write(path, data)
            record["photo"] = {"sha256": hash_value, "name": name(label, "Proof photo"), "origin": origin}
        return record

    def plate_paths(self, record):
        directory = self.directory(record["id"])
        return directory / "plate-a.png", directory / "plate-b.png"

    def warm_path(self, record):
        path = self.directory(record["id"]) / record.get("warm_file", "plate-a.png")
        return path if path.exists() else self.plate_paths(record)[0]

    def current_warm(self, record):
        return 255 - images.decode(self.warm_path(record).read_bytes(), plate=True)

    def photo_path(self, record):
        photo = record.get("photo")
        return self.directory(record["id"]) / f'photo-{photo["sha256"]}.png' if photo else None

    def pixels(self, record, with_photo=False):
        a = self.current_warm(record)
        b = 255 - images.decode(self.plate_paths(record)[1].read_bytes(), plate=True)
        photo = self.photo_path(record) if with_photo else None
        return a, b, images.decode(photo.read_bytes()) if photo else None

    def proof_rows(self, sheet):
        paths = self.directory(sheet).glob("proof-*.json")
        rows = [read(path) for path in paths]
        return sorted(rows, key=lambda row: (row["created_at"], row["id"]), reverse=True)

    def reports(self, sheet):
        rows = self.proof_rows(sheet)
        validity = proof_validity(self.sheet(sheet).get("orders", []), rows)
        for row in rows:
            row["valid"], row["valid_reason"] = validity[row["id"]]
        return rows

    def report(self, sheet, report):
        return read(self.directory(sheet) / f"proof-{available_key(report)}.json")

    def save_report(self, sheet, revision, changes, zone, point, title):
        with self.lock:
            record = self.sheet(sheet)
            if integer(revision, 0, LIMIT, "Sheet revision") != record["revision"]:
                raise Conflict("The sheet changed. Open it again before saving this proof.")
            record["settings"] = settings(record, changes)
            if point is not None:
                point = coordinates(point, record["width"], record["height"])
            zone_record = images.locate_zone(record["settings"], zone) if zone is not None else None
            if zone is not None and zone_record is None:
                raise Invalid("That inspection zone is not in the current setup.")
            key = uuid4().hex[:16]
            orders = record.get("orders", [])
            bounds = zone_record["bounds"] if zone_record else [0, 0, record["width"], record["height"]]
            warm = self.current_warm(record)
            x0, y0, x1, y1 = bounds
            warm_file = f"proof-{key}-warm.png"
            write(self.directory(sheet) / warm_file, images.png(warm[y0:y1, x0:x1]))
            taken = len(list(self.directory(sheet).glob("proof-*.json")))
            proof = {"id": key, "title": name(title, "Registration proof"), "created_at": timestamp(),
                     "sheet": record, "zone": zone, "point": point, "zone_bounds": bounds,
                     "warm": warm_file, "seq": taken, "after_seq": len(orders) - 1}
            put(self.directory(sheet) / f"proof-{key}.json", proof)
            return proof

    def apply_order(self, sheet, revision, zone_id, delta):
        if delta not in (-ORDER_STEP, ORDER_STEP):
            raise Invalid(f"A retouch order shifts the warm ink by exactly one step of {ORDER_STEP}.")
        with self.edit(sheet, revision) as record:
            zone = images.locate_zone(record["settings"], zone_id if isinstance(zone_id, str) else "")
            if zone is None:
                raise Invalid("Choose an existing inspection zone as the construction zone.")
            orders = record.setdefault("orders", [])
            key = uuid4().hex[:16]
            warm = images.apply_delta(self.current_warm(record), zone["bounds"], delta)
            warm_file = f"warm-{key}.png"
            write(self.directory(sheet) / warm_file, images.png(255 - warm))
            sign = "+" if delta > 0 else "-"
            orders.append({"id": key, "seq": len(orders), "zone": dict(zone), "delta": delta,
                           "title": f"Retouch {len(orders) + 1} · {zone['name']} · {sign}{ORDER_STEP}",
                           "created_at": timestamp(), "status": "active",
                           "withdrawn_at": None, "resolution": None})
            record["warm_file"] = warm_file
        return record

    def evidences(self, record, proofs=None):
        """In-place signed warm crops from still-valid proofs, oldest first."""
        proofs = self.reports(record["id"]) if proofs is None else proofs
        evidences = []
        for proof in sorted(proofs, key=lambda row: row.get("seq", -1)):
            if not proof.get("valid", True):
                continue
            warm_file = proof.get("warm")
            if not warm_file:
                continue
            path = self.directory(record["id"]) / warm_file
            if not path.exists():
                continue
            bounds = proof.get("zone_bounds") or [0, 0, record["width"], record["height"]]
            evidences.append({"proof": proof, "bounds": bounds,
                              "signed": images.decode(path.read_bytes(), plate=True)})
        return evidences

    def withdraw_order(self, sheet, revision, order_id):
        available_key(order_id)
        with self.lock:
            record = self.sheet(sheet)
            if integer(revision, 0, LIMIT, "Sheet revision") != record["revision"]:
                raise Conflict("The sheet changed. Open it again before withdrawing this order.")
            orders = record.setdefault("orders", [])
            order = next((item for item in orders if item["id"] == order_id), None)
            if order is None:
                raise NotFound("That retouch order could not be found.")
            if order["status"] != "active":
                raise Invalid("That retouch order was already withdrawn.")
            base = 255 - images.decode(self.plate_paths(record)[0].read_bytes(), plate=True)
            old = self.current_warm(record)
            order["status"] = "withdrawn"
            order["withdrawn_at"] = timestamp()
            proofs = self.proof_rows(sheet)
            validity = proof_validity(orders, proofs)
            for proof in proofs:
                proof["valid"], proof["valid_reason"] = validity[proof["id"]]
            evidences = self.evidences(record, proofs)
            warm, resolution = images.resolve_withdrawal(base, old, orders, order["seq"], evidences)
            order["resolution"] = resolution
            warm_file = f"warm-withdraw-{order_id}.png"
            write(self.directory(sheet) / warm_file, images.png(255 - warm))
            record["warm_file"] = warm_file
            record["revision"] += 1
            record["updated_at"] = timestamp()
            put(self.directory(sheet) / "sheet.json", record)
            return record

    def release(self, sheet, zone_id):
        record = self.sheet(sheet)
        zone = images.locate_zone(record["settings"], zone_id) if zone_id else None
        if zone_id and zone is None:
            raise Invalid("That inspection zone is not in the current setup.")
        bounds = zone["bounds"] if zone else [0, 0, record["width"], record["height"]]
        warm = self.current_warm(record)
        proofs = self.reports(sheet)
        covered, per_proof = images.release_coverage(warm, bounds, self.evidences(record, proofs))
        x0, y0, x1, y1 = bounds
        total = (x1 - x0) * (y1 - y0)
        signed = int(covered[y0:y1, x0:x1].sum())
        covers = {proof["id"]: count for proof, count in per_proof}
        result = {"zone": zone, "pixels": total, "covered": signed, "gaps": total - signed,
                  "releasable": signed == total,
                  "proofs": [{"id": proof["id"], "title": proof["title"], "created_at": proof["created_at"],
                              "valid": proof["valid"], "valid_reason": proof["valid_reason"],
                              "covers": covers.get(proof["id"], 0)} for proof in proofs],
                  "orders": [{"id": order["id"], "title": order["title"], "status": order["status"]}
                             for order in record.get("orders", [])]}
        return record, result, covered, bounds

    def release_check(self, sheet, zone_id):
        return self.release(sheet, zone_id)[1]

    def release_mask(self, sheet, zone_id):
        record, _, covered, bounds = self.release(sheet, zone_id)
        overlay = images.release_overlay((record["height"], record["width"]), bounds, covered)
        return images.png(overlay)
