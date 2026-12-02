"""Moiré beat analysis for picking one warm screen across two cool bands.

Physical model
--------------
Each local band prints one warm screen (a single actual line frequency ``w``
for the whole warm plate) over a cool screen with a fixed band frequency
``c``.  Same-direction screens beat on paper at the true moiré frequency

    f = |w - c|          (lines per millimetre)

The camera samples the band every 1/8 mm, i.e. at 8 samples/mm.  Frequencies
above the 4 lines/mm Nyquist frequency fold back, so the angular step seen in
the five sampled codes only reveals the observed frequency

    g = min(f mod 8, 8 - f mod 8),        0 <= g <= 4

The folded camera frequency must never be mistaken for the on-paper beat.

Band j (j = 0..4) is expected to read

    y_j = B + A * cos(2*pi*f*j/8 + phi) = B + A * cos(pi*g*j/4 + phi)

with the band base code B, amplitude A in 35..45 DN and unknown phase phi.
Camera linear gray codes may be half codes, so residuals within one half code
are accepted.  A band is only committable when its true beat f >= 4 lines/mm.
"""

import math

import numpy as np

SAMPLE_SPACING = 1.0 / 8.0
SAMPLE_RATE = 8.0
NYQUIST = 4.0
SAMPLE_COUNT = 5
MOIRE_MIN = 4.0
AMP_LOW = 35.0
AMP_HIGH = 45.0
CODE_MIN = 0.0
CODE_MAX = 255.0
FIT_TOLERANCE = 0.5          # half-code quantization, DN
G_GRID_STEP = 0.0025
G_CLUSTER = 0.05
W_TOLERANCE = 0.01
FREQ_CAP = 400.0

# Machine-readable reason codes, shared with the front end.
PENDING = "pending"
REJECT = "reject"
ISSUE = "issue"
PASS = "pass"

CLIPPED = "clipped"
UNREADABLE = "unreadable"
NO_FIT = "no_fit"
AMBIGUOUS = "ambiguous"
NO_COMMON_SCREEN = "no_common_screen"
PURPOSE_EXCLUDED = "purpose_excluded"
MIXED_POSSIBILITIES = "mixed_possibilities"
MARKER_MISMATCH = "marker_mismatch"
MOUNTED_SCREEN_UNEXPLAINED = "mounted_screen_unexplained"
COMMITMENT_NOT_GUARANTEED = "commitment_not_guaranteed"

REASON_TEXT = {
    CLIPPED: "Key code is clipped at the camera limit; reshoot the band.",
    UNREADABLE: "A key gray code is missing or unreadable; supplement the proof.",
    NO_FIT: "No cosine beat with amplitude 35-45 DN explains the five codes.",
    AMBIGUOUS: "More than one folded beat frequency fits the codes; supplement the proof.",
    NO_COMMON_SCREEN: "No single warm screen inside the mountable range explains both bands.",
    PURPOSE_EXCLUDED: "Every screen still possible fails the 4 lines/mm moiré commitment.",
    MIXED_POSSIBILITIES: "Both committable and failing realities remain possible; supplement the proof.",
    MARKER_MISMATCH: "New proof marker RGB does not match the original camera card markers.",
    MOUNTED_SCREEN_UNEXPLAINED: "The mounted warm screen does not explain the new proof readings.",
    COMMITMENT_NOT_GUARANTEED: "A still-possible screen fails a band this order committed to keep.",
}


def native(value):
    """Convert numpy scalars into plain JSON-friendly Python values."""
    if isinstance(value, (np.floating, float)):
        return round(float(value), 6)
    if isinstance(value, (np.integer, int)):
        return int(value)
    return value


def read_number(value, title):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{title} must be a number.")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{title} must be finite.")
    return number


def validate_code(value, title):
    number = read_number(value, title)
    if not CODE_MIN <= number <= CODE_MAX:
        raise ValueError(f"{title} must be a camera code from 0 to 255 DN.")
    return number


def fold(frequency):
    """Fold a true on-paper frequency into the observed 0..4 cycles/sample band."""
    remainder = abs(frequency) % SAMPLE_RATE
    return min(remainder, SAMPLE_RATE - remainder)


