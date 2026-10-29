"""Why the panel would refuse this .glb, answered on the engineer's own machine.

    python scripts/check_model.py 6s3p.glb --owner battery

Run from the repository root. Prints the Ukrainian refusal the director would
see, or the accepted report. Exit code 0 accepted, 2 refused, 1 the file could
not be read at all.

This runs `services/catalog_media_service.prepare_model` -- the SAME function
the upload route runs, not a second implementation of the same rules. That is
the whole point of the script. The rules are refusals about size,
extensions, textures, triangles, node counts and the scene's bounding box --
part names stopped refusing in «Ж-2c» and print a warning instead -- and
every one of them is a sentence a person reads standing in front of a form,
holding a file they have already waited to upload. A checker
that drifted from the validator would be worse than no checker: it would tell
an engineer a file is fine and let the director find out that it is not.

**This is also the closest thing to a model-budget gate CI has.** No model is
committed to this repository -- the owner's export is 145,808,700 bytes and the
optimised pack 4,605,292, and neither belongs in git -- so no CI job can measure
a real file. The thresholds themselves are pinned by the pytest suite over
synthetic glTF built inside the test, which proves the validator refuses what it
should; what nothing in CI can do is run it against the model somebody is about
to upload. This script is that step, and it is run by hand. docs/3d-models.md
says when.

Two languages on purpose, and it is the split the whole codebase uses. The
refusal is printed in Ukrainian, verbatim and with nothing wrapped around it,
because it is the sentence the panel will show and checking exactly that is why
a person runs this. The field labels of the accepted report are English: the
only reader of an accepted report is a developer.
"""

from __future__ import annotations

import argparse
import contextlib
import sys
from pathlib import Path
from typing import Any


def _stdout_speaks_ukrainian() -> None:
    """Make this terminal able to print the refusal, or the script prints nothing.

    The whole output of this script is a Ukrainian sentence, and the machine it
    is meant to be run on is the engineer's Windows box, where Python's stdout
    inherits the console code page -- cp1251 or cp866. Both refuse `×`, which
    every texture refusal carries, and cp866 refuses the Ukrainian «і» as well.
    What happens then is not a wrong character: `print` raises
    UnicodeEncodeError, the traceback replaces the answer, and the exit code
    becomes 1 -- «could not read the file» -- for a file that was read
    perfectly and refused for a reason nobody got to see. Measured on this
    machine before this function existed.

    Two steps, because they fix two different halves. `SetConsoleOutputCP`
    tells the console to interpret UTF-8, which is what makes the text legible;
    `reconfigure` tells Python to emit it, which is what stops the crash. The
    second matters even when the first fails or when stdout is a pipe: mojibake
    a person can screenshot is recoverable, a traceback instead of the refusal
    is not.
    """
    if sys.platform == "win32":
        with contextlib.suppress(AttributeError, OSError):
            import ctypes

            ctypes.windll.kernel32.SetConsoleOutputCP(65001)  # type: ignore[attr-defined]
    with contextlib.suppress(AttributeError, OSError):
        sys.stdout.reconfigure(encoding="utf-8")


def _backend_dir() -> Path:
    """
    Where the backend package lives: Backend/ in a checkout, /app in the image.
    Same lookup as check_migration_repairs.py and check_backup_restore.py, kept
    identical on purpose -- running this inside the backend container is the
    quickest way to check a file against exactly the code the plant is running,
    rather than against the working tree.

    The probe is `core/errors.py` and deliberately not the validator itself. A
    checkout that has the directory but not `catalog_media_service.py` is a
    checkout from before this feature, and it has to say so: probing for the
    validator would report «Backend/ not found» over a Backend/ sitting right
    there, and send the reader after the wrong thing.
    """
    here = Path(__file__).resolve().parent
    for candidate in (here.parent / "Backend", here.parent, Path("/app")):
        if (candidate / "core" / "errors.py").is_file():
            return candidate
    sys.exit("Backend/ not found -- run this from the repo root or the backend container")


_stdout_speaks_ukrainian()
sys.path.insert(0, str(_backend_dir()))

