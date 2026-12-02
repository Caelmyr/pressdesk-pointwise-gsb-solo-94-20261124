"""Frame work-card reading and single straight guide-rail work-order engine.

A press-run proof photo carries a machine frame work card. Three measuring
stations are equidistant along the paper direction (0, 40 and 80 mm). At every
station the card encodes a clearance window with a lower and an upper code.
A code plate is a grayscale RGB pixel whose three channels must be equal; its
value converts to a cross-sheet millimetre position with ``(code - 40) / 40``.
The measurable range is 0 to 4 mm; code 240 means the target is covered and the
reading is pending, never a spacing.

The machine locks one straight rail. Its two ends are independently adjustable
over 0 to 4 mm, may differ by at most 2 mm, and the middle station must be the
mean of the ends, so every feasible lock is a point (front, rear) inside a
convex polygon. Two delivery limits are registered with the run card: the front
station must be at most 0.50 mm for the direct read-mark mouth and the rear
station must be at least 3.50 mm for the direct hand-over tongue.
"""

from dataclasses import dataclass, field

# Original photo coordinates for the three equidistant stations.
STATION_COLUMNS = (20, 60, 100)
LOWER_ROW = 23
UPPER_ROW = 38
RAIL_ROW = 58
STATION_MM = (0.0, 40.0, 80.0)
STATION_NAMES = ("front", "middle", "rear")

# Frame reference marks: column, row, exact original RGB.
FRAME_MARKS = (
    {"name": "frame-mark-left", "x": 12, "y": 75, "rgb": (170, 64, 72)},
    {"name": "frame-mark-right", "x": 108, "y": 75, "rgb": (56, 124, 178)},
)

CODE_BASE = 40
CODE_STEP = 40
CODE_COVERED = 240
MM_MIN = 0.0
MM_MAX = 4.0
END_SPAN_MAX = 2.0
FRONT_DIRECT_LIMIT = 0.50   # front station <= this enters the read-mark mouth
REAR_DIRECT_LIMIT = 3.50    # rear station >= this drops into the hand-over slot
EPS = 1e-9
SNAP_EPS = 1e-6


class RejectCard(Exception):
    """Hard rejection: a loose pin, a wrong label or a broken commitment."""


class PendingCard(Exception):
    """The photograph is incomplete: a required target is covered or out of frame."""


@dataclass
class CodeReading:
    code: int | None = None          # grayscale code, None when pending/invalid
    mm: float | None = None
    state: str = "valid"             # valid | covered | out_of_frame | mismatched_channels | out_of_range
    rgb: tuple | None = None
    reason: str = ""


@dataclass
class StationWindow:
    station: str
    travel_mm: float
    column: int
    lower: CodeReading
    upper: CodeReading
    low_mm: float | None = None
    high_mm: float | None = None
    state: str = "window"            # window | pending
    reason: str = ""


@dataclass
class TierResult:
    tier: str
    direct_ports: list
    feasible: bool
    polygon: list = field(default_factory=list)
    lock: dict | None = None
    slack_mm: float | None = None


def read_code(photo, x, y, what):
    """Read one code plate at original photo coordinates."""
    height, width = photo.shape[:2]
    reading = CodeReading()
    if not (0 <= x < width and 0 <= y < height):
        reading.state = "out_of_frame"
        reading.reason = f"{what} at ({x}, {y}) is outside the photo frame."
        return reading
    pixel = tuple(int(v) for v in photo[y, x][:3])
    reading.rgb = pixel
    if pixel[0] != pixel[1] or pixel[1] != pixel[2]:
        reading.state = "mismatched_channels"
        reading.reason = (f"{what} at ({x}, {y}) has RGB {pixel}; the three channels "
                          "must carry the same grayscale code.")
        return reading
    code = pixel[0]
    if code == CODE_COVERED:
        reading.state = "covered"
        reading.reason = f"{what} at ({x}, {y}) reads 240, so the target is covered and pending."
        return reading
    mm = (code - CODE_BASE) / CODE_STEP
    if not (MM_MIN <= mm <= MM_MAX):
        reading.state = "out_of_range"
        reading.code = code
        reading.mm = mm
        reading.reason = (f"{what} at ({x}, {y}) has code {code}, which maps to {mm:.3f} mm; "
                          "only 0 to 4 mm (codes 40 to 200) is a valid spacing.")
        return reading
    reading.code = code
    reading.mm = mm
    return reading


