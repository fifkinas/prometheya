"""Binary glTF 2.0, read and written by hand, because no library may be added.

«Ж-2» stores one optimised `.glb` per battery card in `bytea` and, at upload,
writes a layer code into the `extras` of every mesh node so the browser can
hide «силовий провід» with a checkbox. Both halves need the glTF JSON — the
upload validator to measure the file before accepting it, the classifier to
rewrite it — and neither needs a single vertex.

**Why there is no glTF library here.** The backend image installs
`requirements.txt` and nothing else; a Python glTF reader (`pygltflib`,
`trimesh`) would be a new dependency in an image that already carries an ONNX
runtime, and every one of them exists to decode buffers — accessors into numpy
arrays, meshes into scene graphs — which is precisely the work this module must
NOT do. A GLB is two chunks behind a twelve-byte header: a JSON document and a
blob. The owner's own export is 145,808,700 B and its JSON chunk is under two
megabytes, so `json.loads` on it costs milliseconds while decoding its buffers
would cost gigabytes of RAM. The measurements of 05.09.2026 (docs/roadmap.md,
«Ж-2 — what the measurements of 05.09.2026 changed») are what settled this:
everything the feature asks — 245 mesh nodes, 19 CAD names, per-node bounding
boxes, texture sizes, the triangle count — is answerable out of the JSON chunk
plus the PNG/WebP headers inside the blob.

**Bounding boxes without vertices.** glTF *requires* `min` and `max` on a
POSITION accessor (spec §5.1.1, "POSITION accessor MUST have its min and max
properties defined"). So a node's box is eight corners transformed by the
node's world matrix, and the file is never decoded. This is also why the
pipeline's `quantize` step is harmless here: KHR_mesh_quantization moves the
dequantisation into the node transform, and a reader that composes transforms —
which this one does — gets the right answer, while a reader that trusted raw
POSITION values would be out by the quantisation scale.

**Everything raises GlbError.** This module parses a file a director chose off
their own disk. A truncated chunk header, a `children` array holding the string
"3", an accessor index past the end — none of those may reach FastAPI as an
`IndexError`, because a 500 tells the person nothing about what to do next. The
callers turn `GlbError` into the Ukrainian refusal that names the cause.

What this module does not do: it does not know what a layer is, it does not
know the size limits, and it does not touch the database. Those live in the
validator and the classifier that import it.
"""

from __future__ import annotations

import io
import json
import struct
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, BinaryIO

from PIL import Image, UnidentifiedImageError

from core.image_formats import CLIENT_IMAGE_FORMATS

# The three magic numbers of the container, little-endian, as they appear in
# the file: "glTF", "JSON", "BIN\0".
GLB_MAGIC = 0x46546C67
CHUNK_JSON = 0x4E4F534A
CHUNK_BIN = 0x004E4942

# How many pixels a texture inside the container may decode to before Pillow
# refuses to open it. `image_sizes` never calls `load()`, so a bomb costs
# nothing here — but `Image.MAX_IMAGE_PIXELS` is a PROCESS-WIDE global, and
# `services/photo_service.py` writes it as well. Two modules writing one global
# is a trap: whichever imports last would silently decide the ceiling for the
# other, and a lowered ceiling there would start refusing workers' photographs
# from this file's import alone. The assignment below therefore only ever
# tightens what it finds, and carries the same 32 000 000 photo_service uses,
# so import order cannot change either module's behaviour.
MAX_TEXTURE_PIXELS = 32_000_000
if Image.MAX_IMAGE_PIXELS is None or Image.MAX_IMAGE_PIXELS > MAX_TEXTURE_PIXELS:
    Image.MAX_IMAGE_PIXELS = MAX_TEXTURE_PIXELS

# An axis-aligned box as ((min_x, min_y, min_z), (max_x, max_y, max_z)).
# A plain tuple rather than a dataclass because `frame_box` is stored as jsonb
# and every consumer wants the six numbers, not an object.
Box = tuple[tuple[float, float, float], tuple[float, float, float]]

