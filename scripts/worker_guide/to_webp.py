"""Turn the stand's screenshots into the guide's pictures («ПГ-5b», P-174 D2, D8).

Reads the PNGs `shoot.mjs` wrote into <shots-dir>, blurs the table's login
code by the boxes in `boxes.json` (a code printed in a picture must not scan:
it is the stand's, dead, beside the paper's own two live codes), keeps the
width at 1600 px or less, and writes WebP into
Frontend/src/features/guide/pictures/. Fails when the guide's pictures together
pass 1.5 MB -- they ride in every station's precache.

    python scripts/worker_guide/to_webp.py <shots-dir>
"""

import json
import sys
from pathlib import Path

from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parents[2]
PICTURES = ROOT / "Frontend" / "src" / "features" / "guide" / "pictures"
SHOTS = ("stand-free-table", "stand-login-code", "stand-scanner-check", "stand-last-scan")
MAX_WIDTH = 1600
BUDGET = 1_500_000


def main() -> int:
    if len(sys.argv) != 2:
        sys.stderr.write("usage: to_webp.py <shots-dir>\n")
        return 1
    shots = Path(sys.argv[1])
    boxes = json.loads((shots / "boxes.json").read_text(encoding="utf-8"))
    for name in SHOTS:
        image = Image.open(shots / f"{name}.png").convert("RGB")
        for x, y, w, h in boxes.get(f"{name}.png", []):
            region = (x, y, x + w, y + h)
            image.paste(image.crop(region).filter(ImageFilter.GaussianBlur(w / 40)), region)
        if image.width > MAX_WIDTH:
            image = image.resize((MAX_WIDTH, round(image.height * MAX_WIDTH / image.width)))
        out = PICTURES / f"{name}.webp"
        image.save(out, "WEBP", quality=78, method=6)
        print(f"{out.name}: {image.width}x{image.height}, {out.stat().st_size} bytes")
    total = sum(p.stat().st_size for p in PICTURES.glob("*.webp"))
    print(f"all pictures: {total} bytes")
    if total > BUDGET:
        sys.stderr.write(f"the pictures pass the {BUDGET}-byte budget\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
