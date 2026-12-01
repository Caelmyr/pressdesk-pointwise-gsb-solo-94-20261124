# PressDesk

PressDesk is a local workbench for inspecting two-ink raster separations and their simulated registration proof.

Run `./start.sh` and open [PressDesk](http://127.0.0.1:19897/). Use `./start.sh stop` to stop the container while preserving the project volume. `PRESSDESK_PORT` changes the loopback port. The same workbench can run as `python -B -m pressdesk` with the pinned dependencies on Python 3.11 or 3.12.

## Inspect a sheet

1. Open the synthetic Estuary sample or import two grayscale PNG separations. They must have the same dimensions, with black for full ink and white for paper.
2. Inspect either unmoved plate by itself. Set the cool plate X and Y offsets and preview the overprint. Positive values move the cool plate right and down. The coverage view separates paper, one-ink and two-ink pixels at the selected cutoff. Shift changes highlights differences relative to zero offset, including newly exposed paper.
3. Mark a zone using two opposite image corners. Select an existing zone to recalculate coverage inside it. Click **Probe pixel**, then a point in the image, to see both coverage values, the source of the cool pixel and a horizontal profile. Save the setup to retain the zones and simulation settings.
4. Add a prepared or independently uploaded proof photo with the same crop and pixel dimensions. Switch between the photograph and the RGB difference to the simulation. The separate photo preparation workspace can create a cropped or adjusted reference and send it to the currently open sheet.
5. Save and open a proof to recover the archived settings and source photo. Download the recomputed proof PNG, the coverage CSV or either original-coordinate separation with the visible links.

## Retouch the warm plate

1. Pick an existing inspection zone as the construction zone and apply a retouch order. Each order shifts the warm ink inside its zone by exactly one step of 32, clamped at 0 and 255. Orders build on the current warm plate in sequence.
2. Sign each state with **Save proof**. A proof records the actual warm ink inside the verification zone selected at that moment — the verification zone may differ from the construction zone. The proof archive keeps the cool plate and every signed proof on file, and a saved proof still renders the warm plate it signed.
3. **Withdraw order** rebuilds the warm plate without that order. Areas only it touched revert; areas only later orders touched stay. Where orders overlapped, the later orders are replayed as written on the reverted base — except where a still-valid proof signed the current color in place, which keeps that color so the approved block needs no re-signing. Every such deviation from the written step is listed with its actual shift and the supporting proof; without that evidence the order is never rewritten. The resolution stays on the sheet for later review.
4. A proof stands with the orders applied since the previous proof: withdrawing one voids its sign-off, even where the ink amounts still match. **Check release** tests a chosen inspection zone against the remaining valid proofs — every pixel must match a valid in-place signed color. Gaps are drawn in red on the sheet and wait for the next sign-off.
5. The **Warm PNG** download is always the current continued-use plate; **Original warm PNG** keeps the imported base available.

Each image supports up to 2.4 million pixels, 2400 pixels on the longest side and 12 MiB per upload. Plates are opaque grayscale PNGs. A proof photo can be an opaque PNG or JPEG and is normalized to its displayed orientation. The visual proof approximates ink transmission from coverage and the selected paper and ink colors. Coverage uses raster values, so the result makes no color-managed press prediction. The Estuary sheet is generated for practice.
