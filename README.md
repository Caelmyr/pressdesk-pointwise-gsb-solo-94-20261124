# PressDesk

PressDesk is a local workbench for inspecting two-ink raster separations and their simulated registration proof.

Run `./start.sh` and open [PressDesk](http://127.0.0.1:19897/). Use `./start.sh stop` to stop the container while preserving the project volume. `PRESSDESK_PORT` changes the loopback port. The same workbench can run as `python -B -m pressdesk` with the pinned dependencies on Python 3.11 or 3.12.

## Inspect a sheet

1. Open the synthetic Estuary sample or import two grayscale PNG separations. They must have the same dimensions, with black for full ink and white for paper.
2. Inspect either unmoved plate by itself. Set the cool plate X and Y offsets and preview the overprint. Positive values move the cool plate right and down. The coverage view separates paper, one-ink and two-ink pixels at the selected cutoff. Shift changes highlights differences relative to zero offset, including newly exposed paper.
3. Mark a zone using two opposite image corners. Select an existing zone to recalculate coverage inside it. Click **Probe pixel**, then a point in the image, to see both coverage values, the source of the cool pixel and a horizontal profile. Save the setup to retain the zones and simulation settings.
4. Add a prepared or independently uploaded proof photo with the same crop and pixel dimensions. Switch between the photograph and the RGB difference to the simulation. The separate photo preparation workspace can create a cropped or adjusted reference and send it to the currently open sheet.
5. Save and open a proof to recover the archived settings and source photo. Download the recomputed proof PNG, the coverage CSV or either original-coordinate separation with the visible links.

Each image supports up to 2.4 million pixels, 2400 pixels on the longest side and 12 MiB per upload. Plates are opaque grayscale PNGs. A proof photo can be an opaque PNG or JPEG and is normalized to its displayed orientation. The visual proof approximates ink transmission from coverage and the selected paper and ink colors. Coverage uses raster values, so the result makes no color-managed press prediction. The Estuary sheet is generated for practice.

## Frame rail work order

When a run proof photo carries the machine frame work card, the rail panel in the sidebar reads the card in original photo coordinates and writes the machine operator's guide-rail order.

- The three stations are equidistant along the paper direction at 0, 40 and 80 mm, in original columns 20, 60 and 100. Each station's lower and upper clearance code is read from original rows 23 and 38.
- A code plate is an RGB pixel whose three channels must be equal. Its spacing is `(code - 40) / 40` millimetres relative to the frame, so the measurable range is 0 to 4 mm (codes 40 to 200). Code 240 means the target is covered and pending; it is never treated as a spacing. A covered or out-of-frame clearance code leaves that station without a window, and a neighbour is never used to guess it.
- The two frame reference marks must be at `(12, 75)` with RGB `(170, 64, 72)` and `(108, 75)` with RGB `(56, 124, 178)`. A missing or wrong mark, unequal code channels or an out-of-range code rejects the card; covered or out-of-frame required targets hold the order for a reshoot.
- The machine locks one straight rail. The two ends are continuously adjustable over 0 to 4 mm, may differ by at most 2 mm, and the middle station must equal their mean, so every feasible lock is solved as a convex polygon. The panel reports every pairwise station fit and, when no single rail crosses all three measured windows, refuses to issue an order even if each pair fits.
- Two limits are registered with the run card: the front station must be at most 0.50 mm to enter the read-mark mouth directly and the rear station must be at least 3.50 mm to drop into the hand-over tongue directly. Both limits are kept together when possible; otherwise the panel locks one concrete rail, names the mouth that stays direct and names the station that returns to manual handling. If neither mouth can stay direct, or no rail crosses all windows, nothing is saved.
- When at least one mouth stays direct, **Save proof** archives the original photo, the three clearance windows, the actual front/middle/rear lock and the direct-delivery commitments on one order.
- After installation, a separately shot installed-rail photo is checked from the same three columns at original row 58. It must show the two frame marks, three real station codes (the middle station is read directly and never back-calculated from the ends), one straight rail inside every original window, and every promised direct mouth still inside its limit. A loose pin, wrong label or failed commitment rejects the return photo; a covered or out-of-frame target holds it for another shot. Only a passing return photo releases the order.
