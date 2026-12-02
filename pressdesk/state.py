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

import numpy as np
from werkzeug.exceptions import NotFound

from image_lab.validation import Conflict, Invalid

from . import images, screening

HEX = re.compile(r"#[0-9A-Fa-f]{6}")
KEY = re.compile(r"[0-9a-f]{16}")
LIMIT = 10 ** 9
MARKER_TOLERANCE = 3
DEFAULTS = {"dx": 0, "dy": 0, "threshold": 128, "ink_a": "#d45436",
            "ink_b": "#287f8d", "paper": "#f1e8d6", "zones": []}


def screen_number(value, title, low=0.0, high=screening.FREQ_CAP):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise Invalid(f"{title} must be a number of lines per millimetre.")
    number = float(value)
    if not np.isfinite(number) or not low <= number <= high or number <= 0:
        raise Invalid(f"{title} must be a positive number within the allowed range.")
    return round(number, 4)


def gray_code(value, title):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise Invalid(f"{title} must be a camera gray code.")
    number = float(value)
    if not np.isfinite(number) or not 0 <= number <= 255:
        raise Invalid(f"{title} must be between 0 and 255 DN.")
    return round(number, 3)


def point(value, width, height, title):
    if not isinstance(value, list) or len(value) != 2:
        raise Invalid(f"{title} needs image x and y coordinates.")
    return [integer(value[0], 0, width - 1, title + " X"),
            integer(value[1], 0, height - 1, title + " Y")]


def order_config(record, payload):
    if not isinstance(payload, dict):
        raise Invalid("Send the screen order configuration as an object.")
    warm_range = payload.get("warm_range")
    cool = payload.get("cool")
    if not isinstance(warm_range, list) or len(warm_range) != 2 or not isinstance(cool, dict):
        raise Invalid("Supply the mountable warm range and the two cool frequencies.")
    low = screen_number(warm_range[0], "Warm range low")
    high = screen_number(warm_range[1], "Warm range high")
    if low >= high:
        raise Invalid("The mountable warm range must have a low bound below its high bound.")
    return {
        "warm_range": [low, high],
        "cool": {"left": screen_number(cool.get("left"), "Left cool screen"),
                 "right": screen_number(cool.get("right"), "Right cool screen")},
        "sample_spacing": screening.SAMPLE_SPACING,
        "sample_count": screening.SAMPLE_COUNT,
        "moire_min": screening.MOIRE_MIN,
    }


def order_readings(payload):
    source = payload.get("readings", payload)
    if not isinstance(source, dict):
        raise Invalid("Supply base and five consecutive codes for each band.")
    readings = {}
    for side in ("left", "right"):
        band = source.get(side)
        if not isinstance(band, dict):
            raise Invalid(f"The {side} band needs a gray base and five codes.")
        codes = band.get("codes")
        if not isinstance(codes, list) or len(codes) != screening.SAMPLE_COUNT:
            raise Invalid(f"The {side} band needs exactly {screening.SAMPLE_COUNT} consecutive codes.")
        readings[side] = {"base": gray_code(band.get("base"), f"{side.title()} band gray base"),
                          "codes": [gray_code(value, f"{side.title()} band code {index + 1}")
                                    for index, value in enumerate(codes)]}
    return readings


