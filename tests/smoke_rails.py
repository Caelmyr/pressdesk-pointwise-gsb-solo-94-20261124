import json
import numpy as np
from pressdesk import rails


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
            img[rails.RAIL_ROW, col] = (c, c, c) if isinstance(c, int) else c
    return img


def show(title, result):
    print("=" * 20, title)
    print(json.dumps(result, indent=1, ensure_ascii=False))


# 1. Front-direct feasible: F<=0.5, span<=2 -> R<=2.5; middle=(F+R)/2 <=1.5
#    windows: front mm[0,1] codes[40,80], middle [0.5,1.5] [60,100], rear [1,2.5] [80,140]
p = make_photo([(40, 80), (60, 100), (80, 140)])
r = rails.analyze_sample_photo(p)
show("front direct", r)
assert r["status"] == "ready"
assert r["commitments"]["direct_ports"] == ["front"], r["commitments"]
lock = r["lock"]
assert lock["front_mm"] <= 0.5 + 1e-9
assert abs(lock["middle_mm"] - (lock["front_mm"] + lock["rear_mm"]) / 2) < 1e-9
assert abs(lock["rear_mm"] - lock["front_mm"]) <= 2 + 1e-9
# both-direct must be structurally infeasible on this machine
assert r["tiers"][0]["tier"] == "both" and r["tiers"][0]["feasible"] is False

# 2. Rear-direct feasible: R>=3.5, F>=1.5; windows entirely above the limit line
#    front mm[1.5,2] codes[100,120], middle [2.5,3] [140,160], rear [3.5,4] [180,200]
p1b = make_photo([(100, 120), (140, 160), (180, 200)])
r1b = rails.analyze_sample_photo(p1b)
show("rear direct", r1b)
assert r1b["status"] == "ready"
assert r1b["commitments"]["direct_ports"] == ["rear"]
assert r1b["lock"]["rear_mm"] >= 3.5 - 1e-9

# 3. Covered code 240 -> pending, no guessing
p2 = make_photo([(40, 80), (60, 100), (80, 140)])
p2[rails.LOWER_ROW, rails.STATION_COLUMNS[1]] = (240, 240, 240)
r2 = rails.analyze_sample_photo(p2)
show("covered 240", r2)
assert r2["status"] == "pending"
assert r2["stations"][1]["state"] == "pending"

# 4. Wrong channel -> reject
p3 = make_photo([(40, 80), (60, 100), (80, 140)])
p3[rails.UPPER_ROW, 20] = (100, 101, 100)
try:
    rails.analyze_sample_photo(p3)
    raise AssertionError("should reject")
except rails.RejectCard as e:
    print("rejected as expected:", e)

# 5. Out-of-range code 220 -> reject (not a spacing)
p4 = make_photo([(40, 80), (60, 100), (80, 140)])
p4[rails.LOWER_ROW, 60] = (220, 220, 220)
try:
    rails.analyze_sample_photo(p4)
    raise AssertionError("should reject")
except rails.RejectCard as e:
    print("rejected as expected:", e)

# 6. Triple infeasible: front [3.5,4], middle [0,0.5], rear [3.5,4]
p5 = make_photo([(180, 200), (40, 60), (180, 200)])
r5 = rails.analyze_sample_photo(p5)
show("triple infeasible", r5)
assert r5["status"] == "no_rail"
assert r5["lock"] is None
pairmap = {tuple(x["pair"]): x["feasible"] for x in r5["pairs"]}
print("pairs:", pairmap)

# 7. Feasible rail but no direct mouth: windows mm[1,2] all stations
p6 = make_photo([(80, 120), (80, 120), (80, 120)])
r6 = rails.analyze_sample_photo(p6)
show("manual only", r6)
assert r6["status"] == "manual"
assert r6["tiers"][-1]["feasible"]
assert r6["lock"] is not None
assert r6["commitments"]["direct_ports"] == []