# Column-major, the layout glTF itself uses: element `col * 4 + row`.
IDENTITY: tuple[float, ...] = (
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0,
)  # fmt: skip


class GlbError(ValueError):
    """The container or its JSON is malformed. Message is English, for the log.

    A `ValueError` and not a `ValidationError` on purpose: this module knows
    that byte 4 is not 2, not that the director should re-export the model. The
    Ukrainian refusal is composed by the caller, which knows which upload form
    the person is standing in front of.
    """


@dataclass(frozen=True)
class Glb:
    """A parsed container: the JSON chunk as a dict, the BIN chunk as bytes.

    Frozen because the classifier rewrites the *contents* of `gltf` (adding
    `extras` to nodes) and then re-emits the file; what must never happen is a
    second `Glb` sharing a mutated `bin` with the first. `bin` is `b""` when
    the file carries no BIN chunk, which is legal and happens for a model whose
    buffers are all external — see `external_uris`.
    """

    gltf: dict[str, Any]
    bin: bytes


def read_glb(raw: bytes) -> Glb:
    """Parse a binary glTF container. Raises GlbError on anything malformed.

    Chunks after the first two are skipped rather than rejected: the spec
    explicitly reserves unknown chunk types for future extensions and tells
    readers to ignore them, and a file that carries one is not a file the plant
    should refuse.

    The JSON chunk's padding is stripped before decoding. The spec pads it with
    spaces, which `json.loads` tolerates as trailing whitespace anyway, but
    exporters exist that pad with NUL — and a NUL is a decode error that would
    otherwise read as "the JSON does not decode" on a file that is fine.
    """
    if len(raw) < 12:
        raise GlbError(f"not a GLB: {len(raw)} bytes, the header alone is 12")

    magic, version, declared = struct.unpack_from("<III", raw, 0)
    if magic != GLB_MAGIC:
        raise GlbError(f"not a GLB: magic is 0x{magic:08X}, expected 0x{GLB_MAGIC:08X}")
    if version != 2:
        raise GlbError(f"unsupported glTF container version {version}, only 2 is read")
    if declared != len(raw):
        # Almost always a truncated upload rather than a broken exporter, and
        # the two numbers are what tells the difference in the log.
        raise GlbError(f"GLB declares {declared} bytes, the file holds {len(raw)}")

    gltf: dict[str, Any] | None = None
    binary = b""
    offset = 12
    while offset + 8 <= len(raw):
        chunk_length, chunk_type = struct.unpack_from("<II", raw, offset)
        start = offset + 8
        end = start + chunk_length
        if end > len(raw):
            raise GlbError(
                f"chunk at byte {offset} claims {chunk_length} bytes, "
                f"only {len(raw) - start} remain"
            )
        payload = raw[start:end]
        if gltf is None:
            if chunk_type != CHUNK_JSON:
                raise GlbError(f"first chunk is type 0x{chunk_type:08X}, a GLB must open with JSON")
            gltf = _decode_json(payload)
        elif chunk_type == CHUNK_BIN and not binary:
            binary = payload
        offset = end

    if gltf is None:
        raise GlbError("GLB carries no chunks at all")
    return Glb(gltf=gltf, bin=binary)


class GlbJsonTooLargeError(GlbError):
    """The JSON chunk declares more bytes than the caller will read («Р-25»).

    Its own class because the caller answers it with its own sentence — the
    size, not «this is not a .glb» — and it carries the declared length so that
    sentence can name it.
    """

    def __init__(self, declared: int, limit: int) -> None:
        super().__init__(f"JSON chunk declares {declared} bytes, the limit is {limit}")
        self.declared = declared
        self.limit = limit