def check_frame_marks(photo):
    """Validate the two frame reference marks. Raises on reject/pending."""
    height, width = photo.shape[:2]
    out_of_frame = []
    for mark in FRAME_MARKS:
        x, y = mark["x"], mark["y"]
        if not (0 <= x < width and 0 <= y < height):
            out_of_frame.append(f'{mark["name"]} ({x}, {y})')
            continue
        pixel = tuple(int(v) for v in photo[y, x][:3])
        if pixel != mark["rgb"]:
            raise RejectCard(
                f'{mark["name"]} at ({x}, {y}) must be RGB {mark["rgb"]} but reads {pixel}; '
                "wrong frame label, the card is rejected.")
    if out_of_frame:
        raise PendingCard("Frame mark out of frame: " + ", ".join(out_of_frame) +
                          ". Reshoot with the whole frame card visible.")


def read_station_windows(photo):
    """Read the lower/upper clearance code pair for every station."""
    windows = []
    for name, travel_mm, column in zip(STATION_NAMES, STATION_MM, STATION_COLUMNS):
        lower = read_code(photo, column, LOWER_ROW, f"{name} lower clearance code")
        upper = read_code(photo, column, UPPER_ROW, f"{name} upper clearance code")
        window = StationWindow(name, travel_mm, column, lower, upper)
        bad = next((r for r in (lower, upper) if r.state in {"mismatched_channels", "out_of_range"}), None)
        if bad is not None:
            raise RejectCard(bad.reason)
        pending = next((r for r in (lower, upper) if r.state in {"covered", "out_of_frame"}), None)
        if pending is not None or lower.mm is None or upper.mm is None:
            window.state = "pending"
            window.reason = ("A required clearance code is covered or out of frame at the "
                             f"{name} station; its window cannot be guessed from a neighbour.")
            windows.append(window)
            continue
        if lower.mm > upper.mm + EPS:
            raise RejectCard(
                f"{name} station lower clearance {lower.mm:.3f} mm exceeds the upper "
                f"{upper.mm:.3f} mm; the work card is mislabelled.")
        window.low_mm, window.high_mm = lower.mm, upper.mm
        windows.append(window)
    return windows


def _clip(polygon, a, b, c):
    """Intersect a convex polygon with the half-plane a*x + b*y <= c (Sutherland-Hodgman)."""
    if not polygon:
        return polygon
    result = []
    previous = polygon[-1]
    previous_inside = a * previous[0] + b * previous[1] <= c + EPS
    for current in polygon:
        inside = a * current[0] + b * current[1] <= c + EPS
        if inside != previous_inside:
            t = (c - (a * previous[0] + b * previous[1])) / (
                a * (current[0] - previous[0]) + b * (current[1] - previous[1]))
            result.append((previous[0] + t * (current[0] - previous[0]),
                           previous[1] + t * (current[1] - previous[1])))
        if inside:
            result.append(current)
        previous, previous_inside = current, inside
    return result