from core.errors import ValidationError  # noqa: E402
from core.glb import GlbError, read_glb_json  # noqa: E402
from core.model_passes import simplify_ratio  # noqa: E402
from services import catalog_media_service  # noqa: E402
from services.model_jobs import MAX_GLB_JSON_BYTES  # noqa: E402

# The report keys this script knows how to label, in the order a person reads
# them: what is in the file, then what the server changed on the way in. The
# sizes are not here -- they come off `PreparedModel` itself rather than out of
# `report`, because the number that matters is the STAMPED length and the
# stamping happens after the measuring.
#
# Anything the validator measures that is not in this table is still printed,
# under "other". A new measurement must not go silently missing from the one
# tool that shows measurements to a human, and this list going stale is exactly
# how a checker starts lying by omission.
REPORT_LABELS: tuple[tuple[str, str], ...] = (
    ("triangles", "triangles"),
    ("mesh_nodes", "mesh nodes"),
    ("images", "images"),
    ("max_texture", "largest texture"),
    ("extensions", "extensions"),
    ("materials_corrected", "materials corrected"),
    ("layers_resolved_by_material", "layers placed by material"),
    ("layers_resolved_by_family", "layers placed by family word"),
    ("layers_other", "parts in «Інше»"),
)

# The report keys that are a [width, height] pair rather than a scalar.
# Rendered with a multiplication sign because that is how the refusal itself
# writes a texture size, and the two are read side by side.
_DIMENSION_KEYS = frozenset({"max_texture"})


def _render(value: Any, *, dimensions: bool = False) -> str:
    """One report value as one line of text.

    Lists are joined rather than printed as a Python repr: `extensions` is a
    list of strings, and `['KHR_materials_specular']` on a terminal is three
    characters of punctuation around the one word that matters. An empty list
    prints as a dash, and so does None -- but they mean different things and
    both are true here: «the file declares none» and «the validator did not
    measure this» are both "nothing to show", and inventing a distinction the
    caller did not make would be worse than showing neither.
    """
    if value is None:
        return "-"
    if isinstance(value, (list, tuple)):
        if dimensions and len(value) == 2:
            return f"{value[0]}×{value[1]}"
        return ", ".join(str(item) for item in value) if value else "-"
    return str(value)


def _print_report(prepared: catalog_media_service.PreparedModel, disk_bytes: int) -> None:
    """The accepted report: sizes, measurements, then the checkbox manifest."""
    report = prepared.report
    gzipped = len(prepared.content)

    rows: list[tuple[str, str]] = [
        ("bytes on disk", str(disk_bytes)),
        ("bytes stamped", str(prepared.byte_size)),
        ("bytes gzipped", f"{gzipped} (what is stored and what goes over the wire)"),
        ("sha256", f"{prepared.sha256[:16]} (the part that goes in the URL)"),
    ]
    rows += [
        (label, _render(report[key], dimensions=key in _DIMENSION_KEYS))
        for key, label in REPORT_LABELS
        if key in report
    ]

    width = max(len(label) for label, _ in rows)
    print("accepted")
    print()
    for label, text in rows:
        print(f"  {label.ljust(width)}  {text}")

    # Everything the validator measured that this script has no label for.
    # Printed under its raw key, which is ugly and correct: an unlabelled number
    # a person can see beats a labelled one that is not there.
    known = {key for key, _ in REPORT_LABELS}
    extra = sorted(key for key in report if key not in known)
    if extra:
        print()
        print("  other:")
        for key in extra:
            print(f"    {key}: {_render(report[key])}")

    # The box the viewer's camera frames. For a battery it is the box of the
    # CELLS and not of the scene, which is the whole reason the column exists,
    # so printing it is how an engineer sees that the framing will be right
    # before a director opens the card and finds the pack drawn small.
    if prepared.frame_box is not None:
        # Rounded, because the stored value is a float and the console is for
        # reading: seventeen significant digits of a coordinate hide the one
        # thing being checked, which is whether the box is the size of a pack.
        low = ", ".join(f"{float(v):.4f}" for v in prepared.frame_box.get("min", []))
        high = ", ".join(f"{float(v):.4f}" for v in prepared.frame_box.get("max", []))
        size = [
            float(h) - float(low_v)
            for low_v, h in zip(
                prepared.frame_box.get("min", []), prepared.frame_box.get("max", []), strict=False
            )
        ]
        print()
        print(f"  frame box  min [{low}]  max [{high}]")
        print(f"             size {' x '.join(f'{v:.4f}' for v in size)}")

    # None for a cell's or a material's model, which have no layers at all; for
    # a battery it is the checkbox manifest, and it is the half of the report
    # the engineer came for. A layer no part of this model has is absent rather
    # than listed at zero -- a battery without a balancer is a real product.
    if prepared.layers:
        print()
        print("  layers:")
        total = 0
        for entry in prepared.layers:
            code = str(entry.get("code", "?"))
            label_uk = str(entry.get("label_uk", ""))
            count = entry.get("node_count", 0)
            total += count if isinstance(count, int) else 0
            print(f"    {code.ljust(12)} {str(count).rjust(5)}  {label_uk}")
        print(f"    {'total'.ljust(12)} {str(total).rjust(5)}")
        # «Ж-2c»: the sentence the panel shows beside an accepted model whose
        # parts partly landed in «Інше» — verbatim, like a refusal.
        warning = catalog_media_service.unknown_parts_warning(prepared.layers)
        if warning:
            print()
            print(warning)


