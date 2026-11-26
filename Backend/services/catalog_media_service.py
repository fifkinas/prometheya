"""One photograph or one optimised `.glb`, hung on a battery card, a cell or a material.

Two jobs live here and they are not the same job.

**The photograph** is the pipeline `photo_service` already runs, minus the
segmentation: decode what a director picked off their disk, refuse what is not
an image, re-encode to WebP. It is deliberately the same decode — the same
`verify()`-then-reopen, the same EXIF transpose, the same two Ukrainian
refusals — because a director who is told one thing about a worker's face and
another about a battery's photograph is being told the rules are arbitrary.

**The model** is the whole of «Ж-2». A director exports a pack out of CAD, runs
it through `metalrough → dedup → prune → resize 512 → webp → weld → quantize`,
and uploads the result. Eleven things can be wrong with what arrives, and every
one of them is a file that would LOAD — three.js reports none of them as an
error — and then be blank, or white, or eight hundred megabytes of texture on a
shop-floor phone. So the file is measured before it is kept, and each refusal
names what was measured and the exact command that repairs it. They are recorded
in docs/roadmap.md, under the heading
«Ж-2 — what the measurements of 05.09.2026 changed»;
nothing below was chosen without one of them.

What is stored is not what was uploaded. An accepted model is re-emitted with
three things written into it that the browser cannot work out for itself:

- a layer code in every classified mesh node's `extras`, because `GLTFLoader`
  sanitises node names («JST XH2.54 7P» arrives as `JST_XH254_7P`) and a viewer
  matching on the CAD name ticks a checkbox and hides nothing;
- the four metals corrected by `core.material_looks`, because the exporter
  leaves them as mirrors and the nickel strip swallows the weld points;
- `extras.layers` and `extras.frame_box` at the root, which `GLTFLoader` copies
  into `gltf.userData`, so the viewer draws its checkboxes and frames its
  camera out of the file it already downloaded and asks for nothing else.

Then it is gzipped and the DECOMPRESSED bytes are hashed. Both halves of that
are deliberate and both are explained where they happen.

Everything in this module that costs CPU is synchronous, and every caller runs
it through `asyncio.to_thread` — invariant 21, the rule `photo_service` states:
a 4.6 MB glTF chunk parsed, classified and re-serialised on the event loop is
the whole backend doing nothing else for the duration.
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import io
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from PIL import Image
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from core import battery_layers, stage_views
from core.errors import NotFoundError, ValidationError
from core.glb import (
    Box,
    Glb,
    GlbError,
    box_union,
    external_uris,
    image_sizes,
    mesh_node_box,
    mesh_node_indices,
    mesh_triangles,
    node_world_matrices,
    read_glb,
    write_glb,
)
from core.material_looks import apply_looks, split_by_layer
from database.models import AdminActionLog, BatteryCell, BatteryConfig, CatalogMedia, Material
from services import photo_service

# The upload ceilings. Six megabytes is not a guess: the owner's own export is
# 145,808,700 B and the pipeline brings it to 4,605,292 B, so 6 MB is the
# measured file plus a third of headroom — enough for the 8S4P pack that is
# next, and low enough that a file which skipped the pipeline is refused rather
# than stored. `client_max_body_size 15m` in nginx already covers both this and
# the photograph plus their multipart envelopes, so neither needs a deploy.
MAX_MODEL_BYTES = 6 * 1024 * 1024
MAX_PHOTO_BYTES = 10 * 1024 * 1024

# What the server-side pipeline of «Р-25» may store after its seven passes —
# the owner's answer of 03.10.2026 («Хранить до 16 МБ»). The 6 MiB above stays
# the instant door's cap and the line between «instant» and «queued»; a 500 MB
# export that lands at 9 MB after twenty minutes of compression is kept rather
# than refused for three megabytes. The render guards that matter on a phone —
# triangles, mesh nodes, texture side — are unchanged, and 16 MiB gzips to
# 6–8 MB that each device downloads once behind the digest.
MAX_STORED_MODEL_BYTES = 16 * 1024 * 1024

# 500 000 and not 300 000, and the reason is a refusal that would have been
# wrong: an 8S4P pack — the next article the owner intends to put on a card —
# is about 400 000 triangles, so a 300 000 ceiling would turn away the owner's
# own next model on the day he uploaded it. The headroom costs nothing on the
# wire, because it is `gltf-transform simplify` that brings a heavy export
# under the ceiling and it keeps the node names the checkboxes stand on.
#
# Since «Р-25d» this is the RESULT's ceiling — what the tablets draw. A heavier
# upload is not refused: the big door queues it and the worker's conditional
# `simplify` pass (`core/model_passes.passes_for`) brings it under.
MAX_TRIANGLES = 500_000

# The big door's ceiling («Р-25d»): what the worker can simplify. Measured, not
# guessed — docs/3d-models.md «The server pipeline» has the timings the number
# stands on. Past it the export is a CAD problem, not a compression one.
MAX_TRIANGLES_UPLOAD = 4_000_000

# The code beside the instant door's refusal of a model over `MAX_TRIANGLES`:
# the panel reads it and sends the same file through the big door instead, so
# a light-on-disk, heavy-in-triangles model is simplified like any other.
HEAVY_MODEL_CODE = "model_needs_simplify"

# The classifier walks one ancestor chain per mesh node and the manifest is one
# checkbox per layer; 1 500 is six times the 245 nodes the reference pack
# carries. Past that the file is not a battery, it is a scene.
MAX_MESH_NODES = 1_500

# Every node, not only the ones carrying a mesh («Р-25e»): the wrappers and
# groups above the meshes are not bounded by `MAX_MESH_NODES`, and the layer
# classifier and the box walk pass over all of them. The owner's second export
# has 1 031 nodes for its 604 meshes; 5 000 leaves a file at the mesh ceiling
# room for its wrappers, and refuses a tree that is not a battery's before any
# walk over it starts.
MAX_NODES = 5_000

# The plain export's textures measure 874.6 MiB of VRAM and no shop-floor phone
# displays that. 512 is what the pipeline's `resize` step produces and what
# 45.3 MiB of VRAM buys.
MAX_TEXTURE_SIDE = 512

OWNER_KINDS = ("battery", "cell", "material")
MEDIA_KINDS = ("photo", "model3d")

# One sentence for every way a file fails to be a binary glTF 2.0 — the header,
# a broken index, the big door's JSON-only read («Р-25»): the repair is the same
# re-export whichever check caught it.
NOT_A_GLB_REFUSAL = (
    "Файл не є .glb (двійковим glTF 2.0). Експортуйте як .glb — не .gltf з папкою і не .obj"
)

# A .glb with no mesh at all: it loads, and the viewer draws an empty box.
NO_MESHES_REFUSAL = "У файлі немає жодної деталі з геометрією — експортуйте модель із CAD ще раз"

# The longest edge a stored photograph keeps. A phone writes 4000 px; a card in
# the panel is never shown wider than a laptop screen, and 1600 is the same
# ceiling `photo_service` shrinks a portrait to before segmenting it.
PHOTO_LONG_SIDE = 1600

# The thumbnail every list draws, and the size the browser's own snapshot of a
# framed model arrives at. One number for both, because they end up in the same
# column and on the same card.
THUMB_SIDE = 512

# WebP at 85 is the quality/size knee for photographs; below it the flat
# surfaces of a battery case start to band.
WEBP_QUALITY = 85

# What the browser is told the bytes are. `model/gltf-binary` is the registered
# type for a `.glb`; getting it wrong is invisible in a fetch() and fatal in an
# <img>, and every answer this server sends carries `X-Content-Type-Options:
# nosniff`, so a wrong type is never guessed around.
MODEL_CONTENT_TYPE = "model/gltf-binary"
PHOTO_CONTENT_TYPE = "image/webp"

# The extensions a three.js `GLTFLoader` built from `three/examples/jsm` loads
# with no decoder of its own, plus the `KHR_materials_*` family it reads
# straight out of the material definition.
#
# This list IS the Content-Security-Policy guard, wearing another hat. Draco,
# meshopt and KTX2 all decode in WebAssembly, and `nginx-ssl.conf` line 34 is
# `script-src 'self'` with no `wasm-unsafe-eval` and `worker-src 'self'` with
# no `blob:` — so their decoders cannot run at all on the public host. The trap
# that makes this a validator rule rather than a note in a document: the port-80
# `nginx.conf`, which is what the wall tablets are bookmarked to, carries no CSP
# at all. A Draco-compressed model would therefore work perfectly on the tablet
# the director tests it on and be silently blank on svarog.net.ua, with no error
# in any console anybody would think to open.
ALLOWED_EXTENSIONS = frozenset(
    {
        "KHR_mesh_quantization",
        "EXT_texture_webp",
        "KHR_texture_transform",
        "KHR_materials_ior",
        "KHR_materials_specular",
        "KHR_materials_clearcoat",
        "KHR_materials_sheen",
        "KHR_materials_transmission",
        "KHR_materials_volume",
        "KHR_materials_emissive_strength",
        "KHR_materials_unlit",
        "KHR_materials_iridescence",
        "KHR_materials_anisotropy",
        "KHR_materials_dispersion",
    }
)

# Its own name and its own refusal, and deliberately not in the list above and
# deliberately not counted as an ordinary blocked extension either. three.js
# dropped spec/gloss in r147: a model still carrying it loads, reports nothing,
# and draws every metal flat matte. Told «вимкніть Draco» a director would go
# looking for a compression setting that is already off; the repair is one
# pipeline step and the message names it.
SPEC_GLOSS_EXTENSION = "KHR_materials_pbrSpecularGlossiness"

# Above this the scene is not the pack. Measured: the owner's first export is
# 13x, because the flat cutting layout for the nickel strips lies beside the
# assembled battery; a legitimate pack whose power leads run off to one side is
# about 2x. Four is the gap between those two, and it is the reason `frame_box`
# exists at all — a scene where the layout dominates is a scene where naive
# auto-framing draws the battery at a third of its size.
MAX_SCENE_TO_CELLS_RATIO = 4.0

# How many names a refusal prints before it stops. Eight is a sentence a person
# reads; a hundred and forty is a wall that hides the instruction after it.
MAX_NAMES_IN_REFUSAL = 8


@dataclass(frozen=True)
class PreparedModel:
    """An accepted model, stamped and compressed, ready to be stored verbatim."""

    #: The gzipped, stamped GLB — exactly the bytes the `content` column holds.
    content: bytes
    #: The DECOMPRESSED length. Every number outside this module means this one.
    byte_size: int
    #: Of the DECOMPRESSED bytes. First sixteen characters go into the URL.
    sha256: str
    #: What the validator measured, kept so a refusal can be argued with later.
    report: dict[str, Any]
    #: The checkbox manifest, or None for a cell's or a material's model.
    layers: list[dict[str, Any]] | None
    #: {"min": [x, y, z], "max": [x, y, z]} — the box the camera frames.
    frame_box: dict[str, list[float]] | None


@dataclass(frozen=True)
class PreparedPhoto:
    """An accepted photograph, in the two sizes a card and a list ask for."""

    content: bytes
    thumb: bytes
    byte_size: int
    sha256: str
    thumb_sha256: str
    report: dict[str, Any]


# --- Ukrainian number shapes ----------------------------------------------


def _grouped(value: int) -> str:
    """245 000 with a space between the thousands, the way a Ukrainian reads it.

    An ordinary space and not U+00A0. A non-breaking space is the typographer's
    answer and the wrong one here: these numbers are compared in tests and
    pasted into messages to the programmer, and a character that looks like a
    space and is not is how «expected 500 000, got 500 000» happens.
    """
    return f"{value:,}".replace(",", " ")


def _decimal(value: float, places: int = 1) -> str:
    """4.4 -> «4,4». The decimal separator in Ukrainian is a comma."""
    return f"{value:.{places}f}".replace(".", ",")


def _megabytes(byte_count: int) -> str:
    return _decimal(byte_count / (1024 * 1024))


def _names(names: Sequence[str]) -> str:
    """The first few names, comma-separated, with the tail counted rather than printed."""
    head = list(names[:MAX_NAMES_IN_REFUSAL])
    rest = len(names) - len(head)
    joined = ", ".join(head)
    return f"{joined} та ще {rest}" if rest > 0 else joined


def too_large_refusal(byte_count: int) -> str:
    """The 413 the router answers with, composed here so the number is one rule.

    In this module rather than in the router because the ceiling and its
    sentence belong together: a day the limit moves, it moves in one place.
    """
    return (
        f"Файл більший за {MAX_MODEL_BYTES // (1024 * 1024)} МБ "
        f"({_megabytes(byte_count)} МБ). "
        "Пропустіть модель через конвеєр: resize 512 → webp → weld → quantize"
    )


def stored_too_large_refusal(byte_count: int) -> str:
    """The server pipeline's own ceiling, said where it applies («Р-25»).

    A second sentence and not the first one with another number: the person
    reading it uploaded through the big door and already ran the pipeline — on
    the server — so «пропустіть через конвеєр» would send them to do twice what
    was just done. What is left to them is the export itself, or the PC.
    """
    return (
        f"Після стиснення {_megabytes(byte_count)} МБ — більше за "
        f"{MAX_STORED_MODEL_BYTES // (1024 * 1024)} МБ; спростіть експорт "
        "(менше деталей або текстур) або стисніть на ПК"
    )


# --- the triangle ceilings («Р-25d») ---------------------------------------
#
# None of these sentences carries a console command. The one they replace said
# «Виконайте gltf-transform simplify --ratio 0.7» to a person at a panel, and
# its ratio was wrong besides: 0.7 × 851 183 is still over the ceiling.


def too_heavy_to_simplify_refusal(triangles: int) -> str:
    """Over `MAX_TRIANGLES_UPLOAD`: the export itself has to change."""
    return (
        f"Модель завелика навіть для спрощення на сервері: {_grouped(triangles)} трикутників, "
        f"стеля {_grouped(MAX_TRIANGLES_UPLOAD)} — спростіть деталі в CAD"
    )


def heavy_model_notice(triangles: int) -> str:
    """The queue's word for an upload the worker will simplify."""
    return (
        f"Модель важка: {_grouped(triangles)} трикутників — сервер спростить її до "
        f"{_grouped(MAX_TRIANGLES)}; картка оновиться за кілька хвилин"
    )


