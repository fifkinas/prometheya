#!/bin/sh
#
# Turn a CAD .glb export into the file the panel will accept.
#
#     scripts/model-pipeline/prepare.sh 6S3P_50S_STR.glb 6s3p.glb
#
# Measured on the owner's own export on 05.09.2026: 145,808,700 bytes and
# 874.6 MiB of texture VRAM in, 4,605,292 bytes out (1,972,050 gzipped),
# 45.3 MiB of VRAM, with all 245 mesh nodes and all 19 CAD part names still in
# the file. docs/3d-models.md carries the whole runbook; this script is only
# the seven commands, in the one order that produced those numbers — and an
# eighth, `simplify`, only for an export over the viewer's 500 000 triangles
# («Р-25d»). Since then `weld` runs fourth rather than sixth, because
# `simplify` wants welded geometry; it touches no texture, so for a model that
# is not simplified the result is the measured one.
#
# Nothing is installed. `npx -y` fetches the pinned CLI into the npm cache and
# runs it, so an engineer machine that has Node at all can run this, and a
# machine that ran it last month runs the same version this month. The pin is
# deliberate: the chain below is a measurement, and a CLI that resolved to
# whatever is newest would quietly stop being the thing that was measured.
#
# The server runs the same passes, pinned to the same CLI version
# (core/model_passes.CLI_VERSION; docs/3d-models.md «The server pipeline»).
# Whether `simplify` runs, and its ratio, come from the server's own rules
# through `scripts/check_model.py --simplify-ratio`; without a Python that can
# run it the step is skipped and the server simplifies on upload.
#
# WHAT MUST NEVER BE PUT IN THIS CHAIN
#
#   `optimize`   — the one-command shortcut. Measured: 113 MB against the
#                  4.6 MB the hand chain produces from the same input. It runs
#                  its own opinionated selection of these same passes and
#                  reaches a different answer, and 113 MB is not a file a
#                  shop-floor phone will ever finish downloading.
#   `instance`   — it collapses repeated meshes into GPU instances and, doing
#                  that, deletes the node names. Those names are what
#                  `core/battery_layers.py` walks up to when it decides which
#                  of the seven checkboxes a mesh belongs to. Measured saving:
#                  17 KB. Measured cost: the whole feature.
#   `join`       — merges meshes across nodes. Same loss as `instance`, larger.
#   `flatten`    — collapses the node hierarchy the classifier walks upward
#                  through, so every mesh loses the ancestor that names it.
#   `palette`    — replaces the per-part materials with one atlas, which takes
#                  `Nickel`, `Welding point` and `solder` with it and leaves
#                  `core/material_looks.py` nothing to key on.
#
# WHY THIS ORDER
#
#   metalrough  KHR_materials_pbrSpecularGlossiness is what the CAD exporter
#               writes and what three.js dropped in r147: it renders every
#               metal flat matte with no error anywhere. The upload refuses a
#               file that still carries it, so this is first — every later
#               pass then works on the material set the browser will see.
#   dedup       identical accessors, textures and materials appear once. Run
#               before `resize`/`webp` so a texture shared by eleven parts is
#               re-encoded once rather than eleven times.
#   prune       drops what nothing references any more, including whatever
#               `dedup` just orphaned.
#   weld        merges vertices that share a position, cutting the index and
#               attribute data. Before `simplify`, because the CLI's own help
#               says so: «For best results, apply a 'weld' operation before
#               simplification». It touches geometry only, so its place among
#               the texture passes changes nothing else.
#   simplify    only over 500 000 triangles: --ratio 450000/N to three places
#               (ten per cent under the ceiling), --error 0.001. The one
#               reduction that keeps the node names the checkboxes stand on.
#   resize      512x512. Against 1024 it measured 66.09 dB PSNR — two differing
#               pixels in 662,400 — and it is the step that takes 874.6 MiB of
#               VRAM down to 45.3 MiB, which is the number that decides whether
#               the model opens on a phone at all.
#   webp        quality 80. It MUST come after `resize`, and not for taste:
#               `resize` is documented as resizing PNG or JPEG textures, so a
#               chain that encoded to WebP first would hand `resize` nothing it
#               recognises and ship 1024s under a step that reported success.
#   quantize    KHR_mesh_quantization: 16-bit positions with the scale moved
#               into the node transform. Last, because every earlier pass wants
#               plain float attributes to reason about. Safe for the server's
#               reader — `core/glb.py` composes node transforms, so it gets the
#               real bounding boxes back — and safe for the browser, because
#               the extension is a transform, not a WebAssembly decoder. Draco,
#               meshopt and KTX2 all are, and CSP blocks them: see the
#               "When the model renders blank" section of docs/3d-models.md.