def feasible_polygon(windows, direct_ports=()):
    """Return the convex (front, rear) lock polygon satisfying every window.

    Station positions along the straight rail are F at the front, (F+R)/2 at
    the middle and R at the rear. Each known clearance window adds two linear
    half-planes, and the machine geometry adds the 0 to 4 mm and 2 mm span box.
    Direct delivery commitments add the registered front/rear limit planes.
    """
    polygon = [(MM_MIN, MM_MIN), (MM_MAX, MM_MIN), (MM_MAX, MM_MAX), (MM_MIN, MM_MAX)]
    # End span at most 2 mm: -2 <= R - F <= 2.
    polygon = _clip(polygon, -1.0, 1.0, END_SPAN_MAX)
    polygon = _clip(polygon, 1.0, -1.0, END_SPAN_MAX)
    coefficients = (
        (1.0, 0.0),       # front station = F
        (0.5, 0.5),       # middle station = (F + R) / 2
        (0.0, 1.0),       # rear station = R
    )
    for window, (a, b) in zip(windows, coefficients):
        if window.state != "window":
            continue
        polygon = _clip(polygon, a, b, window.high_mm)
        polygon = _clip(polygon, -a, -b, -window.low_mm)
    if "front" in direct_ports:
        polygon = _clip(polygon, 1.0, 0.0, FRONT_DIRECT_LIMIT)
    if "rear" in direct_ports:
        polygon = _clip(polygon, 0.0, -1.0, -REAR_DIRECT_LIMIT)
    return polygon


def polygon_area(polygon):
    if len(polygon) < 3:
        return 0.0
    return abs(sum(x0 * y1 - y0 * x1 for (x0, y0), (x1, y1)
                   in zip(polygon, polygon[1:] + polygon[:1]))) / 2.0


def centroid(polygon):
    """Area centroid of a convex polygon; vertex mean for a degenerate one."""
    area = polygon_area(polygon)
    if area <= EPS:
        return tuple(sum(point[i] for point in polygon) / len(polygon) for i in (0, 1))
    twice = 0.0
    moments = [0.0, 0.0]
    for (x0, y0), (x1, y1) in zip(polygon, polygon[1:] + polygon[:1]):
        cross = x0 * y1 - y0 * x1
        twice += cross
        moments[0] += (x0 + x1) * cross
        moments[1] += (y0 + y1) * cross
    return (moments[0] / (3 * twice), moments[1] / (3 * twice))


def minimum_slack(point, windows, direct_ports):
    """Smallest signed margin (mm) from a lock to every active bound."""
    front, rear = point
    positions = (front, (front + rear) / 2.0, rear)
    margins = []
    for window, position in zip(windows, positions):
        if window.state == "window":
            margins.extend((position - window.low_mm, window.high_mm - position))
    if "front" in direct_ports:
        margins.append(FRONT_DIRECT_LIMIT - front)
    if "rear" in direct_ports:
        margins.append(rear - REAR_DIRECT_LIMIT)
    margins.extend((front - MM_MIN, MM_MAX - front, rear - MM_MIN, MM_MAX - rear,
                    END_SPAN_MAX - abs(rear - front)))
    return min(margins)


def _rounded_lock(point, windows, direct_ports):
    """Round the lock to 0.01 mm while staying inside every bound."""
    front, rear = point
    for decimals in (2, 3, 4):
        lock = (round(front, decimals), round(rear, decimals))
        if minimum_slack(lock, windows, direct_ports) >= -SNAP_EPS:
            return lock
    return front, rear


def evaluate_tier(windows, tier, direct_ports):
    polygon = feasible_polygon(windows, direct_ports)
    result = TierResult(tier, list(direct_ports), bool(polygon), polygon)
    if not polygon:
        return result
    point = centroid(polygon)
    lock = _rounded_lock(point, windows, direct_ports)
    result.lock = {"front_mm": lock[0], "rear_mm": lock[1],
                   "middle_mm": (lock[0] + lock[1]) / 2.0}
    result.slack_mm = minimum_slack(lock, windows, direct_ports)
    return result


def pairwise_compatibility(windows):
    """Check whether each station pair alone shares a straight rail."""
    pairs = (("front", "middle", (0, 1)), ("front", "rear", (0, 2)),
             ("middle", "rear", (1, 2)))
    rows = []
    for left, right, indices in pairs:
        selected = [windows[i] for i in indices]
        if any(window.state != "window" for window in selected):
            rows.append({"pair": [left, right], "feasible": None,
                         "reason": "A station window is pending, so the pair cannot be judged."})
            continue
        polygon = feasible_polygon(selected)
        rows.append({"pair": [left, right], "feasible": bool(polygon),
                     "reason": "One straight rail passes both clearance windows." if polygon
                     else "Even these two stations cannot share one straight rail."})
    return rows