def heavy_model_refusal(triangles: int) -> str:
    """The instant door's answer to a model over `MAX_TRIANGLES` — `HEAVY_MODEL_CODE`.

    The panel never shows it: it reads the code and re-sends the file through
    the big door. `scripts/check_model.py` and the instruction media, which
    have no queue, print it.
    """
    return (
        f"Забагато трикутників для миттєвого збереження: {_grouped(triangles)}, "
        f"дозволено {_grouped(MAX_TRIANGLES)}. Завантажте модель у «Медіа» картки — "
        "сервер спростить її сам"
    )


def simplified_too_heavy_refusal(triangles: int) -> str:
    """The worker's answer when two `simplify` attempts left it over `MAX_TRIANGLES`."""
    return (
        f"Сервер спростив модель до {_grouped(triangles)} трикутників, але стеля "
        f"{_grouped(MAX_TRIANGLES)} — спростіть деталі в CAD"
    )


# --- the model pipeline ---------------------------------------------------


def _strings(gltf: dict[str, Any], key: str) -> list[str]:
    """`extensionsUsed` / `extensionsRequired`, tolerating what an exporter wrote.

    Absent, not an array, or holding something that is not a string all mean
    the same thing to the checks below: there is no extension named there. A
    file that malformed is refused a few lines later by `read_glb`'s own
    guards, and refusing it HERE would answer with a sentence about Draco.
    """
    value = gltf.get(key)
    if not isinstance(value, list):
        return []
    return [entry for entry in value if isinstance(entry, str)]