def order_geometry(record, payload):
    width, height = record["width"], record["height"]
    geometry = payload.get("geometry")
    if not isinstance(geometry, dict):
        raise Invalid("Supply the band rows, base column, sample columns and marker points.")
    rows = geometry.get("rows")
    if not isinstance(rows, dict):
        raise Invalid("Supply the left and right band rows.")
    columns = geometry.get("columns")
    if not isinstance(columns, dict):
        raise Invalid("Supply the base column and the five sample columns.")
    sample_columns = columns.get("samples")
    if not isinstance(sample_columns, list) or len(sample_columns) != screening.SAMPLE_COUNT:
        raise Invalid(f"Supply the {screening.SAMPLE_COUNT} consecutive sample columns.")
    markers = geometry.get("markers")
    if not isinstance(markers, dict):
        raise Invalid("Supply the paper-sample and camera-card marker points.")
    return {
        "rows": {side: integer(rows[side], 0, height - 1, f"{side.title()} band row")
                 for side in ("left", "right")},
        "columns": {"base": integer(columns["base"], 0, width - 1, "Gray base column"),
                    "samples": [integer(value, 0, width - 1, f"Sample column {index + 1}")
                                for index, value in enumerate(sample_columns)]},
        "markers": {"paper": point(markers["paper"], width, height, "Paper sample marker"),
                    "camera": point(markers["camera"], width, height, "Camera card marker")},
    }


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
                  "settings": DEFAULTS, "photo": None}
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

    def photo_path(self, record):
        photo = record.get("photo")
        return self.directory(record["id"]) / f'photo-{photo["sha256"]}.png' if photo else None

    def pixels(self, record, with_photo=False):
        a, b = [255 - images.decode(path.read_bytes(), plate=True) for path in self.plate_paths(record)]
        photo = self.photo_path(record) if with_photo else None
        return a, b, images.decode(photo.read_bytes()) if photo else None

    def reports(self, sheet):
        paths = self.directory(sheet).glob("proof-*.json")
        rows = [read(path) for path in paths]
        return sorted(rows, key=lambda row: (row["created_at"], row["id"]), reverse=True)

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
            if zone is not None and images.locate_zone(record["settings"], zone) is None:
                raise Invalid("That inspection zone is not in the current setup.")
            key = uuid4().hex[:16]
            proof = {"id": key, "title": name(title, "Registration proof"), "created_at": timestamp(),
                     "sheet": record, "zone": zone, "point": point}
            put(self.directory(sheet) / f"proof-{key}.json", proof)
            return proof

    def order_path(self, sheet, order):
        return self.directory(sheet) / f"order-{available_key(order)}.json"

    def orders(self, sheet):
        rows = [read(path) for path in self.directory(sheet).glob("order-*.json")]
        return sorted(rows, key=lambda row: (row["updated_at"], row["id"]), reverse=True)

    def order(self, sheet, order):
        path = self.order_path(sheet, order)
        if not path.exists():
            raise NotFound("That screen order could not be found.")
        return read(path)

    def save_order(self, sheet, revision, document):
        key = uuid4().hex[:16]
        with self.edit(sheet, revision) as record:
            analysis = document["analysis"]
            order = {
                "id": key,
                "title": name(document.get("title"), "Screen selection order"),
                "created_at": timestamp(),
                "updated_at": timestamp(),
                "config": document["config"],
                "geometry": document["geometry"],
                "readings": document["readings"],
                "analysis": analysis,
                "chosen_warm": analysis.get("chosen_warm"),
                "commitment": analysis.get("commitment"),
                "status": analysis["status"],
                "mounted_warm": None,
                "verifications": [],
                "photo": record.get("photo"),
            }
            markers = document.get("markers")
            if markers is not None:
                if not isinstance(markers, dict) or "paper" not in markers or "camera" not in markers:
                    raise Invalid("Store the original RGB of both camera card markers.")
                order["marker_rgb"] = {
                    "paper": [integer(value, 0, 255, "Paper marker channel") for value in markers["paper"]],
                    "camera": [integer(value, 0, 255, "Camera marker channel") for value in markers["camera"]],
                }
            put(self.order_path(sheet, key), order)
        return self.order(sheet, key)

    def read_photo_points(self, sheet, geometry):
        record = self.sheet(sheet)
        photo_path = self.photo_path(record)
        if photo_path is None:
            raise Invalid("Add a proof photo before reading camera codes.")
        photo = images.decode(photo_path.read_bytes())
        points = []
        for side in ("left", "right"):
            row = geometry["rows"][side]
            points.append([geometry["columns"]["base"], row])
            for column in geometry["columns"]["samples"]:
                points.append([column, row])
        points.extend([geometry["markers"]["paper"], geometry["markers"]["camera"]])
        result = {}
        for index, (x, y) in enumerate(points):
            pixel = [int(value) for value in photo[y, x]]
            gray = round(float(photo[y, x].mean()), 1)
            result[f"{x},{y}"] = {"rgb": pixel, "gray": gray}
        return result

    def marker_rgb(self, sheet, geometry):
        record = self.sheet(sheet)
        photo_path = self.photo_path(record)
        if photo_path is None:
            raise Invalid("Add a proof photo before reading the camera card markers.")
        photo = images.decode(photo_path.read_bytes())
        markers = geometry["markers"]
        return {label: [int(value) for value in photo[markers[label][1], markers[label][0]]]
                for label in ("paper", "camera")}

    def verify_order(self, sheet, order_id, payload):
        order = self.order(sheet, order_id)
        record = self.sheet(sheet)
        if self.photo_path(record) is None:
            raise Invalid("Add the independent new proof photo before verifying the order.")
        mounted = screen_number(payload.get("mounted_warm"), "Mounted warm screen")
        low, high = order["config"]["warm_range"]
        if not low <= mounted <= high:
            raise Invalid("The mounted warm screen is outside the mountable range.")
        readings = order_readings(payload)
        geometry = order["geometry"]
        current_markers = self.marker_rgb(sheet, geometry)
        original = order.get("marker_rgb")
        if not original:
            raise Invalid("This order has no original camera card markers to compare against.")
        details = {}
        marker_ok = True
        for label in ("paper", "camera"):
            expected = original[label]
            actual = current_markers[label]
            delta = [abs(a - b) for a, b in zip(actual, expected)]
            details[label] = {"expected": expected, "actual": actual,
                              "max_delta": max(delta), "match": max(delta) <= MARKER_TOLERANCE}
            marker_ok = marker_ok and details[label]["match"]
        verdict = screening.verify(order["config"], readings, (marker_ok, details),
                                   mounted, order.get("commitment") or {})
        entry = {"id": uuid4().hex[:16], "created_at": timestamp(),
                 "mounted_warm": mounted, "marker_check": details,
                 "readings": readings, "verdict": verdict["verdict"],
                 "reasons": verdict["reasons"], "analysis": verdict["analysis"],
                 "photo": record.get("photo")}
        order["verifications"].append(entry)
        order["mounted_warm"] = mounted
        order["updated_at"] = timestamp()
        put(self.order_path(sheet, order_id), order)
        return entry