def fit_band(base, codes, amp_low=AMP_LOW, amp_high=AMP_HIGH):
    """Fit B (fixed at the measured base) and A, phi and the folded g.

    Returns a JSON-friendly report with status ok / clipped / unreadable /
    no_fit / ambiguous and every surviving fit.
    """
    report = {"status": "ok", "fits": [], "base": None, "codes": []}
    try:
        base_value = validate_code(base, "Band gray base")
        code_values = [validate_code(value, f"Band code {index + 1}")
                       for index, value in enumerate(codes)]
    except ValueError as exc:
        report["status"] = UNREADABLE
        report["reasons"] = [str(exc)]
        return report
    report["base"] = base_value
    report["codes"] = code_values
    if len(code_values) != SAMPLE_COUNT:
        report["status"] = UNREADABLE
        report["reasons"] = [f"Each band needs exactly {SAMPLE_COUNT} consecutive codes."]
        return report
    if base_value <= CODE_MIN or base_value >= CODE_MAX or \
            any(value <= CODE_MIN or value >= CODE_MAX for value in code_values):
        report["status"] = CLIPPED
        report["reasons"] = [REASON_TEXT[CLIPPED]]
        return report

    positions = np.arange(SAMPLE_COUNT, dtype=float)
    observed = np.array(code_values, dtype=float) - base_value
    candidates = []
    for g in np.arange(0.0, NYQUIST + G_GRID_STEP / 2, G_GRID_STEP):
        theta = math.pi * g * positions / 4.0
        matrix = np.column_stack((np.cos(theta), np.sin(theta)))
        p, q = np.linalg.lstsq(matrix, observed, rcond=None)[0]
        amplitude = math.hypot(float(p), float(q))
        if not amp_low <= amplitude <= amp_high:
            continue
        predicted = matrix @ np.array([p, q])
        residual = observed - predicted
        worst = float(np.max(np.abs(residual)))
        if worst > FIT_TOLERANCE:
            continue
        phase = math.atan2(-float(q), float(p))
        candidates.append({"g": float(g), "amplitude": amplitude, "phase": phase,
                           "max_residual": worst,
                           "rms": float(np.sqrt(np.mean(residual ** 2))),
                           "predicted": [round(base_value + value, 3) for value in predicted]})
    if not candidates:
        report["status"] = NO_FIT
        report["reasons"] = [REASON_TEXT[NO_FIT]]
        return report

    # Cluster neighbouring grid points that describe the same spectral peak.
    clusters = []
    for candidate in sorted(candidates, key=lambda item: item["g"]):
        if clusters and abs(candidate["g"] - clusters[-1][-1]["g"]) <= G_CLUSTER:
            clusters[-1].append(candidate)
        else:
            clusters.append([candidate])
    fits = []
    for cluster in clusters:
        best = min(cluster, key=lambda item: item["max_residual"])
        fits.append({key: native(value) for key, value in best.items()})
    report["fits"] = fits
    if len(fits) > 1:
        report["status"] = AMBIGUOUS
        report["reasons"] = [REASON_TEXT[AMBIGUOUS]]
    return report


def alias_frequencies(g, cap):
    """All true beat frequencies f whose folded image is the observed g."""
    values = {round(abs(g), 6)}
    k = 1
    while SAMPLE_RATE * k - g <= cap:
        values.add(round(SAMPLE_RATE * k + g, 6))
        if g > 0:
            values.add(round(SAMPLE_RATE * k - g, 6))
        k += 1
    return sorted(values)


def candidate_screens(fit, cool, warm_low, warm_high):
    """Warm screens in the mountable range consistent with one band fit."""
    cool = float(cool)
    cap = cool + warm_high
    rows = []
    seen = set()
    for fit_row in fit["fits"]:
        g = fit_row["g"]
        for beat in alias_frequencies(g, cap):
            for screen in (cool + beat, abs(cool - beat)):
                if not warm_low - W_TOLERANCE <= screen <= warm_high + W_TOLERANCE:
                    continue
                screen = round(min(warm_high, max(warm_low, screen)), 4)
                key = round(screen / W_TOLERANCE) * W_TOLERANCE
                if key in seen:
                    continue
                seen.add(key)
                true_beat = abs(screen - cool)
                rows.append({"warm": screen, "cool": cool, "beat": round(true_beat, 4),
                             "observed_g": g, "delivers": true_beat >= MOIRE_MIN - 1e-9})
    return sorted(rows, key=lambda row: row["warm"])