def _texture_report(sizes: Sequence[tuple[str, int, int]]) -> tuple[int, tuple[int, int] | None]:
    """How many textures exceed 512 on a side, and the largest of them all."""
    oversized = sum(
        1 for _, width, height in sizes if width > MAX_TEXTURE_SIDE or height > MAX_TEXTURE_SIDE
    )
    largest: tuple[int, int] | None = None
    for _, width, height in sizes:
        if largest is None or width * height > largest[0] * largest[1]:
            largest = (width, height)
    return oversized, largest


def _count_triangles(gltf: dict[str, Any], mesh_nodes: Sequence[int]) -> int:
    """Triangles as the GPU will actually draw them: summed over NODES.

    Not over `meshes`. A mesh referenced by two nodes is drawn twice, and the
    budget this number is measured against is a budget on what a phone renders
    per frame, not on what the file stores once. On every file the pipeline
    produces the two are the same — `gltf-transform instance` is never run,
    because it deletes the node names the checkboxes stand on to save 17 KB —
    so the distinction only ever shows up on a file that came another way, and
    on that file the larger number is the true one.
    """
    nodes = gltf.get("nodes")
    if not isinstance(nodes, list):
        return 0
    total = 0
    for index in mesh_nodes:
        mesh_index = nodes[index].get("mesh")
        if isinstance(mesh_index, bool) or not isinstance(mesh_index, int):
            continue
        total += mesh_triangles(gltf, mesh_index)
    return total


def count_triangles(gltf: dict[str, Any]) -> int:
    """Every triangle the GPU draws, from the JSON alone — the door's and the worker's count.

    Raises `GlbError` on a broken index, like every other reader here.
    """
    return _count_triangles(gltf, mesh_node_indices(gltf))


def unknown_parts_warning(layers: Sequence[dict[str, Any]] | None) -> str | None:
    """«Модель прийнято; N деталей без групи …» for a manifest with «Інше» («Ж-2c»).

    Read from the manifest rather than from the classification, so the
    instant door, the confirmed job and the stored card all say the same
    sentence from the one list the file carries. None when nothing is
    unknown — a model whose every part has a group gets no warning at all.
    """
    for entry in layers or []:
        if entry.get("code") != battery_layers.OTHER:
            continue
        names = [name for name in entry.get("unknown_parts") or [] if isinstance(name, str)]
        if not names:
            return None
        return (
            f"Модель прийнято; {len(names)} деталей без групи показано в шарі «Інше»: "
            f"{_names(names)}"
        )
    return None


def _longest_side(box: Box) -> float:
    low, high = box
    return max(high[axis] - low[axis] for axis in range(3))


def _as_json_box(box: Box | None) -> dict[str, list[float]] | None:
    if box is None:
        return None
    low, high = box
    return {"min": [low[0], low[1], low[2]], "max": [high[0], high[1], high[2]]}


def _mesh_boxes(glb: Glb, mesh_nodes: Sequence[int]) -> dict[int, Box]:
    """The world box of every mesh node a scene actually reaches.

    A node no scene reaches gets no world matrix and is skipped rather than
    placed at the origin: the owner's export carries orphans from the CAD tree,
    and geometry nobody renders must not enlarge the box the camera frames.
    """
    world = node_world_matrices(glb.gltf)
    boxes: dict[int, Box] = {}
    for index in mesh_nodes:
        matrix = world.get(index)
        if matrix is None:
            continue
        box = mesh_node_box(glb, index, matrix)
        if box is not None:
            boxes[index] = box
    return boxes


def _refuse_container(raw: bytes) -> Glb:
    """Parse, or say the one thing a director can act on: this is not a .glb.

    Every `GlbError` becomes this same sentence, not only the ones raised by
    the header check. A `children` array holding a string, an accessor index
    past the end of the array — those are files that no reader will open, and
    the honest instruction for all of them is the same: export a binary glTF 2.0
    again. A 500 here would tell the director nothing and would put a file they
    chose off their own disk into the error log as a crash.
    """
    try:
        return read_glb(raw)
    except GlbError as exc:
        raise ValidationError(NOT_A_GLB_REFUSAL) from exc


def _refuse_by_structure(gltf: dict[str, Any], *, will_simplify: bool) -> dict[str, Any]:
    """The refusals the JSON chunk alone can answer, before any pass runs.

    Split out of `_refuse_by_measurement` for the server pipeline («Р-25»): the
    big door reads only the JSON chunk of a 500 MB export (`read_glb_json`) and
    asks these four questions at upload time, so a file that will be refused
    anyway is refused in a second rather than after twenty minutes of
    compression. None of the seven fixed passes changes an external URI, a
    required compressor, a triangle count or a mesh-node count — `prune` drops
    unused properties, `dedup` merges accessors, `weld` merges vertices — so
    the answer on the input is the answer the full check would give on the
    output.

    The triangle count is the exception since «Р-25d»: the conditional
    `simplify` pass lowers it. `will_simplify` is the big door's — it refuses
    only past `MAX_TRIANGLES_UPLOAD`, and the worker simplifies the rest. Every
    other caller holds the file to the viewer's `MAX_TRIANGLES`, and over it
    the refusal carries `HEAVY_MODEL_CODE` so the panel can re-send the file
    through the big door.

    Spec/gloss is deliberately NOT asked here: `metalrough` is the first pass
    and converts it, so the big door must accept what the instant door refuses.
    """
    external = external_uris(gltf)
    if external:
        raise ValidationError(
            f"Модель посилається на зовнішні файли: {_names(external)}. "
            "Експортуйте .glb із вбудованими текстурами"
        )

    required = _strings(gltf, "extensionsRequired")
    used = _strings(gltf, "extensionsUsed")

    # Spec/gloss is excluded here so that a file requiring it lands on its own
    # sentence below instead of on this one. The order of the refusals
    # puts this check first, and a file that trips both would otherwise be told
    # to turn off a compressor it never turned on.
    blocked = [
        name for name in required if name not in ALLOWED_EXTENSIONS and name != SPEC_GLOSS_EXTENSION
    ]
    if blocked:
        raise ValidationError(
            f"Модель потребує розширення, яке браузер не завантажить: {_names(blocked)}. "
            "Вимкніть стиснення Draco, meshopt і KTX2 при експорті"
        )

    all_nodes = gltf.get("nodes")
    # A malformed `nodes` is the reader's refusal below, not this one.
    node_count = len(all_nodes) if isinstance(all_nodes, list) else 0
    if node_count > MAX_NODES:
        raise ValidationError(
            f"Забагато вузлів у дереві моделі: {_grouped(node_count)}, "
            f"дозволено {_grouped(MAX_NODES)}. Експортуйте лише зібраний пакет"
        )

    mesh_nodes = mesh_node_indices(gltf)
    # «Ж-2c»: one of the few refusals left once names stopped refusing — a
    # file with nothing to draw is broken, whatever its names say.
    if not mesh_nodes:
        raise ValidationError(NO_MESHES_REFUSAL)
    triangles = _count_triangles(gltf, mesh_nodes)
    if triangles > MAX_TRIANGLES_UPLOAD:
        raise ValidationError(too_heavy_to_simplify_refusal(triangles))
    if triangles > MAX_TRIANGLES and not will_simplify:
        raise ValidationError(heavy_model_refusal(triangles), code=HEAVY_MODEL_CODE)

    if len(mesh_nodes) > MAX_MESH_NODES:
        raise ValidationError(
            f"Забагато деталей: {_grouped(len(mesh_nodes))} вузлів, "
            f"дозволено {_grouped(MAX_MESH_NODES)}"
        )

    return {
        "triangles": triangles,
        "mesh_nodes": len(mesh_nodes),
        "extensions": sorted(set(used) | set(required)),
    }