def choose_lock(windows):
    """Decide the lock and direct-delivery commitments for a complete card.

    Returns (status, tiers, chosen) where status is ``ready`` when at least one
    delivery mouth can be kept direct, or ``manual`` when a rail exists but no
    direct commitment is possible.
    """
    tiers = [
        evaluate_tier(windows, "both", ("front", "rear")),
        evaluate_tier(windows, "front", ("front",)),
        evaluate_tier(windows, "rear", ("rear",)),
        evaluate_tier(windows, "none", ()),
    ]
    chosen = next((tier for tier in tiers if tier.feasible), None)
    status = "ready" if chosen is not None and chosen.direct_ports else "manual"
    return status, tiers, chosen


def window_payload(window):
    return {
        "station": window.station,
        "travel_mm": window.travel_mm,
        "column": window.column,
        "state": window.state,
        "reason": window.reason,
        "lower": {"code": window.lower.code, "mm": window.lower.mm, "state": window.lower.state,
                  "rgb": list(window.lower.rgb) if window.lower.rgb else None, "reason": window.lower.reason},
        "upper": {"code": window.upper.code, "mm": window.upper.mm, "state": window.upper.state,
                  "rgb": list(window.upper.rgb) if window.upper.rgb else None, "reason": window.upper.reason},
        "window_mm": [window.low_mm, window.high_mm] if window.state == "window" else None,
    }


def tier_payload(tier):
    return {
        "tier": tier.tier,
        "direct_ports": tier.direct_ports,
        "feasible": tier.feasible,
        "lock": tier.lock,
        "slack_mm": None if tier.slack_mm is None else round(tier.slack_mm, 4),
        "polygon": [[round(x, 4), round(y, 4)] for x, y in tier.polygon],
    }


def analyze_sample_photo(photo):
    """Full sample-card analysis. Never raises for pending windows; hard card
    faults raise RejectCard and incomplete cards raise PendingCard."""
    check_frame_marks(photo)
    windows = read_station_windows(photo)
    payload = {"frame_marks": [
        {"name": mark["name"], "x": mark["x"], "y": mark["y"], "rgb": list(mark["rgb"]), "state": "ok"}
        for mark in FRAME_MARKS], "stations": [window_payload(w) for w in windows]}
    if any(w.state != "window" for w in windows):
        payload.update({
            "status": "pending",
            "headline": "待补：实测净空缺测，不能给三站机长单。",
            "pairs": pairwise_compatibility(windows),
            "tiers": [],
            "lock": None,
            "commitments": {"front_direct": False, "rear_direct": False, "direct_ports": []},
        })
        return payload
    status, tiers, chosen = choose_lock(windows)
    payload["pairs"] = pairwise_compatibility(windows)
    payload["tiers"] = [tier_payload(tier) for tier in tiers]
    if chosen is None:
        payload.update({
            "status": "no_rail",
            "headline": "三站无一根直导轨可通：每两站合得上也不给开机长单。",
            "lock": None,
            "commitments": {"front_direct": False, "rear_direct": False, "direct_ports": []},
        })
        return payload
    direct_ports = chosen.direct_ports
    if len(direct_ports) == 2:
        headline = "可直接交读标口和交接舌。"
    elif direct_ports == ["front"]:
        headline = "可直接交读标口，后部须退回人工交纸槽。"
    elif direct_ports == ["rear"]:
        headline = "可直接出交接舌，前部须退回人工读标口。"
    else:
        headline = "有一根直导轨可通，但两道直交口都保不住，整单退回人工。"
    payload.update({
        "status": status,
        "headline": headline,
        "lock": chosen.lock,
        "slack_mm": round(chosen.slack_mm, 4),
        "commitments": {
            "front_direct": "front" in direct_ports,
            "rear_direct": "rear" in direct_ports,
            "direct_ports": direct_ports,
            "front_limit_mm": FRONT_DIRECT_LIMIT,
            "rear_limit_mm": REAR_DIRECT_LIMIT,
        },
    })
    return payload