def _screen_keys(rows):
    return {round(row["warm"] / W_TOLERANCE) for row in rows}


def analyze(config, readings):
    """Full two-band analysis.

    config: warm_range [low, high], cool {"left", "right"} frequencies.
    readings: {"left": {"base", "codes"}, "right": {...}}.
    """
    try:
        warm_low = read_number(config["warm_range"][0], "Warm range low")
        warm_high = read_number(config["warm_range"][1], "Warm range high")
        cool_left = read_number(config["cool"]["left"], "Left cool frequency")
        cool_right = read_number(config["cool"]["right"], "Right cool frequency")
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else "Supply the warm range and both cool frequencies."
        return {"status": REJECT, "reasons": [message], "bands": {}, "common_screens": []}
    if not 0 < warm_low < warm_high <= FREQ_CAP or warm_low >= warm_high:
        return {"status": REJECT, "reasons": ["Warm range needs 0 < low < high."], "bands": {},
                "common_screens": []}
    if not 0 < cool_left <= FREQ_CAP or not 0 < cool_right <= FREQ_CAP:
        return {"status": REJECT, "reasons": ["Cool screen frequencies must be positive."], "bands": {},
                "common_screens": []}

    bands = {}
    pending_reasons = []
    reject_reasons = []
    for side, cool in (("left", cool_left), ("right", cool_right)):
        payload = readings.get(side, {})
        fit = fit_band(payload.get("base"), payload.get("codes", []))
        fit["cool"] = cool
        fit["candidates"] = candidate_screens(fit, cool, warm_low, warm_high) if fit["status"] == "ok" else []
        bands[side] = fit
        if fit["status"] in (CLIPPED, UNREADABLE, AMBIGUOUS):
            pending_reasons.append(f"{side.title()} band: " + " ".join(fit["reasons"]))
        elif fit["status"] == NO_FIT:
            reject_reasons.append(f"{side.title()} band: " + " ".join(fit["reasons"]))

    if reject_reasons:
        return {"status": REJECT, "reasons": reject_reasons, "bands": bands, "common_screens": []}
    if pending_reasons:
        return {"status": PENDING, "reasons": pending_reasons, "bands": bands, "common_screens": []}

    left_rows, right_rows = bands["left"]["candidates"], bands["right"]["candidates"]
    common_keys = sorted(_screen_keys(left_rows) & _screen_keys(right_rows))
    common = []
    for key in common_keys:
        warm = round(key * W_TOLERANCE, 4)
        left = next(row for row in left_rows if round(row["warm"] / W_TOLERANCE) == key)
        right = next(row for row in right_rows if round(row["warm"] / W_TOLERANCE) == key)
        common.append({"warm": warm,
                       "left_beat": left["beat"], "left_delivers": left["delivers"],
                       "right_beat": right["beat"], "right_delivers": right["delivers"],
                       "kept_bands": [side for side, row in (("left", left), ("right", right))
                                      if row["delivers"]]})
    if not common:
        return {"status": REJECT, "reasons": [REASON_TEXT[NO_COMMON_SCREEN]], "bands": bands,
                "common_screens": [], "warm_range": [warm_low, warm_high],
                "cool": {"left": cool_left, "right": cool_right}}

    guaranteed = {"left", "right"}
    for row in common:
        guaranteed &= set(row["kept_bands"])
    max_kept = max(len(row["kept_bands"]) for row in common)
    if max_kept == 0:
        return {"status": REJECT, "reasons": [REASON_TEXT[PURPOSE_EXCLUDED]], "bands": bands,
                "common_screens": common, "warm_range": [warm_low, warm_high],
                "cool": {"left": cool_left, "right": cool_right}}

    # Prefer the screen keeping the most bands, then the strongest minimum
    # margin, then the lower frequency, so the choice is deterministic.
    best_rows = [row for row in common if len(row["kept_bands"]) == max_kept]
    def margin(row):
        return min((row[f"{side}_beat"] - MOIRE_MIN) for side in row["kept_bands"])
    chosen = sorted(best_rows, key=lambda row: (-margin(row), row["warm"]))[0]
    # Bands kept by every screen that keeps anything are guaranteed.  Screens
    # failing every band are bad realities, never selectable or committable.
    productive = [set(row["kept_bands"]) for row in common if row["kept_bands"]]
    guaranteed_among_usable = set.intersection(*productive)
    # Pending only when a fully productive reality (both bands kept) coexists
    # with a reality that loses at least one band.  Otherwise the commitment
    # is deterministic even if one band cannot be delivered.
    if max_kept == 2 and guaranteed_among_usable != {"left", "right"}:
        status = PENDING
        reasons = [REASON_TEXT[MIXED_POSSIBILITIES]]
    else:
        status = ISSUE
        reasons = []
    commitment = {"left": "keep" if "left" in guaranteed_among_usable else "cannot_deliver",
                  "right": "keep" if "right" in guaranteed_among_usable else "cannot_deliver"}
    return {"status": status, "reasons": reasons, "bands": bands, "common_screens": common,
            "warm_range": [warm_low, warm_high], "cool": {"left": cool_left, "right": cool_right},
            "chosen_warm": chosen["warm"], "commitment": commitment,
            "guaranteed_bands": sorted(guaranteed_among_usable)}