def _refuse_by_measurement(glb: Glb) -> dict[str, Any]:
    """Refusals 3 to 8 — the ones every model faces, battery or not.

    The structural four first (`_refuse_by_structure`), then the two that need
    more than the JSON: spec/gloss, which the server's `metalrough` repairs and
    the instant door does not, and the texture side, which needs the image
    bytes. Since 04.10.2026 a file that trips spec/gloss AND a count reads the
    count — the order changed with the split, and either sentence is true.

    Returns what was measured, which is stored beside the file. The question
    «ця модель була в нормі у вересні» has an answer only if the numbers that
    accepted the file were kept beside it.
    """
    gltf = glb.gltf
    structure = _refuse_by_structure(gltf, will_simplify=False)

    required = _strings(gltf, "extensionsRequired")
    used = _strings(gltf, "extensionsUsed")
    if SPEC_GLOSS_EXTENSION in required or SPEC_GLOSS_EXTENSION in used:
        raise ValidationError(
            f"Модель ще використовує {SPEC_GLOSS_EXTENSION} — увесь метал буде матовим. "
            "Виконайте gltf-transform metalrough"
        )

    sizes = image_sizes(glb)
    oversized, largest = _texture_report(sizes)
    if oversized and largest is not None:
        raise ValidationError(
            f"Текстури більші за {MAX_TEXTURE_SIDE}×{MAX_TEXTURE_SIDE}: {oversized} шт., "
            f"найбільша {largest[0]}×{largest[1]}. "
            f"Виконайте gltf-transform resize --width {MAX_TEXTURE_SIDE} "
            f"--height {MAX_TEXTURE_SIDE}"
        )

    return {
        "triangles": structure["triangles"],
        "mesh_nodes": structure["mesh_nodes"],
        "images": len(sizes),
        "max_texture": list(largest) if largest is not None else None,
        "extensions": structure["extensions"],
    }


def precheck_export(gltf: dict[str, Any], *, owner_kind: str) -> dict[str, Any]:
    """What the big door can refuse from the JSON chunk alone («Р-25»).

    The structural checks and nothing else. Until «Ж-2c» a battery was also
    refused here for a part name no rule knew; since then such a part lands
    in «Інше» and the model is accepted, so the names are not a door at all.
    `owner_kind` stays in the signature because the rules may yet differ by
    owner, and the callers already pass it.

    Triangles up to `MAX_TRIANGLES_UPLOAD` pass («Р-25d»): the worker
    simplifies what is over `MAX_TRIANGLES`.

    Returns the measured counts for the job's report — `triangles` among them,
    which is what the worker decides the `simplify` pass on.
    """
    del owner_kind
    try:
        return _refuse_by_structure(gltf, will_simplify=True)
    except GlbError as exc:
        raise ValidationError(NOT_A_GLB_REFUSAL) from exc


def _refuse_a_scene_that_is_not_a_pack(
    glb: Glb, classification: battery_layers.Classification
) -> tuple[Box | None, Box | None]:
    """The layout refusal, and the box the viewer's camera will frame.

    Returns (frame box, scene box). The frame box is the box of the CELLS,
    because that is what the battery is; the scene box is what the file
    happens to contain, which on the owner's own export is thirteen times
    wider, because the flat preparation layout for the nickel strips was
    exported lying beside the assembled pack. A size rule about the scene,
    not about names, so «Ж-2c» keeps it.
    """

    boxes = _mesh_boxes(glb, mesh_node_indices(glb.gltf))
    scene_box = box_union(boxes.values())
    cells_box = box_union(
        box for index, box in boxes.items() if classification.assignments.get(index) == "cells"
    )

    if scene_box is not None and cells_box is not None:
        cells_side = _longest_side(cells_box)
        if cells_side > 0:
            ratio = _longest_side(scene_box) / cells_side
            if ratio > MAX_SCENE_TO_CELLS_RATIO:
                raise ValidationError(
                    f"Сцена в {_decimal(ratio)} разів ширша за блок комірок — "
                    "поруч експортовано розкладку. Експортуйте лише зібраний пакет"
                )

    return cells_box or scene_box, scene_box


@dataclass(frozen=True)
class StampInputs:
    """What the stamp reads from the database («Р-25g-a»), loaded before the thread starts.

    `rows` are the rules in force (the card's and the plant's), `labels` the
    nine layers' names from `layer_labels`, `views` the card's saved stage
    views from `catalog_stage_views` — only the layers that differ from the
    defaults of `core.stage_views` (stage → layer code → shown / ghost /
    hidden). Empty everywhere is a stamp with no rules, the labels of
    `LAYERS` and the default views.
    """

    rows: tuple[battery_layers.RuleRow, ...] = ()
    labels: Mapping[str, str] = field(default_factory=dict)
    views: Mapping[str, Mapping[str, str]] = field(default_factory=dict)


NO_STAMP_INPUTS = StampInputs()

_DEFAULT_LABELS = {layer.code: layer.label_uk for layer in battery_layers.LAYERS}


def label_of(code: str, labels: Mapping[str, str]) -> str:
    """The layer's name on the tables: `layer_labels`, else the label `LAYERS` carries."""
    return labels.get(code) or _DEFAULT_LABELS.get(code, code)


def labelled(manifest: list[dict[str, Any]], labels: Mapping[str, str]) -> list[dict[str, Any]]:
    """The manifest with each `label_uk` read from `layer_labels` — same keys, same types."""
    return [{**entry, "label_uk": label_of(entry["code"], labels)} for entry in manifest]


def geometry_sha(glb: Glb) -> str:
    """The digest of the binary chunk — what a node rule is pinned to («Р-25g-a»).

    The stored file's own `sha256` changes at every publish, because the JSON
    chunk is rewritten; the binary chunk is never touched after the upload, so
    this digest names the geometry a node index points into, and a new upload
    of other geometry never inherits a rule about one of its nodes.
    """
    return hashlib.sha256(glb.bin).hexdigest()


def classify_with(glb: Glb, inputs: StampInputs) -> battery_layers.Classification:
    """The classifier over this file with the rules of `inputs`."""
    rules = battery_layers.PartRules.from_rows(inputs.rows, geometry_sha=geometry_sha(glb))
    return battery_layers.classify(glb.gltf, rules)


def _stamp(
    gltf: dict[str, Any],
    classification: battery_layers.Classification,
    labels: Mapping[str, str] | None = None,
) -> None:
    """Write the layer code, the group, the index and the name into every mesh node's `extras`.

    This is the whole reason the classification happens on the server. three.js
    hands `extras` back verbatim as `object.userData`, while it SANITISES the
    node name — «JST XH2.54 7P» arrives as `JST_XH254_7P` — so a viewer that
    matched on the CAD name would tick «сховати силовий провід» and hide
    nothing, reporting no error at all. A missing checkbox is a gap a director
    can see; a checkbox that does nothing is a lie about the model.

    An `extras` that is not an object is replaced rather than merged into. It
    is not a shape any exporter in this chain writes, and the alternative is a
    TypeError inside the upload of a file whose only fault is cosmetic.

    «Р-25g-a» adds three keys beside `layer`, and never renames or retypes it:
    `part` (the group key — `n:` and the normalised CAD name, or `a:` and the
    sorted materials of a nameless body), `pid` (the node's index in this file,
    which a rewrite of the JSON never moves) and `name_uk` (the name a rule
    gave, else the layer's label from `layer_labels`). The viewer overlays a
    draft by `part` / `pid` and never by the CAD name, for the reason above.
    """
    nodes = gltf.get("nodes")
    if not isinstance(nodes, list):
        return
    labels = labels or {}
    for index, code in classification.assignments.items():
        extras = nodes[index].get("extras")
        if not isinstance(extras, dict):
            extras = {}
            nodes[index]["extras"] = extras
        extras["layer"] = code
        extras["part"] = classification.parts.get(index, battery_layers.PART_NAMELESS)
        extras["pid"] = index
        extras["name_uk"] = classification.names.get(index) or label_of(code, labels)