set -eu

CLI="@gltf-transform/cli@4.5.0"

IN="${1:-}"
OUT="${2:-}"

if [ -z "$IN" ] || [ -z "$OUT" ]; then
    echo "usage: $0 INPUT.glb OUTPUT.glb" >&2
    echo "" >&2
    echo "Both paths are required. Writing the output over the input would" >&2
    echo "destroy the CAD export, and the export is the only thing that can be" >&2
    echo "re-run when a pass turns out to have been wrong." >&2
    exit 2
fi

if [ ! -f "$IN" ]; then
    echo "$IN: not a file" >&2
    exit 1
fi

if [ "$IN" = "$OUT" ]; then
    echo "input and output are the same path: $IN" >&2
    echo "Keep the CAD export. Write the result beside it under another name." >&2
    exit 2
fi

if ! command -v npx >/dev/null 2>&1; then
    echo "npx not found. Install Node.js 18 or newer; nothing else is needed." >&2
    exit 1
fi

# Every intermediate lands here and the whole directory goes on exit, whichever
# way the script leaves. Seven passes leave six intermediates, each of them a
# multi-megabyte half-finished model, and a chain that died at step four used
# to leave them beside the CAD export where the next person picked one up as
# the finished file.
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT INT TERM

SIZE_IN="$(wc -c < "$IN" | tr -d ' ')"

# Each step reads the previous file and writes the next. The step number is in
# the intermediate's name so that a failure part-way through, with the trap
# disabled for a debugging run, says which pass produced what.
step() {
    number="$1"
    name="$2"
    source_file="$3"
    target_file="$4"
    shift 4
    printf '  %s  %s\n' "$number" "$name"
    npx -y "$CLI" "$name" "$source_file" "$target_file" "$@"
}

echo "$IN -> $OUT"
printf '  in   %s bytes\n' "$SIZE_IN"

# The triangle count and the `simplify` ratio, from the server's own validator
# («Р-25d»): one line «TRIANGLES RATIO», RATIO «-» under the ceiling. Exit 2 is
# a refusal (past even the upload ceiling) and stops here; any other failure
# means this machine cannot run the validator, and the step is skipped.
CHECK="$(dirname "$0")/../check_model.py"
PYTHON=""
for candidate in python3 python; do
    if command -v "$candidate" >/dev/null 2>&1; then
        PYTHON="$candidate"
        break
    fi
done
ANSWER=""
STATUS=1
if [ -n "$PYTHON" ]; then
    set +e
    ANSWER="$("$PYTHON" "$CHECK" "$IN" --simplify-ratio 2>/dev/null)"
    STATUS=$?
    set -e
fi
if [ "$STATUS" -eq 2 ]; then
    echo "$ANSWER" >&2
    exit 2
fi
RATIO="-"
if [ "$STATUS" -eq 0 ]; then
    RATIO="${ANSWER##* }"
    printf '  %s triangles\n' "${ANSWER%% *}"
else
    echo "  triangles not counted: scripts/check_model.py does not run here."
    echo "  No simplify step; the server simplifies a heavy model on upload."
fi

step 1 metalrough "$IN"            "$WORK/1.glb"
step 2 dedup      "$WORK/1.glb"    "$WORK/2.glb"
step 3 prune      "$WORK/2.glb"    "$WORK/3.glb"
step 4 weld       "$WORK/3.glb"    "$WORK/4.glb"
if [ "$RATIO" != "-" ]; then
    step 4s simplify "$WORK/4.glb" "$WORK/4s.glb" --ratio "$RATIO" --error 0.001
    mv "$WORK/4s.glb" "$WORK/4.glb"
fi
step 5 resize     "$WORK/4.glb"    "$WORK/5.glb" --width 512 --height 512
step 6 webp       "$WORK/5.glb"    "$WORK/6.glb" --quality 80
step 7 quantize   "$WORK/6.glb"    "$OUT"

SIZE_OUT="$(wc -c < "$OUT" | tr -d ' ')"
# The gzipped length is not a curiosity: `catalog_media.content` stores the
# gzipped bytes and the response carries `Content-Encoding: gzip`, so this is
# what goes over the plant's Wi-Fi and what the row will occupy in the dump.
SIZE_GZIP="$(gzip -9 -c "$OUT" | wc -c | tr -d ' ')"

printf '  out  %s bytes, %s gzipped\n' "$SIZE_OUT" "$SIZE_GZIP"
echo ""
echo "Now check it against the same validator the upload uses:"
echo "    python scripts/check_model.py \"$OUT\" --owner battery"
