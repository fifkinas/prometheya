"""requirements-dev.txt must carry everything requirements.txt does.

Both files are generated from a `.in` by `uv pip compile`, and the dev one is
compiled with `-c requirements.txt` so their versions cannot disagree. What the
constraint does NOT do is add a package: `-c` pins what is already being
resolved and stays silent about the rest.

That is how 20.08.2026 went. Pillow was added to requirements.in for the drawn
labels, requirements.txt was recompiled, the production image built fine — and
requirements-dev.txt was left as it was. CI installs *only* that file
(deploy.yml and pr.yml both), so every backend job died at collection:

    services/label_render.py:44: from PIL import Image, ImageDraw, ImageFont
    E   ModuleNotFoundError: No module named 'PIL'

The deploy is gated on those tests, so nothing shipped, and the plant was never
at risk. But the failure arrived at deploy time, on a release the owner was
waiting for, over a file nobody had a reason to look at.

Two things are checked, and the second is the nastier one:

1.  **Every runtime package is present in the dev file.** A missing one is an
    import error, which is loud.
2.  **Their versions agree.** A dev file pinning an older SQLAlchemy would mean
    the whole suite passes against a library the plant does not run — silent,
    and green.

Run it from the repository root:

    python scripts/check_requirements_sync.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / "Backend" / "requirements.txt"
DEV = ROOT / "Backend" / "requirements-dev.txt"

REGENERATE = (
    "uv pip compile requirements-dev.in -o requirements-dev.txt --universal "
    "--python-version 3.11 --no-header --no-annotate -c requirements.txt "
    "--override overrides.txt"
)

# `name==version` plus an optional environment marker, which is where the
# universal compile puts its `; python_full_version < '3.11.3'` and friends.
PIN = re.compile(r"^([A-Za-z0-9._-]+)==([^\s;]+)")


def normalise(name: str) -> str:
    """PEP 503: Pillow, pillow and PILLOW are one package."""
    return re.sub(r"[-_.]+", "-", name).lower()


def pins(path: Path) -> dict[str, str]:
    found: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        # Comments, blank lines, and the `-r` / `-c` includes a compiled file
        # does not have but a hand-edited one might.
        if not line or line.startswith(("#", "-")):
            continue
        match = PIN.match(line)
        if match:
            found[normalise(match.group(1))] = match.group(2)
    return found


def main() -> int:
    for path in (RUNTIME, DEV):
        if not path.is_file():
            print(f"{path} not found — run this from the repository root.")
            return 1

    runtime = pins(RUNTIME)
    dev = pins(DEV)

    missing = sorted(name for name in runtime if name not in dev)
    disagreeing = sorted(
        (name, runtime[name], dev[name])
        for name in runtime
        if name in dev and runtime[name] != dev[name]
    )

    if not missing and not disagreeing:
        print(f"OK: requirements-dev.txt carries all {len(runtime)} runtime pins, same versions.")
        return 0

    for name in missing:
        print(f"  MISSING: {name}=={runtime[name]} is in requirements.txt and not in the dev file")
    for name, want, got in disagreeing:
        print(f"  VERSION: {name} is {want} in production and {got} in the dev file")

    print()
    print("CI installs requirements-dev.txt and nothing else, so a package that is")
    print("only in requirements.txt is a backend job that dies on import, and a")
    print("version that differs is a suite passing against a library the plant does")
    print("not run. Regenerate from Backend/:")
    print()
    print(f"    {REGENERATE}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