def verify(config, readings, marker_check, mounted_warm, commitment):
    """Re-verification of a saved order against an independent new proof."""
    marker_ok, marker_details = marker_check
    analysis = analyze(config, readings)
    reasons = list(analysis["reasons"])
    verdict = analysis["status"]
    mounted = None
    try:
        mounted = read_number(mounted_warm, "Mounted warm screen")
        low, high = config["warm_range"]
        if not low <= mounted <= high:
            raise ValueError("Mounted warm screen is outside the mountable range.")
    except (KeyError, TypeError, ValueError) as exc:
        verdict = REJECT
        reasons.append(str(exc) if isinstance(exc, ValueError) else "Supply the mounted warm screen.")

    if not marker_ok:
        verdict = REJECT
        reasons.append(REASON_TEXT[MARKER_MISMATCH])

    # A new proof that is itself ambiguous or incomplete can never release,
    # even if the declared screen happens to fit one of its interpretations.
    if analysis["status"] == PENDING:
        verdict = PENDING
    elif analysis["status"] == REJECT:
        verdict = REJECT

    common = analysis.get("common_screens", [])
    if mounted is not None and common:
        match = next((row for row in common
                      if abs(row["warm"] - mounted) <= W_TOLERANCE), None)
        if match is None:
            verdict = REJECT
            reasons.append(REASON_TEXT[MOUNTED_SCREEN_UNEXPLAINED])
        else:
            for side in ("left", "right"):
                if commitment.get(side) == "keep" and not match[f"{side}_delivers"]:
                    verdict = REJECT
                    reasons.append(REASON_TEXT[COMMITMENT_NOT_GUARANTEED])
            if verdict != REJECT and verdict != PENDING:
                # Every still-possible reality must meet the promised beat.
                for row in common:
                    for side in ("left", "right"):
                        if commitment.get(side) == "keep" and not row[f"{side}_delivers"]:
                            verdict = PENDING
                            reasons.append(REASON_TEXT[MIXED_POSSIBILITIES])
                            break
                    if verdict == PENDING:
                        break
    elif mounted is not None and analysis["status"] not in (PENDING, REJECT):
        verdict = REJECT
        reasons.append(REASON_TEXT[MOUNTED_SCREEN_UNEXPLAINED])

    if verdict == ISSUE:
        verdict = PASS
    if not reasons:
        reasons = ["Markers match, the mounted screen explains the new proof and all "
                   "committed bands keep at least 4 lines/mm true moiré."]
    return {"verdict": verdict, "reasons": reasons, "analysis": analysis,
            "mounted_warm": mounted, "marker_check": marker_details}