def _print_simplify_ratio(path: Path) -> int:
    """`--simplify-ratio`: the count and the ratio from the server's own rules.

    The count is `count_triangles`, the door's; the ratio is
    `core.model_passes.simplify_ratio`, the worker's. Nothing is restated
    here, so the PC and the server cannot simplify the same file differently.
    Exit 2 with the refusal when the export is past even the upload ceiling.
    """
    try:
        with path.open("rb") as handle:
            gltf = read_glb_json(handle, max_json_bytes=MAX_GLB_JSON_BYTES)
        triangles = catalog_media_service.count_triangles(gltf)
    except OSError as exc:
        print(f"{path}: {exc.strerror or exc}")
        return 1
    except GlbError:
        print(catalog_media_service.NOT_A_GLB_REFUSAL)
        return 2
    if triangles > catalog_media_service.MAX_TRIANGLES_UPLOAD:
        print(catalog_media_service.too_heavy_to_simplify_refusal(triangles))
        return 2
    over = triangles > catalog_media_service.MAX_TRIANGLES
    print(f"{triangles} {simplify_ratio(triangles) if over else '-'}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the catalogue upload validator over a .glb, on this machine.",
    )
    parser.add_argument("path", type=Path, help="the .glb to check")
    parser.add_argument(
        "--owner",
        choices=catalog_media_service.OWNER_KINDS,
        default="battery",
        help=(
            "which card the file is meant for; default battery. It changes the "
            "answer rather than decorating it: only a battery is classified "
            "into layers, so a pack checked as --owner material is "
            "accepted with no manifest and its unnamed parts are never reported."
        ),
    )
    parser.add_argument(
        "--simplify-ratio",
        action="store_true",
        help=(
            "print «TRIANGLES RATIO» and nothing else: the export's triangle count "
            "and the `simplify --ratio` the server would use, or «-» when the "
            "count is under the ceiling. prepare.sh reads this line («Р-25d»); "
            "only the JSON chunk is read, so a 500 MB export answers at once."
        ),
    )
    args = parser.parse_args()

    if args.simplify_ratio:
        return _print_simplify_ratio(args.path)

    try:
        raw = args.path.read_bytes()
    except OSError as exc:
        # Exit 1, not 2. A path that is mistyped or unreadable is not a refused
        # model, and a script that answered "refused" to both would make the
        # exit code useless to anything that shells out to this.
        print(f"{args.path}: {exc.strerror or exc}")
        return 1

    print(f"{args.path}  --owner {args.owner}")
    print()

    try:
        prepared = catalog_media_service.prepare_model(raw, owner_kind=args.owner)
    except ValidationError as exc:
        # Printed exactly as the panel prints it, in Ukrainian, with no English
        # framing. The person running this is checking what the director is
        # about to be told, so a line reading "REFUSED:" in front of it would
        # add a word the director never sees and stop the two being comparable.
        print(exc.detail)
        return 2

    _print_report(prepared, len(raw))
    return 0


if __name__ == "__main__":
    sys.exit(main())
