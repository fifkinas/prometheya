"""Nothing here reaches Pillow's `ImageMath`, the premise of one audit ignore.

CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9, 22.12.2026): `ImageMath`'s integer divide
and modulo crash the process on INT32_MIN by -1, and a crafted TIFF can carry
that pixel. Every Pillow up to 13.0.0, the newest, has it, so `pip-audit` has no
version to move to and `scripts/ci/backend.sh` ignores the id. The ignore is
honest only while no code of ours calls `ImageMath`, directly or through the one
installed module that does (`qrcode.image.styles.colormasks`, behind `StyledPilImage`).

Delete this file together with the ignore, the day a fixed Pillow is pinned.
"""

import io
import os
import tokenize
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
REACHES_IMAGE_MATH = {"ImageMath", "colormasks", "styledpil", "StyledPilImage"}


def _names(source: str) -> set[str]:
    """Every identifier of a module; comments and strings are not identifiers."""
    tokens = tokenize.generate_tokens(io.StringIO(source).readline)
    return {token.string for token in tokens if token.type == tokenize.NAME}


def _sources() -> list[Path]:
    # Pruned while walking: a local venv under Backend/ is tens of thousands of files.
    skipped = {"tests", "venv", ".venv", "__pycache__"}
    found: list[Path] = []
    for folder, folders, files in os.walk(BACKEND):
        folders[:] = [name for name in folders if name not in skipped]
        found += [Path(folder, name) for name in files if name.endswith(".py")]
    return found


def test_the_scan_sees_an_import_and_a_call():
    assert _names("from PIL import Image, ImageMath\n") & REACHES_IMAGE_MATH == {"ImageMath"}
    assert _names("import qrcode.image.styles.colormasks\n") & REACHES_IMAGE_MATH == {"colormasks"}
    assert not _names('# ImageMath\nx = "ImageMath"\n') & REACHES_IMAGE_MATH


def test_no_module_of_the_server_reaches_image_math():
    sources = _sources()
    assert len(sources) > 100, "the scan found almost nothing: the folder moved"
    guilty = {
        str(path.relative_to(BACKEND)): sorted(found)
        for path in sources
        if (found := _names(path.read_text(encoding="utf-8")) & REACHES_IMAGE_MATH)
    }
    assert not guilty, (
        f"{guilty}: the audit ignore of CVE-2026-137940 in scripts/ci/backend.sh "
        "rests on nobody calling ImageMath"
    )