def read_glb_json(fileobj: BinaryIO, *, max_json_bytes: int) -> dict[str, Any]:
    """The JSON chunk of a GLB on disk, without reading a byte of its BIN chunk.

    The big upload door of «Р-25» takes a file of up to 500 MB, and four of the
    refusals a model faces — external files, blocked extensions, triangles,
    mesh nodes — are answered by the JSON alone, and are answered the same way
    before the seven passes as after them (none of the passes changes a node
    count, a triangle count or a URI). So the route reads 12 + 8 + the JSON
    chunk's bytes and refuses at upload time what would otherwise be refused
    after twenty minutes of compression.

    The checks `read_glb` makes on a whole file are made here on the header:
    the magic, the version, the declared length against the file's length (a
    truncated upload), and a first chunk that is JSON and fits in the file. A
    JSON chunk past `max_json_bytes` raises `GlbJsonTooLargeError` BEFORE it is read,
    because the length is the one number a hostile file can make enormous.
    """
    fileobj.seek(0, io.SEEK_END)
    size = fileobj.tell()
    fileobj.seek(0)

    header = fileobj.read(12)
    if len(header) < 12:
        raise GlbError(f"not a GLB: {len(header)} bytes, the header alone is 12")
    magic, version, declared = struct.unpack("<III", header)
    if magic != GLB_MAGIC:
        raise GlbError(f"not a GLB: magic is 0x{magic:08X}, expected 0x{GLB_MAGIC:08X}")
    if version != 2:
        raise GlbError(f"unsupported glTF container version {version}, only 2 is read")
    if declared != size:
        raise GlbError(f"GLB declares {declared} bytes, the file holds {size}")

    chunk_header = fileobj.read(8)
    if len(chunk_header) < 8:
        raise GlbError("GLB carries no chunks at all")
    chunk_length, chunk_type = struct.unpack("<II", chunk_header)
    if chunk_type != CHUNK_JSON:
        raise GlbError(f"first chunk is type 0x{chunk_type:08X}, a GLB must open with JSON")
    if 20 + chunk_length > size:
        raise GlbError(f"chunk at byte 12 claims {chunk_length} bytes, only {size - 20} remain")
    if chunk_length > max_json_bytes:
        raise GlbJsonTooLargeError(chunk_length, max_json_bytes)

    return _decode_json(fileobj.read(chunk_length))