def read_rail_codes(photo):
    """Read the actual installed rail code plates at the three stations."""
    readings = []
    for name, travel_mm, column in zip(STATION_NAMES, STATION_MM, STATION_COLUMNS):
        reading = read_code(photo, column, RAIL_ROW, f"{name} installed rail code")
        readings.append({"station": name, "travel_mm": travel_mm, "column": column,
                         "code": reading.code, "mm": reading.mm, "state": reading.state,
                         "rgb": list(reading.rgb) if reading.rgb else None, "reason": reading.reason})
    return readings


def verify_install_photo(photo, order):
    """Verify a separately shot installed-rail photo against a saved order."""
    check_frame_marks(photo)
    readings = read_rail_codes(photo)
    hard = next((r for r in readings if r["state"] in {"mismatched_channels", "out_of_range"}), None)
    if hard is not None:
        raise RejectCard(hard["reason"])
    missing = next((r for r in readings if r["state"] in {"covered", "out_of_frame"}), None)
    if missing is not None:
        raise PendingCard(
            f'{missing["station"]} installed rail code at ({missing["column"]}, {RAIL_ROW}) is '
            f'{missing["state"]}; a reshoot is required and the middle station can never be back-calculated.')
    front, middle, rear = (r["mm"] for r in readings)
    checks = []
    # One straight rail: ends within 0..4 mm, span <= 2 mm, middle is the true mean.
    straight = (abs(2 * middle - (front + rear)) <= SNAP_EPS
                and MM_MIN - SNAP_EPS <= front <= MM_MAX + SNAP_EPS
                and MM_MIN - SNAP_EPS <= rear <= MM_MAX + SNAP_EPS
                and abs(rear - front) <= END_SPAN_MAX + SNAP_EPS)
    checks.append({"name": "straight_rail", "passed": straight,
                   "detail": f"codes map to front {front:.3f}, middle {middle:.3f}, rear {rear:.3f} mm; "
                             f"2*middle - (front+rear) = {2 * middle - front - rear:+.4f} mm"})
    if not straight:
        raise RejectCard("Loose pin or bent rail: the three installed codes are not one straight rail "
                         "(middle must equal the mean of the two ends, span at most 2 mm).")
    # Each real station must enter the window saved on the original order.
    windows = []
    for saved, position in zip(order["analysis"]["stations"], (front, middle, rear)):
        low, high = saved["window_mm"]
        inside = low - SNAP_EPS <= position <= high + SNAP_EPS
        checks.append({"name": f"{saved['station']}_window", "passed": inside,
                       "detail": f"installed {position:.3f} mm vs window [{low:.3f}, {high:.3f}] mm"})
        windows.append(inside)
    if not all(windows):
        raise RejectCard("The installed rail leaves at least one station outside its original clearance window.")
    # Every mouth promised as direct on the original order must still be in limit.
    commitments = order["commitments"]
    if commitments["front_direct"]:
        ok = front <= FRONT_DIRECT_LIMIT + SNAP_EPS
        checks.append({"name": "front_read_mark_limit", "passed": ok,
                       "detail": f"front {front:.3f} mm <= {FRONT_DIRECT_LIMIT:.2f} mm"})
        if not ok:
            raise RejectCard("The read-mark mouth was promised direct but the front station is past its limit.")
    if commitments["rear_direct"]:
        ok = rear >= REAR_DIRECT_LIMIT - SNAP_EPS
        checks.append({"name": "rear_hand_over_limit", "passed": ok,
                       "detail": f"rear {rear:.3f} mm >= {REAR_DIRECT_LIMIT:.2f} mm"})
        if not ok:
            raise RejectCard("The hand-over tongue was promised direct but the rear station is below its limit.")
    return {
        "status": "released",
        "headline": "回照合格：仍是一根直导轨，三站都在原净空窗口内，承诺直交口仍在限位内，放行。",
        "rail_codes": readings,
        "actual_lock": {"front_mm": front, "middle_mm": middle, "rear_mm": rear},
        "checks": checks,
    }