def _stamp_root(
    gltf: dict[str, Any],
    layers: list[dict[str, Any]] | None,
    frame_box: dict[str, list[float]] | None,
    views: Mapping[str, Mapping[str, str]] | None = None,
) -> None:
    """Put the manifest and the camera box into the glTF's own root `extras`.

    `GLTFLoader` copies root extras straight into `gltf.userData`, so the
    viewer has both the moment the file finishes parsing and never makes a
    second request for them. That matters more than it looks: the checkbox
    column and the camera framing would otherwise arrive after the model is
    already on screen, and the panel would draw the battery once at the wrong
    size and then jump.

    They are stored in the database as well, in `catalog_media.layers` and
    `catalog_media.frame_box`, and the two are written by this same pass from
    the same values — which is what stops a list screen and a viewer from ever
    disagreeing about how many layers a model has.
    """
    extras = gltf.get("extras")
    if not isinstance(extras, dict):
        extras = {}
        gltf["extras"] = extras
    if layers is not None:
        extras["layers"] = layers
    if frame_box is not None:
        extras["frame_box"] = frame_box
    # «Р-25g-c»: a battery's file carries the EFFECTIVE view of all four
    # stages — the defaults of `core.stage_views` overlaid with the card's
    # saved differences — at every stamp, so the station needs no rule of its
    # own and a default changed in code reaches the file at its next stamp.
    # `views` is None only for a cell or a material, which have no layers. The
    # order is fixed (stages in `STAGES` order, each view in its default's
    # order), so the same file, rules and views give the same bytes.
    if views is not None:
        extras["stage_views"] = stage_views.effective(views)
        # «Р-25h»: which order of asking placed the layers above, so a model
        # stamped by an older one is found and rewritten once at start-up.
        extras["classifier"] = battery_layers.CLASSIFIER_VERSION
    else:
        extras.pop("stage_views", None)
        extras.pop("classifier", None)


def stamped_classifier(gltf: Mapping[str, Any]) -> int:
    """The classifier version a battery file was stamped by («Р-25h»).

    1 for a file without the key: it was stamped before the version existed,
    by the order that still had `difference` → «Холдер» — or never stamped.
    """
    extras = gltf.get("extras")
    value = extras.get("classifier") if isinstance(extras, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) else 1


def stamped_classifier_of(content: bytes, encoding: str = "gzip") -> int:
    """`stamped_classifier` of a stored model — synchronous, call it in a thread."""
    return stamped_classifier(read_stored(content, encoding).gltf)


def prepare_model(
    raw: bytes,
    *,
    owner_kind: str,
    limit: int = MAX_MODEL_BYTES,
    inputs: StampInputs | None = None,
) -> PreparedModel:
    """Measure, refuse, stamp, compress. Synchronous and slow — call it in a thread.

    The size check is here as well as in the router, and they answer with
    different statuses on purpose: the router refuses the REQUEST with 413
    before a byte is decoded, this refuses the VALUE with 422 for every other
    caller — the CI model-budget gate, and whatever imports a catalogue next.
    Both say the same sentence, because a director must not learn two different
    limits from two paths into the same table.

    `limit` is the model worker's door («Р-25»): it passes
    `MAX_STORED_MODEL_BYTES` for the output of its seven passes and gets the
    sentence that fits a file the server already compressed. Every other caller
    keeps the 6 MiB and today's sentence.

    `inputs` («Р-25g-a») are the rules, labels and stage views live at this
    moment, loaded by the caller; None stamps with none of them.
    """
    inputs = inputs or NO_STAMP_INPUTS
    if owner_kind not in OWNER_KINDS:
        raise ValueError(f"unknown owner kind {owner_kind!r}")
    if len(raw) > limit:
        if limit == MAX_MODEL_BYTES:
            raise ValidationError(too_large_refusal(len(raw)))
        raise ValidationError(stored_too_large_refusal(len(raw)))

    glb = _refuse_container(raw)
    try:
        report = _refuse_by_measurement(glb)

        classification: battery_layers.Classification | None = None
        frame_box: Box | None
        if owner_kind == "battery":
            # Only a battery has layers. A cell is one object and a material is
            # a connector or a reel of wire: classifying those against a table
            # of battery part names would refuse every one of them for a
            # «невідома деталь» that is the whole model.
            classification = classify_with(glb, inputs)
            frame_box, _scene = _refuse_a_scene_that_is_not_a_pack(glb, classification)
        else:
            frame_box = box_union(_mesh_boxes(glb, mesh_node_indices(glb.gltf)).values())

        layers = (
            labelled(classification.manifest, inputs.labels) if classification is not None else None
        )
        corrected = 0
        if classification is not None:
            _stamp(glb.gltf, classification, inputs.labels)
            # Before `apply_looks`, and only for a battery: it is the layer
            # codes that were just stamped which say which of the 62 nodes
            # wearing `Nickel` are the strip and which are the cell caps. A
            # cell or a material model has no layers, so nothing to scope by.
            corrected += split_by_layer(glb.gltf, classification.assignments)
        # Run for every owner, not only for a battery. The look table is keyed
        # on four material names measured on the pack; a cell's model carries
        # none of them and comes out byte-identical, so one code path is
        # cheaper than a branch that would have to be kept true.
        corrected += apply_looks(glb.gltf)

        json_box = _as_json_box(frame_box)
        _stamp_root(
            glb.gltf, layers, json_box, inputs.views if classification is not None else None
        )
        stamped = write_glb(glb)
    except GlbError as exc:
        # Everything the parser can still discover while the file is being
        # walked — an index past the end of an array, a matrix that is not
        # sixteen numbers. Same sentence as a bad header, because the repair is
        # the same one and a 500 would tell the director nothing.
        raise ValidationError(NOT_A_GLB_REFUSAL) from exc

    report["materials_corrected"] = corrected
    report["layers_resolved_by_material"] = (
        classification.by_material if classification is not None else None
    )
    # «Ж-2c»: how many parts the family words placed, and how many landed in
    # «Інше» — the two numbers that say how far this export is from the table.
    report["layers_resolved_by_family"] = (
        classification.by_family if classification is not None else None
    )
    report["layers_other"] = (
        sum(1 for code in classification.assignments.values() if code == battery_layers.OTHER)
        if classification is not None
        else None
    )

    return PreparedModel(
        # `mtime=0` so that re-compressing the same model twice produces the
        # same bytes. gzip stamps the current time into its header by default,
        # which would make two identical uploads two different blobs and turn
        # any byte-level comparison in a test or a backup diff into noise.
        content=gzip.compress(stamped, compresslevel=9, mtime=0),
        byte_size=len(stamped),
        # Of the DECOMPRESSED bytes, and that is the whole point: gzip is a
        # transport detail, and re-compressing an unchanged model at a
        # different level must not read as a new file behind an `immutable`
        # Cache-Control that is a month long.
        sha256=hashlib.sha256(stamped).hexdigest(),
        report=report,
        layers=layers,
        frame_box=json_box,
    )


# --- the restamp («Р-25g-a») ------------------------------------------------


