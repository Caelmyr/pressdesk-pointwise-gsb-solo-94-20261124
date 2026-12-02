# PressDesk

PressDesk is a local workbench for inspecting two-ink raster separations and their simulated registration proof.

Run `./start.sh` and open [PressDesk](http://127.0.0.1:19897/). Use `./start.sh stop` to stop the container while preserving the project volume. `PRESSDESK_PORT` changes the loopback port. The same workbench can run as `python -B -m pressdesk` with the pinned dependencies on Python 3.11 or 3.12.

## Inspect a sheet

1. Open the synthetic Estuary sample or import two grayscale PNG separations. They must have the same dimensions, with black for full ink and white for paper.
2. Inspect either unmoved plate by itself. Set the cool plate X and Y offsets and preview the overprint. Positive values move the cool plate right and down. The coverage view separates paper, one-ink and two-ink pixels at the selected cutoff. Shift changes highlights differences relative to zero offset, including newly exposed paper.
3. Mark a zone using two opposite image corners. Select an existing zone to recalculate coverage inside it. Click **Probe pixel**, then a point in the image, to see both coverage values, the source of the cool pixel and a horizontal profile. Save the setup to retain the zones and simulation settings.
4. Add a prepared or independently uploaded proof photo with the same crop and pixel dimensions. Switch between the photograph and the RGB difference to the simulation. The separate photo preparation workspace can create a cropped or adjusted reference and send it to the currently open sheet.
5. Save and open a proof to recover the archived settings and source photo. Download the recomputed proof PNG, the coverage CSV or either original-coordinate separation with the visible links.

## Screen selection order (moiré beat control)

The **Screen selection order** panel on the proof page keeps a reusable decision for the single warm screen that overlays two fixed local cool screens. All frequencies are in lines per millimetre.

1. Enter the mountable warm range and the two cool screen frequencies. Save the camera card geometry: the two band rows, the gray-base column, the first of five sample columns (sampling is 1/8 mm, so the columns are consecutive), and the paper-sample and camera-card marker points.
2. Each band needs one measured gray base `B` and five consecutive linear gray codes. Half codes are accepted. **Read points on photo** fills them from the current proof photo. A band expects `y_j = B + A·cos(2πf·j/8 + φ)` with `A` in 35–45 DN; the fit reports the folded camera frequency `g`, the amplitude and the residual.
3. The camera folds any frequency above its 4 cycles/sample Nyquist limit, so the observed `g` is never treated as the paper beat. Every warm screen inside the mountable range that can produce each observed `g` is enumerated through the aliases `f = |warm − cool|`, then intersected between the two bands because both share one actual warm screen.
4. **Analyze screen order** scans the whole mountable range. A band is kept only when its true beat `f = |warm − cool| ≥ 4` lines/mm. The result is either an order with the deterministic warm screen to mount and the per-band commitment (kept / cannot deliver), a request to supplement the proof when committable and failing realities both remain possible, or a rejection when no single screen explains the readings or every possible screen fails the purpose. Clipped (0/255 DN), unreadable or ambiguous codes stay pending.
5. **Save proof order** archives the original separations, the source photo and marker RGB, the chosen warm screen and the commitment into a JSON order that reopens from this sheet. Registration offsets, ink coverage reporting and separation downloads keep working independently.
6. After mounting, add an independent new proof photo and run **Verify new proof** with the mounted warm screen and fresh band readings. The paper and camera markers must match the archived RGB, the mounted screen must explain the new readings, and every still-possible screen must satisfy all committed bands. A wrong marker, an unexplainable screen or an excluded purpose rejects; clipped, unreadable or still-ambiguous evidence stays pending.

Each image supports up to 2.4 million pixels, 2400 pixels on the longest side and 12 MiB per upload. Plates are opaque grayscale PNGs. A proof photo can be an opaque PNG or JPEG and is normalized to its displayed orientation. The visual proof approximates ink transmission from coverage and the selected paper and ink colors. Coverage uses raster values, so the result makes no color-managed press prediction. The Estuary sheet is generated for practice.