# 8. Bad frame mark RGB -> reject
p7 = make_photo([(40, 80), (60, 100), (80, 140)])
p7[75, 12] = (1, 2, 3)
try:
    rails.analyze_sample_photo(p7)
    raise AssertionError("should reject")
except rails.RejectCard as e:
    print("rejected as expected:", e)

# 9. Verification: install lock matching the order from case 1
order = {"analysis": r, "commitments": r["commitments"]}
F, M, Rr = lock["front_mm"], lock["middle_mm"], lock["rear_mm"]
codes = tuple(int(round(mm * 40 + 40)) for mm in (F, M, Rr))
print("install codes:", codes, "mm:", [(c - 40) / 40 for c in codes])
pv = make_photo([(40, 80), (60, 100), (80, 140)], rail=codes)
v = rails.verify_install_photo(pv, order)
show("verify pass", v)
assert v["status"] == "released"
assert all(c["passed"] for c in v["checks"])

# 10. Verify rejects bent rail (middle not the mean)
bad = list(codes)
bad[1] = bad[0]  # middle equals front -> not the mean unless F==R
pv2 = make_photo([(40, 80), (60, 100), (80, 140)], rail=tuple(bad))
try:
    rails.verify_install_photo(pv2, order)
    raise AssertionError("should reject bent rail")
except rails.RejectCard as e:
    print("rejected as expected:", e)

# 11. Verify pending when middle rail code is covered
pv3 = make_photo([(40, 80), (60, 100), (80, 140)], rail=codes)
pv3[rails.RAIL_ROW, 60] = (240, 240, 240)
try:
    rails.verify_install_photo(pv3, order)
    raise AssertionError("should be pending")
except rails.PendingCard as e:
    print("pending as expected:", e)

# 12. Re-locked straight rail outside an original window -> reject
# push rear to 2.5 (code 140) while middle recomputed; front 0.5 -> middle 1.5 boundary ok,
# rear 2.5 outside rear window [1,2.5] boundary is inside; instead use rear code 160 (3.0)
relock = (60, 110, 160)  # F=0.5, R=3.0 -> span 2.5 > 2 -> geometry reject
pv4 = make_photo([(40, 80), (60, 100), (80, 140)], rail=relock)
try:
    rails.verify_install_photo(pv4, order)
    raise AssertionError("should reject")
except rails.RejectCard as e:
    print("rejected as expected:", e)

# 13. Straight rail inside all windows but the promised read-mark mouth fails (front > 0.50).
# Order 1 windows: front mm[0,1], middle [0.5,1.5], rear [1,2.5].
# Choose F=0.9 (code 76), R=1.9 (code 116), M=1.4 (code 96): span 1.0, all inside windows,
# but front 0.9 > 0.50 -> committed mouth fails.
relock2 = (76, 96, 116)
pv5 = make_photo([(40, 80), (60, 100), (80, 140)], rail=relock2)
try:
    rails.verify_install_photo(pv5, order)
    raise AssertionError("should reject broken commitment")
except rails.RejectCard as e:
    print("rejected as expected:", e)

# 14. A valid re-lock (operator re-locked, still straight, in windows, in limit) releases.
relock3 = (48, 80, 112)  # F=0.2, M=0.9, R=1.8
v3 = rails.verify_install_photo(
    make_photo([(40, 80), (60, 100), (80, 140)], rail=relock3), order)
assert v3["status"] == "released", v3
print("re-lock release OK")

# 15. Pairwise-feasible but triple-infeasible card (2 mm span couples the pairs).
# Discrete instance found by search:
#   front mm[2.75,3.25] codes[150,170], middle [1.0,2.25] [80,130],
#   rear  mm[2.0,3.5]  codes[120,180]
r15 = rails.analyze_sample_photo(make_photo([(150, 170), (80, 130), (120, 180)]))
show("pair vs triple", r15)
assert r15["status"] == "no_rail"
assert all(p["feasible"] for p in r15["pairs"]), r15["pairs"]
print("all three pairs fit, yet no single rail crosses all three windows")

print("ALL ENGINE TESTS PASSED")