@dataclass(frozen=True)
class Restamped:
    """A saved model with its names and layers written again, and what moved."""

    #: In the stored form it came in (gzip, `mtime=0`, or as it was).
    content: bytes
    #: The DECOMPRESSED length, as everywhere else.
    byte_size: int
    #: Of the DECOMPRESSED bytes — equal to the old one when nothing changed.
    sha256: str
    layers: list[dict[str, Any]]
    classification: battery_layers.Classification
    geometry_sha: str
    #: The mesh nodes in «Інше» before and after: the card's snapshot is reset
    #: only when this set moved (grey ↔ coloured), never for a name alone.
    other_before: frozenset[int]
    other_after: frozenset[int]


def _unpack(content: bytes, encoding: str) -> bytes:
    return gzip.decompress(content) if encoding == "gzip" else content


def _pack(stamped: bytes, encoding: str) -> bytes:
    # `mtime=0`, as `prepare_model` does: the same model twice is the same bytes.
    return gzip.compress(stamped, compresslevel=9, mtime=0) if encoding == "gzip" else stamped


def read_stored(content: bytes, encoding: str = "gzip") -> Glb:
    """A stored model parsed back — synchronous, call it in a thread."""
    try:
        return read_glb(_unpack(content, encoding))
    except (GlbError, OSError, EOFError) as exc:
        raise ValidationError(NOT_A_GLB_REFUSAL) from exc


def restamp(
    content: bytes, *, inputs: StampInputs, encoding: str = "gzip", pack: bool = True
) -> Restamped:
    """Write the names and layers into a saved model again. Pure; synchronous and slow.

    Only the JSON chunk changes, and in it only the `extras` the stamp owns:
    every node's `layer` / `part` / `pid` / `name_uk`, and the root's `layers`
    and `stage_views`. Geometry, textures, materials, the node tree and the
    binary chunk come out byte-identical — no `gltf-transform`, no metal
    correction again, no new camera box. The classifier runs over the CAD
    names the file still carries, with `inputs` — which is how an old file
    without `part` / `pid` gets them at its first publish.

    Idempotent: the same file and the same inputs give the same bytes and the
    same `sha256`, so a publish with nothing to change makes no new version.
    `pack=False` skips the gzip when only the digest is wanted.
    """
    glb = read_stored(content, encoding)
    meshes = mesh_node_indices(glb.gltf)
    nodes = glb.gltf.get("nodes") or []
    other_before = frozenset(
        index
        for index in meshes
        if isinstance(nodes[index].get("extras"), dict)
        and nodes[index]["extras"].get("layer") == battery_layers.OTHER
    )
    classification = classify_with(glb, inputs)
    layers = labelled(classification.manifest, inputs.labels)
    _stamp(glb.gltf, classification, inputs.labels)
    root = glb.gltf.get("extras")
    frame_box = root.get("frame_box") if isinstance(root, dict) else None
    _stamp_root(glb.gltf, layers, frame_box, inputs.views)
    stamped = write_glb(glb)
    return Restamped(
        content=_pack(stamped, encoding) if pack else stamped,
        byte_size=len(stamped),
        sha256=hashlib.sha256(stamped).hexdigest(),
        layers=layers,
        classification=classification,
        geometry_sha=geometry_sha(glb),
        other_before=other_before,
        other_after=frozenset(
            index
            for index, code in classification.assignments.items()
            if code == battery_layers.OTHER
        ),
    )


async def restamp_async(
    content: bytes, *, inputs: StampInputs, encoding: str = "gzip"
) -> Restamped:
    return await asyncio.to_thread(restamp, content, inputs=inputs, encoding=encoding)


# --- the photograph pipeline ----------------------------------------------


def _fit(image: Image.Image, side: int) -> Image.Image:
    """The picture with its longest edge at `side`, or untouched if already smaller."""
    if max(image.size) <= side:
        return image
    ratio = side / max(image.size)
    target = (max(1, round(image.width * ratio)), max(1, round(image.height * ratio)))
    return image.resize(target, Image.Resampling.LANCZOS)


def _webp(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="WEBP", quality=WEBP_QUALITY, method=4)
    return buffer.getvalue()


def prepare_photo(raw: bytes) -> PreparedPhoto:
    """Uploaded bytes in, two WebP images out. Synchronous and slow.

    The decode is `photo_service._decode`, called by name across the module
    boundary rather than copied. That is deliberate and it is about the two
    Ukrainian refusals it raises: «Зображення завелике» and the one that opens
    «Файл не є зображенням», which name a megapixel ceiling and a list of
    formats. Copied here they would drift the first time either was corrected,
    and the plant would then be told two different things about what a
    photograph may be, depending on whether it is going onto a person or onto
    a battery.

    WebP and not JPEG, unlike a worker's portrait: these pictures are of dark
    cases and bright metal against a workshop bench, and WebP at the same
    quality is roughly a third smaller on exactly that material. Nothing on the
    shop floor still runs a browser that cannot read it.
    """
    image = photo_service._decode(raw)
    full = _fit(image, PHOTO_LONG_SIDE)
    thumb = _fit(full, THUMB_SIDE)

    content = _webp(full)
    thumb_bytes = _webp(thumb)
    return PreparedPhoto(
        content=content,
        thumb=thumb_bytes,
        byte_size=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        thumb_sha256=hashlib.sha256(thumb_bytes).hexdigest(),
        report={
            "width": full.width,
            "height": full.height,
            "source_bytes": len(raw),
            "thumb_bytes": len(thumb_bytes),
        },
    )


def prepare_snapshot(raw: bytes) -> tuple[bytes, str]:
    """The browser's snapshot of a framed model, normalised into a stored thumbnail.

    Re-encoded rather than trusted, even though the panel is what produced it.
    What arrives is whatever `canvas.toBlob` was asked for by a frontend this
    module does not version with: a PNG four times the size, or a picture at
    the device pixel ratio of somebody's phone. Re-encoding costs milliseconds
    and makes every thumbnail in the catalogue the same thing.
    """
    image = photo_service._decode(raw)
    thumb = _webp(_fit(image, THUMB_SIDE))
    return thumb, hashlib.sha256(thumb).hexdigest()


# --- the owners -----------------------------------------------------------

# Which column of the discriminated union each owner kind fills. The table
# carries three real foreign keys with CASCADE rather than a `(kind, id)` pair,
# so that a battery card deleted from the panel takes its model with it instead
# of leaving a blob nothing points at in every nightly dump — see the model.
_OWNER_COLUMNS: dict[str, InstrumentedAttribute[int | None]] = {
    "battery": CatalogMedia.battery_id,
    "cell": CatalogMedia.cell_id,
    "material": CatalogMedia.material_id,
}

# The unique constraint the upsert resolves against, one per owner column. By
# name rather than by column list, because these are plain UNIQUE constraints
# and naming them is what makes the ON CONFLICT clause say out loud which rule
# it expects to collide with.
_OWNER_CONSTRAINTS = {
    "battery": "uq_catalog_media_battery_kind",
    "cell": "uq_catalog_media_cell_kind",
    "material": "uq_catalog_media_material_kind",
}

_OWNER_MISSING = {
    "battery": "Батарею не знайдено",
    "cell": "Елемент не знайдено",
    "material": "Матеріал не знайдено",
}

# Genitive, because every sentence they appear in reads «... для батареї «X»».
_OWNER_GENITIVE = {"battery": "батареї", "cell": "елемента", "material": "матеріалу"}

_KIND_WORD = {"photo": "фото", "model3d": "3D-модель"}

_MEDIA_MISSING = {
    "photo": "Фото не знайдено",
    "model3d": "3D-модель не знайдено",
}


def _owner_column(owner_kind: str) -> InstrumentedAttribute[int | None]:
    column = _OWNER_COLUMNS.get(owner_kind)
    if column is None:
        raise ValueError(f"unknown owner kind {owner_kind!r}")
    return column