def write_glb(glb: Glb) -> bytes:
    """Re-emit the container, so that `read_glb(write_glb(g)).gltf == g.gltf`.

    The two paddings differ and both are the spec's: the JSON chunk is padded
    with SPACES (0x20) so that a reader concatenating it stays valid JSON, the
    BIN chunk with ZEROS so that a bufferView reaching into the pad reads
    defined bytes. Getting them the wrong way round produces a file three.js
    loads and Blender rejects, which is the worst kind of bug to find later.

    `ensure_ascii=False` keeps the CAD part names as UTF-8 instead of blowing
    every non-ASCII character up into a `\\uXXXX` escape — the classifier's
    layer titles are Ukrainian, and escaping them would grow the JSON chunk for
    no reader's benefit. `separators` drops the whitespace `json.dumps` puts in
    by default: on a chunk with 245 nodes that is tens of kilobytes of spaces
    stored in Postgres and shipped to a phone.

    A BIN chunk is written only when there are bytes for it. An empty BIN chunk
    is legal but pointless, and omitting it keeps a round trip byte-identical
    for a JSON-only file.
    """
    payload = json.dumps(glb.gltf, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    json_chunk = payload + b" " * (-len(payload) % 4)
    total = 12 + 8 + len(json_chunk)

    bin_chunk = b""
    if glb.bin:
        bin_chunk = glb.bin + b"\x00" * (-len(glb.bin) % 4)
        total += 8 + len(bin_chunk)

    out = bytearray()
    out += struct.pack("<III", GLB_MAGIC, 2, total)
    out += struct.pack("<II", len(json_chunk), CHUNK_JSON)
    out += json_chunk
    if bin_chunk:
        out += struct.pack("<II", len(bin_chunk), CHUNK_BIN)
        out += bin_chunk
    return bytes(out)


def parent_map(gltf: dict[str, Any]) -> dict[int, int]:
    """Child node index -> parent node index. Roots are simply absent.

    This is what the layer classifier walks: from a mesh node upwards to the
    first ancestor not named `Geom3D*`, which resolved 286/286 nodes on the
    owner's export. glTF stores only `children`, so the inverse has to be built
    once rather than searched per node — on 286 nodes that is the difference
    between one pass and 286 scans.

    A node claimed as a child twice is rejected. The spec forbids it (the node
    hierarchy must be a set of disjoint trees) and the walk upwards would
    otherwise depend on which parent happened to be visited last.
    """
    nodes = _array(gltf, "nodes")
    parents: dict[int, int] = {}
    for index, node in enumerate(nodes):
        for child in _children(node, index, len(nodes)):
            if child in parents:
                raise GlbError(
                    f"node {child} is a child of both node {parents[child]} and node {index}"
                )
            parents[child] = index
    return parents


def node_world_matrices(gltf: dict[str, Any]) -> dict[int, tuple[float, ...]]:
    """Node index -> its world matrix, 16 floats, column-major. Roots included.

    Walked from the scenes rather than over `nodes`, because a node's world
    matrix is only defined by the path that reaches it. A node no scene reaches
    is skipped and gets no entry: the owner's file carries such orphans from the
    CAD export, and giving them a matrix would put geometry nobody renders into
    the `frame_box`.

    Composition is `parent @ local`, both column-major, done by hand below. No
    numpy: importing it here to multiply a few hundred 4x4s would pull a
    seventy-megabyte dependency into the request path for arithmetic that costs
    microseconds in plain Python, and numpy's row-major default is a standing
    invitation to transpose the scene by accident.

    Already-visited nodes are skipped, which is what makes a malformed file with
    a cycle (`0 -> 1 -> 0`) terminate instead of hanging a worker process.
    """
    nodes = _array(gltf, "nodes")
    world: dict[int, tuple[float, ...]] = {}

    for scene_index, scene in enumerate(_array(gltf, "scenes")):
        roots = scene.get("nodes", [])
        if not isinstance(roots, list):
            raise GlbError(f"scene {scene_index} has a non-array 'nodes'")
        stack: list[tuple[int, tuple[float, ...]]] = [
            (_index(root, len(nodes), f"scene {scene_index} root"), IDENTITY)
            for root in reversed(roots)
        ]
        while stack:
            index, parent = stack.pop()
            if index in world:
                continue
            node = nodes[index]
            matrix = _matmul(parent, _local_matrix(node, index))
            world[index] = matrix
            for child in reversed(_children(node, index, len(nodes))):
                stack.append((child, matrix))

    return world


def mesh_node_box(glb: Glb, node_index: int, matrix: tuple[float, ...]) -> Box | None:
    """The world-space axis-aligned box of one mesh node, or None.

    None means "this node contributes no measurable geometry": it carries no
    mesh, or a primitive of its mesh has no POSITION accessor, or that accessor
    has no `min`/`max`. The last case is a file outside the spec — POSITION MUST
    carry both — and the honest answer is to leave the node out of the frame
    rather than to decode its buffer, which is the one thing this module exists
    not to do.

    The box is the axis-aligned box OF THE TRANSFORMED CORNERS, not the
    transformed box: under a rotation those differ, and taking the second gives
    a frame that clips the model. Eight corners per primitive is the whole cost.

    A normalized accessor's bounds are decoded first -- see `_decoded_bound`.
    """
    nodes = _array(glb.gltf, "nodes")
    node = _entry(nodes, node_index, "node")
    if "mesh" not in node:
        return None
    mesh = _entry(_array(glb.gltf, "meshes"), _int(node["mesh"], "node mesh"), "mesh")
    accessors = _array(glb.gltf, "accessors")

    boxes: list[Box] = []
    for primitive in _primitives(mesh):
        attributes = primitive.get("attributes")
        if not isinstance(attributes, dict) or "POSITION" not in attributes:
            return None
        accessor = _entry(accessors, _int(attributes["POSITION"], "POSITION accessor"), "accessor")
        low = accessor.get("min")
        high = accessor.get("max")
        if not isinstance(low, list) or not isinstance(high, list):
            return None
        if len(low) < 3 or len(high) < 3:
            return None
        boxes.append(
            _transformed_box(
                matrix,
                _decoded_bound(accessor, low, "accessor min"),
                _decoded_bound(accessor, high, "accessor max"),
            )
        )

    return box_union(boxes)


def box_union(boxes: Iterable[Box]) -> Box | None:
    """The smallest box containing all of them, or None for an empty sequence.

    None rather than a zero-sized box at the origin, because the origin is a
    real place: a scene bounded by nothing and a scene bounded to a point at
    (0,0,0) would frame the camera identically, and only one of them is a bug.
    """
    low: list[float] | None = None
    high: list[float] | None = None
    for box_min, box_max in boxes:
        if low is None or high is None:
            low = list(box_min)
            high = list(box_max)
            continue
        for axis in range(3):
            low[axis] = min(low[axis], box_min[axis])
            high[axis] = max(high[axis], box_max[axis])
    if low is None or high is None:
        return None
    return ((low[0], low[1], low[2]), (high[0], high[1], high[2]))


def mesh_triangles(gltf: dict[str, Any], mesh_index: int) -> int:
    """Triangles in one mesh, summed over its primitives.

    Counted off accessor `count` fields alone — an indexed primitive draws
    `indices.count / 3` triangles, a non-indexed one `POSITION.count / 3` — so a
    300 000-triangle budget is checked without reading an index buffer.

    Only mode 4 (TRIANGLES) counts. Strips and fans (5, 6) would be `count - 2`
    each and lines and points are not triangles at all, but the pipeline's own
    output is triangle soup on every primitive, so a strip appearing here means
    the file did not come through the pipeline. Counting it as zero
    under-reports rather than over-reports, and the budget gate is the wrong
    place to learn about an exporter nobody has seen.
    """
    mesh = _entry(_array(gltf, "meshes"), mesh_index, "mesh")
    accessors = _array(gltf, "accessors")

    total = 0
    for primitive in _primitives(mesh):
        mode = primitive.get("mode", 4)
        if _int(mode, "primitive mode") != 4:
            continue
        if "indices" in primitive:
            source = _entry(accessors, _int(primitive["indices"], "indices accessor"), "accessor")
        else:
            attributes = primitive.get("attributes")
            if not isinstance(attributes, dict) or "POSITION" not in attributes:
                continue
            source = _entry(
                accessors, _int(attributes["POSITION"], "POSITION accessor"), "accessor"
            )
        total += _int(source.get("count", 0), "accessor count") // 3
    return total


def image_sizes(glb: Glb) -> list[tuple[str, int, int]]:
    """(mime, width, height) for every entry of `images`, in file order.

    The 512-pixel texture rule is the CSP rule wearing another hat: the plain
    export's textures cost 874.6 MiB of VRAM and no shop-floor phone displays
    it, so the size has to be known before the upload is accepted. It is read
    out of the image HEADER — `Image.open` parses the first few dozen bytes and
    `.size` is filled in from them; `load()` is never called, so a 4096x4096
    WebP costs a few hundred bytes of work instead of 64 MB of RGBA.

    An image with a `uri` instead of a `bufferView` yields `("", 0, 0)`. There
    is nothing to measure — the bytes are not in the file — and it is
    `external_uris` that turns such a model away, because a texture the browser
    would fetch over the network is blocked by `connect-src 'self'` and the
    model arrives untextured with no error anywhere.
    """
    buffers = _array(glb.gltf, "buffers")
    views = _array(glb.gltf, "bufferViews")

    sizes: list[tuple[str, int, int]] = []
    for index, image in enumerate(_array(glb.gltf, "images")):
        if "bufferView" not in image:
            sizes.append(("", 0, 0))
            continue
        view = _entry(views, _int(image["bufferView"], "image bufferView"), "bufferView")
        buffer = _entry(buffers, _int(view.get("buffer", 0), "bufferView buffer"), "buffer")
        if "uri" in buffer:
            # The bytes live in a sidecar file the upload never received.
            sizes.append(("", 0, 0))
            continue
        start = _int(view.get("byteOffset", 0), "bufferView byteOffset")
        length = _int(view.get("byteLength", 0), "bufferView byteLength")
        if start < 0 or length < 0 or start + length > len(glb.bin):
            raise GlbError(
                f"image {index} points at bytes {start}..{start + length} "
                f"of a BIN chunk holding {len(glb.bin)}"
            )
        sizes.append(_measure_image(glb.bin[start : start + length], image, index))
    return sizes


def external_uris(gltf: dict[str, Any]) -> list[str]:
    """Every `uri` on a buffer or an image, in that order.

    A GLB is meant to be self-contained, and one that is not is a model that
    loads on this machine — where the sidecar sits next to it — and is blank on
    the shop floor. `connect-src 'self'` in `nginx-ssl.conf` blocks the fetch,
    and three.js reports a missing texture as a material without one rather than
    as an error, so nobody would be told. The upload refuses on this list being
    non-empty.
    """
    uris: list[str] = []
    for key in ("buffers", "images"):
        for entry in _array(gltf, key):
            uri = entry.get("uri")
            if uri is not None:
                if not isinstance(uri, str):
                    raise GlbError(f"a {key} entry has a non-string 'uri'")
                uris.append(uri)
    return uris


def mesh_node_indices(gltf: dict[str, Any]) -> list[int]:
    """Every node index carrying a `mesh`, ascending.

    These are the 245 nodes the checkboxes stand on: the classifier writes a
    layer code into each one's `extras`, and the browser reads it back off
    `object.userData`. Matching on the CAD name in the browser instead silently
    does nothing, because `GLTFLoader` sanitises `JST XH2.54 7P` into
    `JST_XH254_7P` — which is the whole reason the classification happens on
    this side at all.
    """
    return [index for index, node in enumerate(_array(gltf, "nodes")) if "mesh" in node]


# --- the container's JSON chunk -------------------------------------------


def _decode_json(payload: bytes) -> dict[str, Any]:
    """The JSON chunk as a dict, or GlbError. Padding stripped, see read_glb."""
    try:
        parsed = json.loads(payload.rstrip(b" \t\r\n\x00").decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GlbError(f"the JSON chunk does not decode: {exc}") from exc
    if not isinstance(parsed, dict):
        raise GlbError(f"the JSON chunk is a {type(parsed).__name__}, not an object")
    return parsed


# --- guarded lookups ------------------------------------------------------
#
# Everything below exists so that no caller ever sees an IndexError, a KeyError
# or a TypeError out of this module. A director's own file reaches here, and
# «щось пішло не так» is not an answer they can act on; a GlbError naming the
# node or the accessor is what the refusal is written from.


def _array(gltf: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """A top-level glTF array of objects. Absent means empty, not malformed."""
    value = gltf.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        raise GlbError(f"glTF '{key}' is a {type(value).__name__}, not an array")
    for position, entry in enumerate(value):
        if not isinstance(entry, dict):
            raise GlbError(f"glTF {key}[{position}] is a {type(entry).__name__}, not an object")
    return value


def _entry(items: list[dict[str, Any]], index: int, what: str) -> dict[str, Any]:
    """items[index], with the out-of-range case named rather than raised."""
    if index < 0 or index >= len(items):
        raise GlbError(f"{what} index {index} is outside the {len(items)} declared")
    return items[index]


def _index(value: Any, count: int, what: str) -> int:
    """An index out of the JSON, checked against how many there are."""
    index = _int(value, what)
    if index < 0 or index >= count:
        raise GlbError(f"{what} index {index} is outside the {count} declared nodes")
    return index


def _int(value: Any, what: str) -> int:
    """A JSON number as an int. `bool` is rejected: True would read as index 1."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise GlbError(f"{what} is {value!r}, expected an integer")
    return value


def _number(value: Any, what: str) -> float:
    """A JSON number as a float, for matrices and bounding-box corners."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise GlbError(f"{what} is {value!r}, expected a number")
    return float(value)


def _children(node: dict[str, Any], index: int, count: int) -> list[int]:
    """A node's `children` as checked indices. Absent means no children."""
    children = node.get("children")
    if children is None:
        return []
    if not isinstance(children, list):
        raise GlbError(f"node {index} has a non-array 'children'")
    return [_index(child, count, f"node {index} child") for child in children]


def _primitives(mesh: dict[str, Any]) -> list[dict[str, Any]]:
    """A mesh's primitives. Required by the spec, so absent is malformed."""
    primitives = mesh.get("primitives")
    if not isinstance(primitives, list):
        raise GlbError("a mesh has no 'primitives' array")
    for position, primitive in enumerate(primitives):
        if not isinstance(primitive, dict):
            raise GlbError(f"mesh primitive {position} is not an object")
    return primitives


# --- 4x4 arithmetic, column-major -----------------------------------------


def _local_matrix(node: dict[str, Any], index: int) -> tuple[float, ...]:
    """A node's own transform: its `matrix`, or its translation/rotation/scale.

    `matrix` wins when both are present. That combination is invalid glTF and
    no exporter writes it, but a file that does has to resolve one way, and the
    explicit 16 numbers are the less surprising of the two.
    """
    raw = node.get("matrix")
    if raw is not None:
        if not isinstance(raw, list) or len(raw) != 16:
            raise GlbError(f"node {index} has a 'matrix' that is not 16 numbers")
        return tuple(_number(value, f"node {index} matrix element") for value in raw)

    tx, ty, tz = _vector(node.get("translation"), 3, (0.0, 0.0, 0.0), index, "translation")
    qx, qy, qz, qw = _vector(node.get("rotation"), 4, (0.0, 0.0, 0.0, 1.0), index, "rotation")
    sx, sy, sz = _vector(node.get("scale"), 3, (1.0, 1.0, 1.0), index, "scale")

    # Quaternion (x, y, z, w) to a rotation basis, then each basis column
    # scaled — which is exactly T * R * S, the order glTF fixes (spec §3.7.3).
    # Written out instead of multiplying three matrices because the composed
    # form is what every reference implementation carries and it is easier to
    # check against one than to check three multiplications.
    xx, yy, zz = qx * qx, qy * qy, qz * qz
    xy, xz, yz = qx * qy, qx * qz, qy * qz
    wx, wy, wz = qw * qx, qw * qy, qw * qz
    return (
        (1.0 - 2.0 * (yy + zz)) * sx, (2.0 * (xy + wz)) * sx, (2.0 * (xz - wy)) * sx, 0.0,
        (2.0 * (xy - wz)) * sy, (1.0 - 2.0 * (xx + zz)) * sy, (2.0 * (yz + wx)) * sy, 0.0,
        (2.0 * (xz + wy)) * sz, (2.0 * (yz - wx)) * sz, (1.0 - 2.0 * (xx + yy)) * sz, 0.0,
        tx, ty, tz, 1.0,
    )  # fmt: skip


def _vector(
    value: Any,
    length: int,
    default: tuple[float, ...],
    index: int,
    what: str,
) -> tuple[float, ...]:
    """A node's translation/rotation/scale, or the identity value for it."""
    if value is None:
        return default
    if not isinstance(value, list) or len(value) != length:
        raise GlbError(f"node {index} has a '{what}' that is not {length} numbers")
    return tuple(_number(element, f"node {index} {what}") for element in value)


def _matmul(a: tuple[float, ...], b: tuple[float, ...]) -> tuple[float, ...]:
    """a @ b for two column-major 4x4s: the parent transform applied to a local one."""
    out = [0.0] * 16
    for col in range(4):
        for row in range(4):
            out[col * 4 + row] = (
                a[row] * b[col * 4]
                + a[4 + row] * b[col * 4 + 1]
                + a[8 + row] * b[col * 4 + 2]
                + a[12 + row] * b[col * 4 + 3]
            )
    return tuple(out)


# glTF 2.0, accessor.min / accessor.max: the bounds of a normalized integer
# accessor are stored in the component's own integer space, not in the decoded
# float space the shader sees, so every consumer has to decode them itself.
# Skipping that is silent and enormous rather than slightly wrong:
# `KHR_mesh_quantization` stores positions as normalized SHORT, so an undecoded
# box comes out 32767 times too large. The camera would frame empty space, and
# a scene that mixes one plain-float primitive into quantized ones would measure
# a 32767x size ratio and be refused as "a layout exported beside the pack".
# Maps componentType -> (divisor, is_signed); FLOAT and UNSIGNED_INT are absent
# because the spec forbids `normalized` on them, and a file that sets it anyway
# is left undecoded rather than mangled.
_NORMALIZED_COMPONENTS: dict[int, tuple[float, bool]] = {
    5120: (127.0, True),  # BYTE
    5121: (255.0, False),  # UNSIGNED_BYTE
    5122: (32767.0, True),  # SHORT
    5123: (65535.0, False),  # UNSIGNED_SHORT
}


def _decoded_bound(
    accessor: dict[str, Any], values: list[Any], what: str
) -> tuple[float, float, float]:
    """One accessor bound as three floats, decoded if the accessor is normalized."""
    x, y, z = (_number(values[axis], what) for axis in range(3))
    if not accessor.get("normalized"):
        return (x, y, z)
    component = _NORMALIZED_COMPONENTS.get(_int(accessor.get("componentType"), "componentType"))
    if component is None:
        return (x, y, z)
    divisor, signed = component
    if signed:
        # The spec's clamp: -128/127 and -32768/32767 both decode to exactly -1.
        return (max(x / divisor, -1.0), max(y / divisor, -1.0), max(z / divisor, -1.0))
    return (x / divisor, y / divisor, z / divisor)


def _transformed_box(
    matrix: tuple[float, ...],
    low: tuple[float, float, float],
    high: tuple[float, float, float],
) -> Box:
    """The world box of the eight corners of a local [min, max] box."""
    lx, ly, lz = low
    hx, hy, hz = high

    out_low = [float("inf")] * 3
    out_high = [float("-inf")] * 3
    for x in (lx, hx):
        for y in (ly, hy):
            for z in (lz, hz):
                point = (
                    matrix[0] * x + matrix[4] * y + matrix[8] * z + matrix[12],
                    matrix[1] * x + matrix[5] * y + matrix[9] * z + matrix[13],
                    matrix[2] * x + matrix[6] * y + matrix[10] * z + matrix[14],
                )
                for axis in range(3):
                    out_low[axis] = min(out_low[axis], point[axis])
                    out_high[axis] = max(out_high[axis], point[axis])

    return (
        (out_low[0], out_low[1], out_low[2]),
        (out_high[0], out_high[1], out_high[2]),
    )


# --- texture headers ------------------------------------------------------


def _measure_image(payload: bytes, image: dict[str, Any], index: int) -> tuple[str, int, int]:
    """One embedded texture's (mime, width, height), read from its header only."""
    try:
        # JPEG, PNG and WebP only — what glTF allows (WebP through
        # EXT_texture_webp) and the only decoders that may see uploaded bytes
        # (core/image_formats.py). A TIFF texture is refused below as "not an
        # image" without its decoder ever running.
        opened = Image.open(io.BytesIO(payload), formats=CLIENT_IMAGE_FORMATS)
        width, height = opened.size
        detected = opened.format
    except Image.DecompressionBombError as exc:
        # Its own clause: DecompressionBombError descends straight from
        # Exception, so the tuple below never catches it. A texture declaring a
        # canvas this large is a bomb aimed at a reader that would call load();
        # this one does not, and still refuses the file rather than passing an
        # absurd size on to the 512-pixel check.
        raise GlbError(f"image {index} declares more than {MAX_TEXTURE_PIXELS} pixels") from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise GlbError(f"image {index} is {len(payload)} bytes that are not an image") from exc

    mime = image.get("mimeType")
    if isinstance(mime, str) and mime:
        return (mime, width, height)
    # `mimeType` is required only when the image is a bufferView, and files
    # exist that omit it anyway. Pillow's own verdict ("WEBP", "PNG", "JPEG")
    # is a better answer than an empty string, which the extension check would
    # read as "no texture here".
    return (f"image/{detected.lower()}" if detected else "", width, height)
