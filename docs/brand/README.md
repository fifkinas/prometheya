# Promethea brand sources

The owner's company logo, handed over on 28.10.2026 for the redesign with the words
«для редизайна прикрепил тебе лого моей компании promethea потом добавишь везде».
Nothing here is wired into the app yet; where and how it appears is the
redesign's decision (plan item P-22).

| File | What it is |
|---|---|
| `promethea-logo.pdf` | The master: the horizontal lockup (flame, «Promethea», «HIGH PERFORMANCE ENERGY»), vector, one page |
| `promethea-logo.eps` | The same lockup as EPS, for a print shop |
| `promethea-logo.svg` | The lockup cut from the PDF as plain filled paths, 347 × 105, no clip paths or fonts |
| `promethea-mark.svg` | The flame alone, cut the same way, 60 × 105 — the favicon, the app icon and anywhere the full lockup does not fit |
| `promethea-brandbook.pdf` | «Брендінг», eight 1920 × 1080 pages: the cover, five packing-tape mock-ups, and two box labels for an 8S4P pack (orange and white variants, a QR, «promethea.com», the pack's eight figures) |

**Colours, as the files carry them.** The flame in the logo PDF is `#F96908`; the
brand book fills its orange with `#E9631C` (and `#EC6727` on the label pages). The
wordmark is pure black. The two oranges differ; which one becomes the app's
token is for the redesign, read from these files, not picked by eye.

**Regenerating the SVGs.** They were written from `promethea-logo.pdf` with
PyMuPDF's `page.get_drawings()`: every filled path for the lockup, only the
orange one for the mark, each translated to its own bounding box with 1 pt of
margin. Re-cut them the same way if the master changes; do not hand-edit them.