async def _require_owner(db: AsyncSession, owner_kind: str, owner_id: int) -> str:
    """The owner's own name, or a Ukrainian 404 saying which kind was not found.

    Checked before anything is written, and the name is what the journal line
    prints: «Оновлено 3D-модель для батареї «PRO-6S3P-21700-EVE50E-01»» is a
    record somebody can read a year later, and an id is not.

    One narrow column is selected and never the row. `Material` carries a
    Decimal stock the caller has no use for and `BatteryConfig` carries thirty
    columns; this question is «does it exist and what is it called».
    """
    if owner_kind == "battery":
        stmt = select(BatteryConfig.name).where(BatteryConfig.id == owner_id)
    elif owner_kind == "cell":
        stmt = select(BatteryCell.code).where(BatteryCell.id == owner_id)
    elif owner_kind == "material":
        stmt = select(Material.name).where(Material.id == owner_id)
    else:
        raise ValueError(f"unknown owner kind {owner_kind!r}")

    name = (await db.execute(stmt)).scalar_one_or_none()
    if name is None:
        raise NotFoundError(_OWNER_MISSING[owner_kind])
    return str(name)


# --- storage --------------------------------------------------------------


def _values(kind: str, prepared: PreparedModel | PreparedPhoto) -> dict[str, Any]:
    """The columns one accepted file writes, whichever kind of file it is."""
    if isinstance(prepared, PreparedModel):
        return {
            "kind": kind,
            "content": prepared.content,
            "content_type": MODEL_CONTENT_TYPE,
            # The gzipped bytes ARE what is stored, and the response hands them
            # to the browser with this exact string in `Content-Encoding`. 57 %
            # off the wire, no nginx change, and no per-request CPU — the file
            # is compressed once, at upload, at level 9.
            "content_encoding": "gzip",
            "byte_size": prepared.byte_size,
            "sha256": prepared.sha256,
            # A replaced model invalidates the snapshot taken of the old one.
            # Left in place it would be a thumbnail of a different battery, and
            # that is worse than the file name the card falls back to.
            "thumb": None,
            "thumb_sha256": None,
            "report": prepared.report,
            # Wrapped in an object rather than stored as the bare array, because
            # the column is `Mapped[dict[str, Any] | None]`. The viewer never
            # reads this column — it reads the same manifest out of the file's
            # own root `extras`, which IS a bare array.
            "layers": {"layers": prepared.layers} if prepared.layers is not None else None,
            "frame_box": prepared.frame_box,
            # Cleared on every write; `store(confirmed_by_name=…)` sets the pair.
            # A file put on a card through the instant door was confirmed by
            # being uploaded, and the stamp of the model it replaced would
            # otherwise outlive that model («Р-25»).
            "confirmed_at": None,
            "confirmed_by_name": None,
        }
    return {
        "kind": kind,
        "content": prepared.content,
        "content_type": PHOTO_CONTENT_TYPE,
        # WebP is already compressed; gzip over it buys nothing but CPU.
        "content_encoding": "identity",
        "byte_size": prepared.byte_size,
        "sha256": prepared.sha256,
        "thumb": prepared.thumb,
        "thumb_sha256": prepared.thumb_sha256,
        "report": prepared.report,
        "layers": None,
        "frame_box": None,
        "confirmed_at": None,
        "confirmed_by_name": None,
    }


async def store(
    db: AsyncSession,
    *,
    owner_kind: str,
    owner_id: int,
    kind: str,
    prepared: PreparedModel | PreparedPhoto,
    actor_name: str,
    confirmed_by_name: str | None = None,
    owner_name: str | None = None,
    journal: str | None = None,
    also_journal: Sequence[str] = (),
) -> CatalogMedia:
    """Put a file on a card, replacing whatever was there. Returns the stored row.

    An upsert against the natural key rather than select-then-insert
    (invariant 8, the shape `save_worker_photo` uses): two directors on one card
    would otherwise race between the read and the write, and the loser would get
    an IntegrityError where a replaced file was meant.

    The three keywords are the confirm of a queued model («Р-25»): it writes
    the job's result with `actor_name` = who uploaded it and
    `confirmed_by_name` = who pressed «Підтвердити», under its own journal line
    and in the same transaction that deletes the job. `owner_name` spares a
    second lookup when the caller has already read it. `also_journal` are
    lines written after the store's own, by the same person, in the same
    commit — «показано на столах: N змін» of a confirm with drafts.
    """
    if kind not in MEDIA_KINDS:
        raise ValueError(f"unknown media kind {kind!r}")
    if owner_name is None:
        owner_name = await _require_owner(db, owner_kind, owner_id)

    values = _values(kind, prepared)
    values[_owner_column(owner_kind).key] = owner_id
    values["uploaded_by_name"] = actor_name
    # The pair is written on every store, so a file the 6 MB path puts over a
    # confirmed model does not keep a «підтвердив …» nobody pressed for it.
    confirmed = confirmed_by_name is not None
    values["confirmed_at"] = func.now() if confirmed else None
    values["confirmed_by_name"] = confirmed_by_name

    # Everything except the owner, the kind and who first uploaded it: the
    # original uploader is a tombstone and a replacement is not a new file's
    # birth. A confirm is the exception: the panel reads the uploader and the
    # confirmer as one stamp, «завантажив {хто}, підтвердив {хто}», so the
    # uploader is the one behind this file and not whoever put the first model
    # on the card. `updated_at` moves
    # on its own — the column carries `onupdate`.
    kept = {"kind", _owner_column(owner_kind).key}
    if not confirmed:
        kept.add("uploaded_by_name")
    replaced = {column: value for column, value in values.items() if column not in kept}
    stmt = (
        pg_insert(CatalogMedia)
        .values(**values)
        .on_conflict_do_update(
            constraint=_OWNER_CONSTRAINTS[owner_kind],
            set_=replaced,
        )
        .returning(CatalogMedia)
    )
    row = (await db.scalars(stmt)).one()

    size = (
        f"{_megabytes(prepared.byte_size)} МБ"
        if isinstance(prepared, PreparedModel)
        else f"{prepared.byte_size // 1024} КБ"
    )
    db.add(
        AdminActionLog(
            # The confirm is the confirmer's act; the upload behind it was
            # journaled under the uploader's name when it was queued.
            admin_name=confirmed_by_name or actor_name,
            # «Каталог» and deliberately not «Фото»: core/journal_policy.py
            # purges «Фото» after thirty days because a roster portrait is
            # personal data with a retention rule, while a catalogue change is
            # a change to what the plant builds and is kept forever. Being a
            # value outside KEEP_FOREVER_SQL's exclusion list, it needs no
            # migration to be kept.
            action_type="Каталог",
            description=journal
            or (
                f"Оновлено {_KIND_WORD[kind]} для "
                f"{_OWNER_GENITIVE[owner_kind]} «{owner_name}» ({size})"
            ),
        )
    )
    for line in also_journal:
        db.add(
            AdminActionLog(
                admin_name=confirmed_by_name or actor_name,
                action_type="Каталог",
                description=line,
            )
        )
    await db.commit()
    return row


async def store_snapshot(
    db: AsyncSession,
    *,
    owner_kind: str,
    owner_id: int,
    thumb: bytes,
    thumb_sha256: str,
) -> None:
    """Attach the snapshot the browser took of a model's first framed view.

    There is no renderer in the backend image and there is deliberately no glTF
    library to add one, so this is the only way a model gets a thumbnail at all.
    It is not journalled: it is not a decision anybody made, it is the panel
    finishing the upload it was already told about a second earlier, and a
    second «Каталог» line per model would make the journal harder to read for
    no fact it does not already carry.
    """
    await _require_owner(db, owner_kind, owner_id)
    column = _owner_column(owner_kind)
    result = await db.execute(
        select(CatalogMedia).where(column == owner_id, CatalogMedia.kind == "model3d")
    )
    row = result.scalar_one_or_none()
    if row is None:
        raise NotFoundError(_MEDIA_MISSING["model3d"])

    row.thumb = thumb
    row.thumb_sha256 = thumb_sha256
    await db.commit()


async def load(db: AsyncSession, *, owner_kind: str, owner_id: int, kind: str) -> CatalogMedia:
    """The stored row, bytes and all. The one place that reads `content`."""
    if kind not in MEDIA_KINDS:
        raise ValueError(f"unknown media kind {kind!r}")
    column = _owner_column(owner_kind)
    result = await db.execute(
        select(CatalogMedia).where(column == owner_id, CatalogMedia.kind == kind)
    )
    row = result.scalar_one_or_none()
    if row is None:
        raise NotFoundError(_MEDIA_MISSING[kind])
    return row


async def load_thumb(
    db: AsyncSession, *, owner_kind: str, owner_id: int, kind: str
) -> tuple[bytes, str]:
    """The 512-pixel thumbnail and its digest, without reading the file itself.

    A separate query and not `load(...).thumb`, and the whole table exists for
    this reason: the model is 4.6 MB and the thumbnail is a few tens of
    kilobytes, and a catalogue screen drawing thirty cards would otherwise pull
    a hundred and forty megabytes out of Postgres to show thirty small pictures.

    A model whose snapshot has not come back yet has no thumbnail, and the
    refusal says what to do about it rather than 404-ing on the whole card.
    """
    if kind not in MEDIA_KINDS:
        raise ValueError(f"unknown media kind {kind!r}")
    column = _owner_column(owner_kind)
    result = await db.execute(
        select(CatalogMedia.thumb, CatalogMedia.thumb_sha256).where(
            column == owner_id, CatalogMedia.kind == kind
        )
    )
    row = result.first()
    if row is None:
        raise NotFoundError(_MEDIA_MISSING[kind])
    if row.thumb is None or row.thumb_sha256 is None:
        raise NotFoundError(
            "Мініатюру ще не збережено — відкрийте модель у переглядачі, щоб панель зробила знімок"
        )
    return row.thumb, row.thumb_sha256


async def remove(
    db: AsyncSession, *, owner_kind: str, owner_id: int, kind: str, actor_name: str
) -> None:
    """Take a file off a card. The card falls back to its name and its numbers."""
    if kind not in MEDIA_KINDS:
        raise ValueError(f"unknown media kind {kind!r}")
    owner_name = await _require_owner(db, owner_kind, owner_id)
    column = _owner_column(owner_kind)
    result = await db.execute(
        select(CatalogMedia).where(column == owner_id, CatalogMedia.kind == kind)
    )
    row = result.scalar_one_or_none()
    if row is None:
        raise NotFoundError(_MEDIA_MISSING[kind])

    await db.delete(row)
    db.add(
        AdminActionLog(
            admin_name=actor_name,
            action_type="Каталог",
            description=(
                f"Видалено {_KIND_WORD[kind]} з {_OWNER_GENITIVE[owner_kind]} «{owner_name}»"
            ),
        )
    )
    await db.commit()


async def versions_for(
    db: AsyncSession, owner_kind: str, owner_ids: Sequence[int]
) -> dict[int, dict[str, str | None]]:
    """Which of these cards carry media, and the cache key of each file.

    Versions only — never the bytes, and this is the promise the whole table
    was split out to keep. `list_battery_configs` runs when the print screen
    opens and `get_materials` runs on every warehouse screen; a model dragged
    into either of those by accident is 4.6 MB per card.

    The value is the first sixteen characters of the digest, which is what goes
    into the `?v=` of the URL. Sixteen hex characters is sixty-four bits — a
    collision between two files in one plant's catalogue is not a thing that
    happens — and the whole digest in every row of a list is bytes nobody reads.

    Owners with no media at all are simply absent, rather than present with
    three nulls: the caller already has to handle the missing key for a card
    created after the query ran.
    """
    if not owner_ids:
        return {}
    column = _owner_column(owner_kind)
    result = await db.execute(
        select(column, CatalogMedia.kind, CatalogMedia.sha256, CatalogMedia.thumb_sha256).where(
            column.in_(owner_ids)
        )
    )

    versions: dict[int, dict[str, str | None]] = {}
    for owner_id, kind, digest, thumb_digest in result.all():
        if owner_id is None:
            continue
        entry = versions.setdefault(
            owner_id, {"photo": None, "model3d": None, "model3d_thumb": None}
        )
        entry[kind] = digest[:16]
        if kind == "model3d":
            entry["model3d_thumb"] = thumb_digest[:16] if thumb_digest else None
    return versions


def stored_view(row: CatalogMedia) -> dict[str, Any]:
    """What the panel learns after a file lands on a card — an upload, a confirm,
    or a photo taken from a shop's page («Ж-4d»). One shape for all three, so
    the panel parses one answer."""
    return {
        "kind": row.kind,
        # The cache key the panel appends as `?v=`. Sixteen hex characters
        # of the digest of the DECOMPRESSED file, so re-gzipping an
        # unchanged model does not read as a replacement.
        "v": row.sha256[:16],
        "thumb_v": row.thumb_sha256[:16] if row.thumb_sha256 else None,
        "byte_size": row.byte_size,
        "report": row.report,
        # The manifest, so the panel can list «Комірки 21700 — 162» the
        # moment the upload is accepted. It is also inside the stored file
        # as root extras, which is where the viewer reads it from; the two
        # are the same list, written once by the classifier. Unwrapped from
        # the object the jsonb column holds it in, so the answer carries the
        # bare array the file does. Null for a photograph, and for a model
        # on a cell or a material, where the layer rules do not run.
        "layers": (row.layers or {}).get("layers"),
        # «Ж-2c»: the model is accepted, and this says which parts landed in
        # «Інше». Null when every part has a group, and for a photograph.
        "warning": unknown_parts_warning((row.layers or {}).get("layers")),
    }


def media_block(versions: dict[int, dict[str, str | None]], owner_id: int) -> dict[str, str | None]:
    """The `media` key of one list row, with every field present.

    A helper and not an inline `.get`, because three separate list builders —
    batteries, cells, materials — have to produce the SAME three keys. A row
    that silently lacked `model3d_thumb` would be a card whose thumbnail never
    appears, on one screen out of three, with nothing anywhere saying why.
    """
    found = versions.get(owner_id)
    return {
        "photo": found["photo"] if found else None,
        "model3d": found["model3d"] if found else None,
        "model3d_thumb": found["model3d_thumb"] if found else None,
    }


# --- the async wrappers ---------------------------------------------------
#
# Every CPU step above runs in a thread here and nowhere else, which is the
# rule `photo_service` states and the reason its `process_photo` is
# synchronous: the functions stay callable from a test and from the CI budget
# gate with no event loop in sight, and the one place that has a loop is the
# one place that has to hand the work to a thread. A 4.6 MB glTF chunk parsed,
# classified, stamped and re-serialised on the loop is every tablet in the
# plant waiting for one director's upload.


async def prepare_model_async(
    raw: bytes, *, owner_kind: str, inputs: StampInputs | None = None
) -> PreparedModel:
    return await asyncio.to_thread(prepare_model, raw, owner_kind=owner_kind, inputs=inputs)


async def prepare_photo_async(raw: bytes) -> PreparedPhoto:
    return await asyncio.to_thread(prepare_photo, raw)


async def prepare_snapshot_async(raw: bytes) -> tuple[bytes, str]:
    return await asyncio.to_thread(prepare_snapshot, raw)
