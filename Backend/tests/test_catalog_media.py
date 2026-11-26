"""Catalog media: what an upload is allowed to be, and what it becomes once stored.

Every model that reaches this code was exported by one person on one PC with a
CAD tool nobody here maintains, and the failure it produces on the shop floor is
silent -- a card that opens to a blank grey box, on a wall tablet, with no
console anybody will read. So the validator refuses early and in Ukrainian, and
each refusal names the measurement that caused it and the command that repairs
it. This file is one class per refusal, because a refusal whose sentence drifts
is worse than no refusal at all: the director follows the instruction, the file
is refused again, and the feature is abandoned.

Models are built here rather than committed as a fixture. A 4.6 MB .glb in the
repository would be an unreadable diff for the rest of the project's life, it
would slow every clone, and it would pin the tests to one export of one article
-- while `make_glb` below pins them to the one thing that actually matters,
which is the shape of the JSON the reader walks.

Two facts the numbers here stand on, both measured on the owner's own
`6S3P_50S_STR.glb` on 05.09.2026:

- The optimised pack is 271,088 triangles across 245 mesh nodes. The ceiling is
  500,000, not the 300,000 the roadmap first carried, because an 8S4P pack is
  about 400,000 and the lower number would have refused the owner's next
  article on the day he sent it.
- The delivered file contains the assembled pack AND the flat preparation
  layout beside it, which stretches the scene box to 13x the width of the block
  of cells. That is refusal 11, and the ratio it trips on is 4.0.
"""

import gzip
import json
import struct
import time

import pytest
from sqlalchemy import select

from core import battery_layers
from core.errors import ValidationError
from core.glb import read_glb
from core.security import create_kiosk_token
from database.models import BatteryCell, BatteryConfig, CatalogMedia, Material
from services import catalog_media_service as media

pytestmark = pytest.mark.db

GLB_MAGIC = 0x46546C67
CHUNK_JSON = 0x4E4F534A
CHUNK_BIN = 0x004E4942

# The seven layers, in the order the checkboxes are drawn, and the CAD name that
# resolves to each. Taken from the owner's export, not invented, but for the
# holder: the first export's `Difference` was the holder (his decision of
# 05.09.2026), and since «Р-25h» that CAD artefact name says nothing by itself,
# so the holder here is named by its family word. `kvadrat_` is a prefix rather
# than a name because the strip is cut per pack.
CELL_NAME = "Cell_21700 _Sams_50S"
HOLDER_NAME = "Holder"
STRIP_NAME = "kvadrat_1"


def _padded(payload: bytes, filler: bytes) -> bytes:
    return payload + filler * ((4 - len(payload) % 4) % 4)


def make_glb(gltf: dict, bin_chunk: bytes = b"") -> bytes:
    """A binary glTF container around this JSON. Not validated on the way out.

    Deliberately dumb: the tests need to produce containers the validator
    REFUSES, so anything that corrected the JSON here would quietly disarm half
    the file.
    """
    body = _padded(json.dumps(gltf, ensure_ascii=False).encode("utf-8"), b" ")
    chunks = struct.pack("<II", len(body), CHUNK_JSON) + body
    if bin_chunk:
        blob = _padded(bin_chunk, b"\x00")
        chunks += struct.pack("<II", len(blob), CHUNK_BIN) + blob
    return struct.pack("<III", GLB_MAGIC, 2, 12 + len(chunks)) + chunks


def a_part(name: str, *, material: int | None = None, triangles: int = 4) -> dict:
    """One CAD part: the named group, a `Geom3D` wrapper, and the mesh under it.

    The wrapper is the whole reason the classifier walks UP rather than reading
    the mesh node's own name: in the real export every mesh node is called
    `Geom3D` or `Geom3D_12`, and the name that means something is the parent's.
    """
    return {"name": name, "material": material, "triangles": triangles}


def a_model(
    parts: list[dict],
    *,
    materials: list[str] | None = None,
    extensions_used: list[str] | None = None,
    extensions_required: list[str] | None = None,
    texture_side: int | None = None,
    box: tuple[list[float], list[float]] | None = None,
    boxes: dict[str, tuple[list[float], list[float]]] | None = None,
) -> bytes:
    """A container holding one node per part, each with its own accessor.

    `boxes` overrides the bounds per part NAME, which is how the layout refusal
    is reproduced without building a second scene: give the cells a small box
    and one other part a huge one, and the scene is a pack with a layout beside
    it exactly as the exporter writes it.
    """
    default_box = box or ([-0.1, -0.1, -0.1], [0.1, 0.1, 0.1])
    nodes: list[dict] = []
    meshes: list[dict] = []
    accessors: list[dict] = []
    roots: list[int] = []

    for part in parts:
        low, high = (boxes or {}).get(part["name"], default_box)
        accessors.append(
            {
                "componentType": 5126,
                "count": 3 * part["triangles"],
                "type": "VEC3",
                "min": list(low),
                "max": list(high),
            }
        )
        primitive: dict = {
            "attributes": {"POSITION": len(accessors) - 1},
            "mode": 4,
        }
        if part["material"] is not None:
            primitive["material"] = part["material"]
        meshes.append({"primitives": [primitive]})

        mesh_index = len(meshes) - 1
        nodes.append({"name": "Geom3D", "mesh": mesh_index})
        nodes.append({"name": part["name"], "children": [len(nodes) - 1]})
        roots.append(len(nodes) - 1)

    gltf: dict = {
        "asset": {"version": "2.0"},
        "scenes": [{"nodes": roots}],
        "scene": 0,
        "nodes": nodes,
        "meshes": meshes,
        "accessors": accessors,
    }
    if materials:
        gltf["materials"] = [{"name": name} for name in materials]
    if extensions_used:
        gltf["extensionsUsed"] = extensions_used
    if extensions_required:
        gltf["extensionsRequired"] = extensions_required
    if texture_side:
        # A real PNG header is enough: the reader reads the size and never decodes.
        png = _png(texture_side)
        gltf["images"] = [{"bufferView": 0, "mimeType": "image/png"}]
        gltf["bufferViews"] = [{"buffer": 0, "byteOffset": 0, "byteLength": len(png)}]
        gltf["buffers"] = [{"byteLength": len(png)}]
        return make_glb(gltf, png)
    return make_glb(gltf)


def _png(side: int) -> bytes:
    """A PNG of the given square size, produced by Pillow, header and all."""
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (side, side), (128, 128, 128)).save(buffer, format="PNG")
    return buffer.getvalue()


def a_pack(**kwargs) -> bytes:
    """The smallest thing the validator calls a battery: cells, strip, holder."""
    return a_model(
        [a_part(CELL_NAME), a_part(STRIP_NAME), a_part(HOLDER_NAME)],
        **kwargs,
    )


def an_assembly(bodies: list[tuple[str | None, str | None]]) -> dict:
    """The SimLab shape of both owner exports, as a glTF dict.

    Node 0 is unnamed and carries only the axis matrix; node 1 is the CAD's
    root assembly; under it a named cell part (so the assembly has a named
    part below it, which is what makes it the root and not a part) and one
    body per `(part name or None, material name or None)`. A body with no part
    name hangs from the assembly through an unnamed node, exactly as the 39
    nameless bodies of `3S4P_EVE50PL.glb` do.
    """
    materials: list[str] = []
    nodes: list[dict] = [
        {"matrix": [1, 0, 0, 0, 0, 0, -1, 0, 0, 1, 0, 0, 0, 0, 0, 1], "children": [1]},
        {"name": "Assembly-424", "children": []},
    ]
    meshes: list[dict] = []

    def body(part: str | None, material: str | None) -> int:
        primitive: dict = {"attributes": {"POSITION": 0}, "mode": 4}
        if material is not None:
            if material not in materials:
                materials.append(material)
            primitive["material"] = materials.index(material)
        meshes.append({"primitives": [primitive]})
        nodes.append({"name": "Geom3D", "mesh": len(meshes) - 1})
        leaf = len(nodes) - 1
        nodes.append({"name": part, "children": [leaf]} if part else {"children": [leaf]})
        return len(nodes) - 1

    nodes[1]["children"].append(body(CELL_NAME, None))
    for part, material in bodies:
        nodes[1]["children"].append(body(part, material))

    gltf: dict = {
        "asset": {"version": "2.0"},
        "scenes": [{"nodes": [0]}],
        "scene": 0,
        "nodes": nodes,
        "meshes": meshes,
        "accessors": [
            {
                "componentType": 5126,
                "count": 3,
                "type": "VEC3",
                "min": [0.0, 0.0, 0.0],
                "max": [0.1, 0.1, 0.1],
            }
        ],
    }
    if materials:
        gltf["materials"] = [{"name": name} for name in materials]
    return gltf


def message_of(excinfo) -> str:
    return str(excinfo.value)


class TestTheContainer:
    """What is not a binary glTF 2.0 file is refused before anything is measured."""

    def test_a_gltf_folder_export_is_refused(self):
        with pytest.raises(ValidationError) as excinfo:
            media.prepare_model(b'{"asset": {"version": "2.0"}}', owner_kind="battery")
        assert ".glb" in message_of(excinfo)

    def test_an_obj_is_refused(self):
        with pytest.raises(ValidationError) as excinfo:
            media.prepare_model(b"v 0.0 0.0 0.0\nf 1 1 1\n", owner_kind="battery")
        assert ".glb" in message_of(excinfo)

    def test_a_truncated_file_is_refused(self):
        raw = a_pack()
        with pytest.raises(ValidationError):
            media.prepare_model(raw[:20], owner_kind="battery")

    def test_the_size_refusal_names_the_pipeline(self):
        """413 is raised by the router; the sentence is this module's."""
        sentence = media.too_large_refusal(9 * 1024 * 1024)
        assert "6 МБ" in sentence
        assert "9,0 МБ" in sentence


class TestExternalFiles:
    """A .glb that is not self-contained renders blank and reports nothing."""

    def test_an_external_image_is_refused(self):
        gltf = json.loads(_json_of(a_pack()))
        gltf["images"] = [{"uri": "texture.png"}]
        with pytest.raises(ValidationError) as excinfo:
            media.prepare_model(make_glb(gltf), owner_kind="battery")
        assert "texture.png" in message_of(excinfo)

    def test_an_external_buffer_is_refused(self):
        gltf = json.loads(_json_of(a_pack()))
        gltf["buffers"] = [{"uri": "scene.bin", "byteLength": 4}]
        with pytest.raises(ValidationError) as excinfo:
            media.prepare_model(make_glb(gltf), owner_kind="battery")
        assert "scene.bin" in message_of(excinfo)


class TestExtensions:
    """The CSP guard: a decoder the browser may not load is refused at upload.

    This is the refusal with the least obvious cause and the worst symptom.
    `nginx-ssl.conf` sets `script-src 'self'` with no `wasm-unsafe-eval`, so a
    Draco or meshopt decoder cannot start on svarog.net.ua -- while `nginx.conf`
    on port 80, which is what the wall tablets are bookmarked to, has no CSP at
    all. A Draco model therefore works on the tablet the engineer tests on and
    is blank on the domain the director opens.
    """

    @pytest.mark.parametrize(
        "extension",
        ["KHR_draco_mesh_compression", "EXT_meshopt_compression", "KHR_texture_basisu"],
    )
    def test_a_wasm_decoder_is_refused(self, extension: str):
        with pytest.raises(ValidationError) as excinfo:
            media.prepare_model(
                a_pack(extensions_required=[extension]),
                owner_kind="battery",
            )
        assert extension in message_of(excinfo)

    def test_the_pipeline_extensions_are_allowed(self):
        prepared = media.prepare_model(
            a_pack(
                extensions_used=["KHR_mesh_quantization", "EXT_texture_webp"],
                extensions_required=["KHR_mesh_quantization", "EXT_texture_webp"],
            ),
            owner_kind="battery",
        )
        assert "KHR_mesh_quantization" in prepared.report["extensions"]

    def test_spec_gloss_is_refused_by_name(self):
        """three.js dropped it in r147: it renders matte, and raises nothing."""
        with pytest.raises(ValidationError) as excinfo:
            media.prepare_model(
                a_pack(extensions_used=[media.SPEC_GLOSS_EXTENSION]),
                owner_kind="battery",
            )
        assert "metalrough" in message_of(excinfo)


class TestTheBudget:
    """The three numbers a wall tablet's memory actually depends on."""

    def test_a_texture_above_512_is_refused(self):
        with pytest.raises(ValidationError) as excinfo:
            media.prepare_model(a_pack(texture_side=1024), owner_kind="battery")
        sentence = message_of(excinfo)
        assert "1024" in sentence
        assert "resize" in sentence

    def test_512_is_accepted(self):
        prepared = media.prepare_model(a_pack(texture_side=512), owner_kind="battery")
        assert prepared.report["max_texture"] == [512, 512]

    def test_too_many_triangles_is_refused(self):
        raw = a_model(
            [
                a_part(CELL_NAME, triangles=media.MAX_TRIANGLES + 1),
                a_part(STRIP_NAME),
                a_part(HOLDER_NAME),
            ]
        )
        total = media.count_triangles(read_glb(raw).gltf)
        with pytest.raises(ValidationError) as excinfo:
            media.prepare_model(raw, owner_kind="battery")
        # «Р-25d»: the instant door hands a heavy model to the big door — the
        # code is what the panel branches on, and the sentence names no
        # console command.
        assert excinfo.value.code == media.HEAVY_MODEL_CODE
        assert message_of(excinfo) == media.heavy_model_refusal(total)
        assert "gltf-transform" not in message_of(excinfo)

    def test_past_the_upload_ceiling_the_instant_door_says_cad(self):
        raw = a_model([a_part(CELL_NAME, triangles=media.MAX_TRIANGLES_UPLOAD + 1)])
        with pytest.raises(ValidationError) as excinfo:
            media.prepare_model(raw, owner_kind="battery")
        assert excinfo.value.code is None
        assert message_of(excinfo) == (
            "Модель завелика навіть для спрощення на сервері: 4 000 001 трикутників, "
            "стеля 4 000 000 — спростіть деталі в CAD"
        )

    def test_the_ceiling_admits_an_8s4p(self):
        """400,000 is the measured size of the owner's next article."""
        assert media.MAX_TRIANGLES >= 400_000

    def test_too_many_mesh_nodes_is_refused(self):
        parts = [a_part(CELL_NAME) for _ in range(media.MAX_MESH_NODES + 1)]
        with pytest.raises(ValidationError) as excinfo:
            media.prepare_model(a_model(parts), owner_kind="battery")
        assert str(media.MAX_MESH_NODES) in message_of(excinfo).replace(" ", " ").replace(
            " ", " "
        ) or "1 500" in message_of(excinfo)


class TestTheClassifier:
    """Every mesh node lands on a checkbox — «Інше» when nothing else names it («Ж-2c»)."""

    def test_the_seven_layers_are_counted(self):
        prepared = media.prepare_model(
            a_model(
                [a_part(CELL_NAME) for _ in range(3)] + [a_part(STRIP_NAME), a_part(HOLDER_NAME)]
            ),
            owner_kind="battery",
        )
        counts = {layer["code"]: layer["node_count"] for layer in prepared.layers or []}
        assert counts["cells"] == 3
        assert counts["weld_strip"] == 1
        assert counts["holder"] == 1

    def test_a_layer_the_pack_does_not_have_is_absent(self):
        """A battery without a balancer is a real product, not a zero row."""
        prepared = media.prepare_model(a_pack(), owner_kind="battery")
        codes = {layer["code"] for layer in prepared.layers or []}
        assert "balancer" not in codes

    def test_the_walk_goes_up_past_every_geom3d(self):
        """Three wrappers deep is still the same part -- the real export nests."""
        gltf = {
            "asset": {"version": "2.0"},
            "scenes": [{"nodes": [3]}],
            "nodes": [
                {"name": "Geom3D", "mesh": 0},
                {"name": "Geom3D_2", "children": [0]},
                {"name": "Geom3D_7", "children": [1]},
                {"name": CELL_NAME, "children": [2]},
            ],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "mode": 4}]}],
            "accessors": [
                {
                    "componentType": 5126,
                    "count": 3,
                    "type": "VEC3",
                    "min": [0.0, 0.0, 0.0],
                    "max": [0.1, 0.1, 0.1],
                }
            ],
        }
        prepared = media.prepare_model(make_glb(gltf), owner_kind="battery")
        assert (prepared.layers or [])[0]["code"] == "cells"

    def test_a_trailing_number_does_not_make_a_new_part(self):
        prepared = media.prepare_model(
            a_model([a_part(f"{CELL_NAME}_17"), a_part(STRIP_NAME), a_part(HOLDER_NAME)]),
            owner_kind="battery",
        )
        counts = {layer["code"]: layer["node_count"] for layer in prepared.layers or []}
        assert counts["cells"] == 1

    def test_the_material_rule_places_a_nameless_body(self):
        """A body under the root assembly with no part name is placed by its material.

        The SimLab shape both owner exports have: an unnamed node 0 carrying
        the axis matrix, the assembly under it, and the body hanging from the
        assembly through an unnamed node -- no part name anywhere above it.
        """
        prepared = media.prepare_model(
            make_glb(an_assembly([(None, "Nickel")])),
            owner_kind="battery",
        )
        counts = {layer["code"]: layer["node_count"] for layer in prepared.layers or []}
        assert counts["weld_strip"] == 1
        assert prepared.report["layers_resolved_by_material"] == 1

    def test_a_named_unknown_part_is_not_rescued_by_its_material(self):
        """`Bracket 4` is nickel, but a name the table lacks goes to «Інше», not the strip."""
        prepared = media.prepare_model(
            a_model(
                [a_part(CELL_NAME), a_part(HOLDER_NAME), a_part("Bracket 4", material=0)],
                materials=["Nickel"],
            ),
            owner_kind="battery",
        )
        counts = {layer["code"]: layer["node_count"] for layer in prepared.layers or []}
        assert counts["other"] == 1
        assert "weld_strip" not in counts

    def test_an_unknown_part_lands_in_other_by_name(self):
        prepared = media.prepare_model(
            a_model([a_part(CELL_NAME), a_part(HOLDER_NAME), a_part("Кронштейн 5")]),
            owner_kind="battery",
        )
        other = (prepared.layers or [])[-1]
        assert other["code"] == "other"
        assert other["unknown_parts"] == ["Кронштейн 5"]

    def test_a_flattened_export_is_accepted_into_other(self):
        """No named group anywhere: explode/flatten was used — shown, not refused («Ж-2c»)."""
        gltf = {
            "asset": {"version": "2.0"},
            "scenes": [{"nodes": [0]}],
            "nodes": [{"name": "Geom3D", "mesh": 0}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "mode": 4}]}],
            "accessors": [
                {
                    "componentType": 5126,
                    "count": 3,
                    "type": "VEC3",
                    "min": [0.0, 0.0, 0.0],
                    "max": [0.1, 0.1, 0.1],
                }
            ],
        }
        prepared = media.prepare_model(make_glb(gltf), owner_kind="battery")
        assert prepared.layers == [
            {"code": "other", "label_uk": "Інше", "node_count": 1, "unknown_parts": ["без назви"]}
        ]

    def test_a_cell_model_needs_no_layers_at_all(self):
        """A connector is one part: the CSP and size gates run, the layer rules do not."""
        prepared = media.prepare_model(
            a_model([a_part("Whatever the CAD called it")]),
            owner_kind="cell",
        )
        assert prepared.layers is None

    def test_a_material_model_needs_no_layers_at_all(self):
        prepared = media.prepare_model(
            a_model([a_part("Roll of something")]),
            owner_kind="material",
        )
        assert prepared.layers is None


class TestTheSecondCadTree:
    """«Р-25e»: the owner's second export, `3S4P_EVE50PL.glb` (24.10.2026).

    Its names are reproduced here, never its file: 150 MB has no place in the
    repository, and the shape of the JSON is the whole of what matters.
    """

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("insulating ring 21700#1", "insulating ring 21700"),
            ("Cell_21700_EVE 50PL_1", "cell_21700_eve 50pl"),
            ("insulating ring 21700#1_1", "insulating ring 21700"),
            ("insulating ring 21700_1#1", "insulating ring 21700"),
            ("Connector XT60H-F#1", "connector xt60h-f"),
            ("Insulating ring 21700", "insulating ring 21700"),
            ("Aluminum1", "aluminum1"),
        ],
    )
    def test_normalise_drops_the_copy_index_and_the_instance_mark(self, raw, expected):
        assert battery_layers.normalise(raw) == expected

    @pytest.mark.parametrize(
        ("name", "code"),
        [
            ("Cell_21700_EVE 50PL", "cells"),
            ("JST XH2.54 4P_1", "balancer"),
            ("Duct tape_2x6", "insulation"),
            ("Connector XT60H-F", "power"),
            ("Connector XT60H-F#1", "power"),
            ("insulating ring 21700#1_1", "insulation"),
        ],
    )
    def test_the_second_trees_names_are_known(self, name, code):
        """A name wins over the material: a named part's nickel is that part."""
        result = battery_layers.classify(an_assembly([(name, "Nickel")]))
        assert result.unresolved == []
        assert result.unresolved_nameless == []
        assert result.by_material == 0
        layers = list(result.assignments.values())
        assert layers.count(code) == (2 if code == "cells" else 1)
        assert "weld_strip" not in layers

    def test_the_root_assembly_is_not_a_part_name(self):
        """`Assembly-424` names the file; a body straight under it is nameless."""
        result = battery_layers.classify(an_assembly([(None, "Welding point")]))
        assert result.unresolved == []
        assert "weld_strip" in result.assignments.values()
        assert result.by_material == 1

    def test_a_single_part_model_keeps_its_one_name(self):
        """The topmost named node with nothing named below it IS the part."""
        gltf = an_assembly([])
        # Drop the assembly: the unnamed node 0 holds the cell part directly.
        gltf["nodes"][0]["children"] = [3]
        gltf["nodes"][1]["children"] = []
        result = battery_layers.classify(gltf)
        assert list(result.assignments.values()) == ["cells"]
        assert result.by_material == 0

    @pytest.mark.parametrize(
        ("material", "code"),
        [
            ("Welding point", "weld_strip"),
            ("Nickel", "weld_strip"),
            ("solder", "solder"),
            ("Paper1", "insulation"),
            ("Reinforced tape", "insulation"),
            ("Reinforced Black tape", "insulation"),
        ],
    )
    def test_a_nameless_body_is_placed_by_a_material_name(self, material, code):
        result = battery_layers.classify(an_assembly([(None, material)]))
        assert result.unresolved_nameless == []
        assert list(result.assignments.values()).count(code) == 1

    @pytest.mark.parametrize("appearance", ["[Color I05]", "[Color A05]", "*2"])
    def test_an_appearance_is_never_evidence(self, appearance):
        result = battery_layers.classify(an_assembly([(None, appearance), (None, appearance)]))
        assert result.unresolved == []
        assert result.unresolved_nameless == [appearance]
        assert result.nameless_bodies == 2

    def test_no_appearance_is_a_key_of_the_material_table(self):
        for key in battery_layers.MATERIAL_LAYERS:
            assert not key.startswith(("[", "*")), key

    def test_a_nameless_body_without_material_says_so(self):
        result = battery_layers.classify(an_assembly([(None, None)]))
        assert result.unresolved_nameless == ["без матеріалу"]

    def test_nameless_bodies_land_in_other_by_their_materials(self):
        prepared = media.prepare_model(
            make_glb(
                an_assembly(
                    [(None, "[Color I05]")] * 8
                    + [(None, "[Color A05]")] * 4
                    + [(None, "Welding point")]
                )
            ),
            owner_kind="battery",
        )
        other = (prepared.layers or [])[-1]
        assert other["code"] == "other"
        assert other["node_count"] == 12
        assert other["unknown_parts"] == ["без назви ([Color A05])", "без назви ([Color I05])"]

    def test_both_kinds_are_listed_in_one_warning(self):
        """A named unknown and a nameless body: one list, names first."""
        prepared = media.prepare_model(
            make_glb(an_assembly([("Unknown part", "Nickel"), (None, "[Color I05]")])),
            owner_kind="battery",
        )
        assert media.unknown_parts_warning(prepared.layers) == (
            "Модель прийнято; 2 деталей без групи показано в шарі «Інше»: "
            "Unknown part, без назви ([Color I05])"
        )

    def test_the_first_tree_still_classifies_as_before(self):
        """The reference names, under the SimLab assembly, land where they did."""
        result = battery_layers.classify(
            an_assembly(
                [
                    ("Kvadrat_1", "Nickel"),
                    ("JST XH2.54 7P", None),
                    ("od=4,6 cm id=2,4 cm", None),
                    ("Connector XT60H-F#1", None),
                    ("Insulating ring 21700_3", None),
                    ("Soldering balance", None),
                    ("Difference", "Connector cover1"),
                    (None, "solder"),
                ]
            )
        )
        # «Р-25h», deliberately: `Difference` straight under the assembly has
        # no part above it and a material that names nothing, so the CAD
        # artefact name lands in «Інше» and is listed, where it was «Холдер».
        assert result.unresolved == ["Difference"]
        assert result.unresolved_nameless == []
        assert result.by_material == 1
        # «Ж-2c»: the family words never touch a name the exact table knows.
        assert result.by_family == 0
        assert result.unknown_parts == ["Difference"]
        assert sorted(result.assignments.values()) == sorted(
            [
                "cells",
                "weld_strip",
                "balancer",
                "power",
                "power",
                "insulation",
                "solder",
                "other",
                "solder",
            ]
        )


class TestAHostileTree:
    """The classifier runs on a file somebody uploaded: its cost is bounded by size.

    Each test here is a shape that used to be quadratic — a name the copy-mark
    pattern re-tried from every position, a chain walked up from every node.
    The time limits are an order of magnitude above what the linear code takes
    on a slow runner and far below what the quadratic code took.
    """

    def test_a_50k_character_name_normalises_at_once(self):
        name = "_1" * 25_000 + "x"
        started = time.perf_counter()
        assert battery_layers.normalise(name) == name.lower()
        assert battery_layers.normalise("_1" * 25_000) == ""
        assert time.perf_counter() - started < 0.5

    def test_a_10k_deep_chain_classifies_at_once(self):
        """Every node in the chain carries a mesh and every tenth is named."""
        depth = 10_000
        nodes: list[dict] = []
        for index in range(depth):
            node: dict = {"mesh": 0}
            if index % 10 == 0:
                node["name"] = CELL_NAME
            if index + 1 < depth:
                node["children"] = [index + 1]
            nodes.append(node)
        gltf = {
            "asset": {"version": "2.0"},
            "scenes": [{"nodes": [0]}],
            "nodes": nodes,
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "mode": 4}]}],
        }
        started = time.perf_counter()
        result = battery_layers.classify(gltf)
        assert time.perf_counter() - started < 1.0
        # The top cell is the assembly of the nine below it: its own ten
        # bodies are nameless, and carry no material.
        assert result.unresolved == []
        assert result.nameless_bodies == 10
        assert list(result.assignments.values()).count("cells") == depth - 10
        assert list(result.assignments.values()).count("other") == 10

    def test_a_cycle_does_not_spin(self):
        gltf = {
            "asset": {"version": "2.0"},
            "scenes": [{"nodes": []}],
            "nodes": [
                {"name": CELL_NAME, "children": [1]},
                {"name": "Geom3D", "mesh": 0, "children": [0]},
            ],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "mode": 4}]}],
        }
        assert battery_layers.classify(gltf).assignments == {1: "cells"}

    def test_a_name_past_the_cap_lands_in_other_cut(self):
        """Never looked up — not by the table, not by the family words («cell» is in it)."""
        long_name = CELL_NAME + "x" * 1_000
        result = battery_layers.classify(an_assembly([(long_name, "Nickel")]))
        assert result.unresolved == [long_name[: battery_layers.MAX_NAME_CHARS] + "…"]
        assert result.unknown_parts == result.unresolved
        assert "weld_strip" not in result.assignments.values()
        assert list(result.assignments.values()).count("other") == 1

    def test_a_tree_past_the_node_ceiling_is_refused(self):
        gltf = an_assembly([])
        extra = media.MAX_NODES - len(gltf["nodes"]) + 1
        gltf["nodes"][1]["children"].extend(range(len(gltf["nodes"]), len(gltf["nodes"]) + extra))
        gltf["nodes"].extend({"name": "Geom3D"} for _ in range(extra))
        with pytest.raises(ValidationError) as excinfo:
            media.prepare_model(make_glb(gltf), owner_kind="battery")
        assert message_of(excinfo) == (
            "Забагато вузлів у дереві моделі: 5 001, дозволено 5 000. "
            "Експортуйте лише зібраний пакет"
        )


# «Ж-2c»: the eight names of the owner's refused upload of 28.10.2026 that the
# refusal printed, plus two invented names standing in for its «та ще 2».
OWNER_EXPORT_NAMES: dict[str, str] = {
    "Cell_21700_EVE 50E": "cells",
    "Cell_21700_EVE 50E_1": "cells",
    "Duct tape_2x9": "insulation",
    "OuterShell": "shell",
    "Strip 3P": "weld_strip",
    "Strip 3P_1": "weld_strip",
    "Strip 4P": "weld_strip",
    "Strip 4P_1": "weld_strip",
    "Bracket 7": "other",
    "Spacer M3": "other",
}

OWNER_EXPORT_WARNING = (
    "Модель прийнято; 2 деталей без групи показано в шарі «Інше»: Bracket 7, Spacer M3"
)


def an_owner_export() -> bytes:
    return a_model([a_part(name) for name in OWNER_EXPORT_NAMES])


class TestAnyModelIsAccepted:
    """«Ж-2c»: exact names first, family words second, «Інше» for the rest."""

    def test_the_ten_names_land_where_they_belong(self):
        gltf = read_glb(an_owner_export()).gltf
        result = battery_layers.classify(gltf)
        landed = {
            gltf["nodes"][index + 1]["name"]: code for index, code in result.assignments.items()
        }
        assert landed == OWNER_EXPORT_NAMES
        assert result.by_family == 8

    def test_the_owner_export_is_accepted_with_a_warning(self):
        prepared = media.prepare_model(an_owner_export(), owner_kind="battery")
        assert [layer["code"] for layer in prepared.layers or []] == [
            "cells",
            "weld_strip",
            "insulation",
            "shell",
            "other",
        ]
        other = (prepared.layers or [])[-1]
        assert other == {
            "code": "other",
            "label_uk": "Інше",
            "node_count": 2,
            "unknown_parts": ["Bracket 7", "Spacer M3"],
        }
        assert media.unknown_parts_warning(prepared.layers) == OWNER_EXPORT_WARNING
        assert prepared.report["layers_resolved_by_family"] == 8
        assert prepared.report["layers_other"] == 2

    def test_the_root_extras_carry_the_unknown_parts(self):
        prepared = media.prepare_model(an_owner_export(), owner_kind="battery")
        layers = _stamped_gltf(prepared)["extras"]["layers"]
        assert layers[-1]["unknown_parts"] == ["Bracket 7", "Spacer M3"]
        for node in _stamped_gltf(prepared)["nodes"]:
            if node.get("name") == "Geom3D":
                assert node["extras"]["layer"] in OWNER_EXPORT_NAMES.values()

    def test_a_model_with_every_part_unknown_is_still_accepted(self):
        prepared = media.prepare_model(
            a_model([a_part("Bracket 7"), a_part("Spacer M3"), a_part("Кронштейн 5")]),
            owner_kind="battery",
        )
        assert prepared.layers == [
            {
                "code": "other",
                "label_uk": "Інше",
                "node_count": 3,
                "unknown_parts": ["Bracket 7", "Spacer M3", "Кронштейн 5"],
            }
        ]
        assert media.unknown_parts_warning(prepared.layers) == (
            "Модель прийнято; 3 деталей без групи показано в шарі «Інше»: "
            "Bracket 7, Spacer M3, Кронштейн 5"
        )

    def test_a_long_list_is_cut_the_way_the_old_refusal_was(self):
        names = [f"Bracket {number}" for number in range(10)]
        prepared = media.prepare_model(
            a_model([a_part(name) for name in names]), owner_kind="battery"
        )
        assert media.unknown_parts_warning(prepared.layers) == (
            "Модель прийнято; 10 деталей без групи показано в шарі «Інше»: "
            + ", ".join(names[:8])
            + " та ще 2"
        )

    def test_a_model_with_every_part_known_has_no_warning(self):
        prepared = media.prepare_model(a_pack(), owner_kind="battery")
        assert "other" not in {layer["code"] for layer in prepared.layers or []}
        assert media.unknown_parts_warning(prepared.layers) is None
        assert prepared.report["layers_other"] == 0

    @pytest.mark.parametrize(
        ("name", "code"),
        [
            ("Connector cover", "power"),
            ("Cell insulator", "insulation"),
            ("Kapton ring", "insulation"),
            ("Balancer wire", "balancer"),
            ("BMS 4S", "balancer"),
            ("JST PH 2.0", "balancer"),
            ("XT90-S", "power"),
            ("Anderson SB50", "power"),
            ("Power cable", "power"),
            ("od=2 cm id=1 cm", "power"),
            ("Nickel 0.15", "weld_strip"),
            ("Top Cover", "shell"),
            ("Housing#2", "shell"),
            ("CASE_LEFT", "shell"),
        ],
    )
    def test_the_family_words_and_their_order(self, name, code):
        result = battery_layers.classify(an_assembly([(name, None)]))
        assert result.unresolved == []
        assert sorted(result.assignments.values()) == sorted(["cells", code])

    @pytest.mark.parametrize(
        ("name", "code"),
        [
            # A family word would say «power» — the measured table says balancer.
            ("od=1,7 cm id=0,7 cm", "balancer"),
            ("Connector XT60H-F#1", "power"),
            ("Duct tape_2x6", "insulation"),
            ("Soldering balance", "solder"),
        ],
    )
    def test_the_exact_table_wins_over_the_family(self, name, code):
        result = battery_layers.classify(an_assembly([(name, None)]))
        assert result.by_family == 0
        assert code in result.assignments.values()

    def test_the_seven_layers_keep_their_order_and_two_follow(self):
        assert [layer.code for layer in battery_layers.LAYERS] == [
            "cells",
            "weld_strip",
            "balancer",
            "holder",
            "power",
            "insulation",
            "solder",
            "shell",
            "other",
        ]
        labels = {layer.code: layer.label_uk for layer in battery_layers.LAYERS}
        assert labels["shell"] == "Корпус"
        assert labels["other"] == "Інше"

    def test_a_file_with_no_mesh_is_still_refused(self):
        gltf = {
            "asset": {"version": "2.0"},
            "scenes": [{"nodes": [0]}],
            "nodes": [{"name": "OuterShell"}],
        }
        with pytest.raises(ValidationError) as excinfo:
            media.prepare_model(make_glb(gltf), owner_kind="battery")
        assert message_of(excinfo) == media.NO_MESHES_REFUSAL


class TestTheLayoutRefusal:
    """Refusal 11: the pack was exported with the flat preparation layout beside it."""

    def test_a_layout_beside_the_pack_is_refused(self):
        with pytest.raises(ValidationError) as excinfo:
            media.prepare_model(
                a_model(
                    [a_part(CELL_NAME), a_part(STRIP_NAME), a_part(HOLDER_NAME)],
                    boxes={
                        CELL_NAME: ([0.0, 0.0, 0.0], [0.1, 0.1, 0.1]),
                        STRIP_NAME: ([0.0, 0.0, 0.0], [5.0, 0.1, 0.1]),
                    },
                ),
                owner_kind="battery",
            )
        assert "розкладку" in message_of(excinfo)

    def test_a_pack_with_long_leads_is_accepted(self):
        """About 2x is a real pack; the threshold is 4, and it has to stay above it."""
        prepared = media.prepare_model(
            a_model(
                [a_part(CELL_NAME), a_part(STRIP_NAME), a_part(HOLDER_NAME)],
                boxes={
                    CELL_NAME: ([0.0, 0.0, 0.0], [0.1, 0.1, 0.1]),
                    STRIP_NAME: ([0.0, 0.0, 0.0], [0.2, 0.1, 0.1]),
                },
            ),
            owner_kind="battery",
        )
        assert prepared.frame_box is not None

    def test_the_frame_box_is_the_cells_and_not_the_scene(self):
        """The camera frames the block of cells; leads must not shrink the pack."""
        prepared = media.prepare_model(
            a_model(
                [a_part(CELL_NAME), a_part(STRIP_NAME), a_part(HOLDER_NAME)],
                boxes={
                    CELL_NAME: ([0.0, 0.0, 0.0], [0.1, 0.1, 0.1]),
                    STRIP_NAME: ([0.0, 0.0, 0.0], [0.3, 0.1, 0.1]),
                },
            ),
            owner_kind="battery",
        )
        assert prepared.frame_box == {"min": [0.0, 0.0, 0.0], "max": [0.1, 0.1, 0.1]}


class TestTheStamp:
    """What the browser reads is what the server wrote, and nothing else."""

    def test_every_mesh_node_carries_its_layer(self):
        prepared = media.prepare_model(a_pack(), owner_kind="battery")
        gltf = _stamped_gltf(prepared)
        stamped = [n for n in gltf["nodes"] if "mesh" in n]
        assert all(node.get("extras", {}).get("layer") for node in stamped)

    def test_the_manifest_counts_equal_the_assignments(self):
        prepared = media.prepare_model(
            a_model([a_part(CELL_NAME) for _ in range(5)] + [a_part(HOLDER_NAME)]),
            owner_kind="battery",
        )
        gltf = _stamped_gltf(prepared)
        placed: dict[str, int] = {}
        for node in gltf["nodes"]:
            code = node.get("extras", {}).get("layer")
            if code:
                placed[code] = placed.get(code, 0) + 1
        assert {layer["code"]: layer["node_count"] for layer in prepared.layers or []} == placed

    def test_the_root_carries_the_manifest_and_the_frame_box(self):
        """GLTFLoader copies root extras into userData, so the viewer needs no second request."""
        prepared = media.prepare_model(a_pack(), owner_kind="battery")
        extras = _stamped_gltf(prepared)["extras"]
        assert extras["layers"] == prepared.layers
        assert extras["frame_box"] == prepared.frame_box

    def test_the_labels_are_ukrainian(self):
        prepared = media.prepare_model(a_pack(), owner_kind="battery")
        labels = {layer["code"]: layer["label_uk"] for layer in prepared.layers or []}
        assert labels["cells"] == "Комірки 21700"
        assert labels["holder"] == "Холдер"


class TestTheMaterialLooks:
    """The owner's second report: the nickel strip washes out and hides the weld spots.

    Applied on the server rather than in the browser (his decision of
    05.09.2026), so the stored file is the single truth for the panel viewer,
    the snapshot thumbnail and the instruction pages the next batch adds.
    """

    def test_nickel_is_rewritten(self):
        prepared = media.prepare_model(
            a_model([a_part(CELL_NAME), a_part(HOLDER_NAME)], materials=["Nickel"]),
            owner_kind="battery",
        )
        material = _stamped_gltf(prepared)["materials"][0]
        pbr = material["pbrMetallicRoughness"]
        assert pbr["metallicFactor"] == pytest.approx(0.9)
        assert pbr["roughnessFactor"] == pytest.approx(0.48)
        assert prepared.report["materials_corrected"] == 1

    def test_the_weld_point_becomes_dark(self):
        """The spots are their own 51k-triangle geometry, and they were beige.

        Darkened again on 07.09.2026 from (0.30, 0.25, 0.22): the strip they sit
        on went dark in the same pass, and a weld the colour of the strip is a
        weld nobody can count.
        """
        prepared = media.prepare_model(
            a_model([a_part(CELL_NAME), a_part(HOLDER_NAME)], materials=["Welding point"]),
            owner_kind="battery",
        )
        pbr = _stamped_gltf(prepared)["materials"][0]["pbrMetallicRoughness"]
        assert pbr["baseColorFactor"][:3] == pytest.approx([0.18, 0.14, 0.12])
        assert pbr["metallicFactor"] == pytest.approx(0.30)
        assert pbr["roughnessFactor"] == pytest.approx(0.90)

    def test_the_absurd_ior_is_brought_back_to_glass(self):
        """The exporter writes 1000, which is what makes the sheet mirror-white."""
        gltf = json.loads(_json_of(a_pack()))
        gltf["materials"] = [{"name": "Nickel", "extensions": {"KHR_materials_ior": {"ior": 1000}}}]
        prepared = media.prepare_model(make_glb(gltf), owner_kind="battery")
        material = _stamped_gltf(prepared)["materials"][0]
        assert material["extensions"]["KHR_materials_ior"]["ior"] == pytest.approx(1.5)

    def test_an_unknown_material_is_left_exactly_as_it_was(self):
        gltf = json.loads(_json_of(a_pack()))
        gltf["materials"] = [{"name": "Plastic housing", "pbrMetallicRoughness": {}}]
        prepared = media.prepare_model(make_glb(gltf), owner_kind="battery")
        assert _stamped_gltf(prepared)["materials"][0] == gltf["materials"][0]
        assert prepared.report["materials_corrected"] == 0

    def test_textures_are_not_touched(self):
        """The look is a multiplier over the exported texture, never a replacement."""
        gltf = json.loads(_json_of(a_pack(texture_side=512)))
        gltf["materials"] = [
            {
                "name": "Nickel",
                "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}},
            }
        ]
        gltf["textures"] = [{"source": 0}]
        raw = make_glb(gltf, _png(512))
        prepared = media.prepare_model(raw, owner_kind="battery")
        pbr = _stamped_gltf(prepared)["materials"][0]["pbrMetallicRoughness"]
        assert pbr["baseColorTexture"] == {"index": 0}


class TestTheStripIsNotTheCellCaps:
    """One material, two parts: the layer decides which copy each node wears.

    The owner on 07.09.2026, and he is describing it exactly:
    «лента от верхушки ячеек там одна текстурка, и она сливается некрасиво».
    It IS one texture -- `Nickel` is worn by 62 nodes of his pack, 54 of them
    the plated caps and rims of the cells and 7 the weld strip -- so no single
    set of numbers can make the strip read as a strip without taking the tops
    of the cells with it.
    """

    def _split(self, **kwargs) -> dict:
        """A pack whose cells and strip are both `Nickel`, as his export has it."""
        raw = a_model(
            [
                a_part(CELL_NAME, material=0),
                a_part(STRIP_NAME, material=0),
                a_part(HOLDER_NAME),
            ],
            materials=["Nickel"],
            **kwargs,
        )
        return _stamped_gltf(media.prepare_model(raw, owner_kind="battery"))

    def _material_of(self, gltf: dict, part_name: str) -> dict:
        """The material the part called `part_name` ends up drawing with."""
        node = next(n for n in gltf["nodes"] if n.get("name") == part_name)
        wrapper = gltf["nodes"][node["children"][0]]
        primitive = gltf["meshes"][wrapper["mesh"]]["primitives"][0]
        return gltf["materials"][primitive["material"]]

    def test_the_strip_gets_a_nickel_of_its_own(self):
        gltf = self._split()
        assert self._material_of(gltf, STRIP_NAME)["name"] == "Nickel (weld_strip)"

    def test_the_cells_keep_the_bright_one(self):
        """The point of scoping by layer: the caps must not follow the strip down."""
        gltf = self._split()
        cap = self._material_of(gltf, CELL_NAME)
        assert cap["name"] == "Nickel"
        assert cap["pbrMetallicRoughness"]["baseColorFactor"][:3] == pytest.approx(
            [0.70, 0.71, 0.73]
        )
        assert cap["pbrMetallicRoughness"]["roughnessFactor"] == pytest.approx(0.48)

    def test_the_strip_wears_the_measured_look(self):
        """Measured on his screen at exposure 1.2, not derived: darker and rougher."""
        strip = self._material_of(self._split(), STRIP_NAME)
        pbr = strip["pbrMetallicRoughness"]
        assert pbr["baseColorFactor"][:3] == pytest.approx([0.34, 0.32, 0.29])
        assert pbr["metallicFactor"] == pytest.approx(0.85)
        assert pbr["roughnessFactor"] == pytest.approx(0.65)

    def test_the_two_nickels_share_no_dictionary(self):
        """The copy is deep: the exporter's sheen object is replaced on each separately.

        A shallow copy would put the strip's specular on the cell caps through
        the shared `extensions` dict -- which is the exact fault this function
        exists to undo, arriving by the back door.
        """
        gltf = json.loads(
            _json_of(
                a_model(
                    [
                        a_part(CELL_NAME, material=0),
                        a_part(STRIP_NAME, material=0),
                        a_part(HOLDER_NAME),
                    ],
                    materials=["Nickel"],
                )
            )
        )
        gltf["materials"] = [
            {
                "name": "Nickel",
                "extensions": {
                    "KHR_materials_ior": {"ior": 1000},
                    "KHR_materials_specular": {
                        "specularColorFactor": [0.5, 0.5, 0.5],
                        "specularTexture": {"index": 32},
                    },
                },
            }
        ]
        stored = _stamped_gltf(media.prepare_model(make_glb(gltf), owner_kind="battery"))

        strip = self._material_of(stored, STRIP_NAME)["extensions"]
        cap = self._material_of(stored, CELL_NAME)["extensions"]
        assert strip["KHR_materials_specular"] == {"specularFactor": 0.4}
        assert cap["KHR_materials_specular"] == {"specularFactor": 0.5}
        assert strip["KHR_materials_ior"]["ior"] == pytest.approx(1.5)
        assert cap["KHR_materials_ior"]["ior"] == pytest.approx(1.5)

    def test_the_clone_is_counted_as_a_correction(self):
        """One clone plus the one `Nickel` the plain table rewrote."""
        raw = a_model(
            [a_part(CELL_NAME, material=0), a_part(STRIP_NAME, material=0), a_part(HOLDER_NAME)],
            materials=["Nickel"],
        )
        assert media.prepare_model(raw, owner_kind="battery").report["materials_corrected"] == 2

    def test_a_layer_with_no_entry_of_its_own_is_left_alone(self):
        """The balancer wears `Nickel` too, and it is not the strip."""
        raw = a_model(
            [a_part(CELL_NAME, material=0), a_part("JST XH2.54 7P", material=0)],
            materials=["Nickel"],
        )
        gltf = _stamped_gltf(media.prepare_model(raw, owner_kind="battery"))
        assert [material["name"] for material in gltf["materials"]] == ["Nickel"]

    def test_a_mesh_two_layers_share_is_copied_not_repointed(self):
        """An exporter may instance one mesh under two groups; glTF allows it.

        Nothing in the 6S3P does -- 63 meshes across 245 nodes, each inside one
        layer -- but repainting in place would repaint the cell cap that shares
        it. The copy is a new primitive list over the SAME accessors, so no
        vertex is duplicated.
        """
        gltf = json.loads(
            _json_of(
                a_model(
                    [
                        a_part(CELL_NAME, material=0),
                        a_part(STRIP_NAME, material=0),
                        a_part(HOLDER_NAME),
                    ],
                    materials=["Nickel"],
                )
            )
        )
        strip_wrapper = gltf["nodes"][3]["children"][0]
        cell_wrapper = gltf["nodes"][1]["children"][0]
        gltf["nodes"][strip_wrapper]["mesh"] = gltf["nodes"][cell_wrapper]["mesh"]

        stored = _stamped_gltf(media.prepare_model(make_glb(gltf), owner_kind="battery"))
        strip_mesh = stored["meshes"][stored["nodes"][strip_wrapper]["mesh"]]
        cell_mesh = stored["meshes"][stored["nodes"][cell_wrapper]["mesh"]]

        assert stored["nodes"][strip_wrapper]["mesh"] != stored["nodes"][cell_wrapper]["mesh"]
        assert stored["materials"][strip_mesh["primitives"][0]["material"]]["name"] == (
            "Nickel (weld_strip)"
        )
        assert stored["materials"][cell_mesh["primitives"][0]["material"]]["name"] == "Nickel"
        assert strip_mesh["primitives"][0]["attributes"] == cell_mesh["primitives"][0]["attributes"]


class TestWhatIsStored:
    """The row is gzip, a length and a hash -- and each means one specific thing."""

    def test_the_content_is_gzip_of_the_stamped_file(self):
        prepared = media.prepare_model(a_pack(), owner_kind="battery")
        assert gzip.decompress(prepared.content)[:4] == b"glTF"

    def test_the_byte_size_is_the_decompressed_length(self):
        prepared = media.prepare_model(a_pack(), owner_kind="battery")
        assert prepared.byte_size == len(gzip.decompress(prepared.content))
        assert prepared.byte_size != len(prepared.content)

    def test_the_hash_is_of_the_decompressed_bytes(self):
        import hashlib

        prepared = media.prepare_model(a_pack(), owner_kind="battery")
        assert prepared.sha256 == hashlib.sha256(gzip.decompress(prepared.content)).hexdigest()

    def test_the_same_file_twice_gives_the_same_hash(self):
        """`?v=` is the first sixteen characters: a re-upload of one file must not bust caches."""
        first = media.prepare_model(a_pack(), owner_kind="battery")
        second = media.prepare_model(a_pack(), owner_kind="battery")
        assert first.sha256 == second.sha256


class TestPhotos:
    """A photograph is re-encoded, never stored as it arrived."""

    def test_a_jpeg_becomes_webp_with_a_thumb(self):
        import io

        from PIL import Image

        buffer = io.BytesIO()
        Image.new("RGB", (2400, 1200), (10, 120, 200)).save(buffer, format="JPEG")
        prepared = media.prepare_photo(buffer.getvalue())

        assert prepared.content[:4] == b"RIFF"
        assert prepared.thumb[:4] == b"RIFF"
        assert max(Image.open(io.BytesIO(prepared.content)).size) == media.PHOTO_LONG_SIDE
        assert max(Image.open(io.BytesIO(prepared.thumb)).size) == media.THUMB_SIDE

    def test_a_file_that_is_not_an_image_is_refused(self):
        with pytest.raises(ValidationError):
            media.prepare_photo(b"this is not a picture")

    def test_a_snapshot_is_normalised_to_webp_512(self):
        import io

        from PIL import Image

        buffer = io.BytesIO()
        Image.new("RGB", (900, 900), (30, 30, 30)).save(buffer, format="PNG")
        thumb, _hash = media.prepare_snapshot(buffer.getvalue())
        assert max(Image.open(io.BytesIO(thumb)).size) == media.THUMB_SIDE


# --------------------------------------------------------------------------
# The database and the routes
# --------------------------------------------------------------------------


async def _a_battery(db) -> BatteryConfig:
    row = BatteryConfig(name="PRO-6S3P-21700-50S-01")
    db.add(row)
    await db.flush()
    return row


async def _a_cell(db) -> BatteryCell:
    row = BatteryCell(code="TEST50S", form_factor="21700")
    db.add(row)
    await db.flush()
    return row


async def _a_material(db) -> Material:
    row = Material(name="Нікелева стрічка 0,15", unit="м")
    db.add(row)
    await db.flush()
    return row


class TestStoring:
    """One photo and one model per owner; replacing overwrites and keeps no history."""

    @pytest.mark.asyncio
    async def test_a_model_is_stored_against_its_battery(self, db):
        battery = await _a_battery(db)
        prepared = media.prepare_model(a_pack(), owner_kind="battery")
        await media.store(
            db,
            owner_kind="battery",
            owner_id=battery.id,
            kind="model3d",
            prepared=prepared,
            actor_name="Тест",
        )
        row = (
            await db.execute(select(CatalogMedia).where(CatalogMedia.battery_id == battery.id))
        ).scalar_one()
        assert row.kind == "model3d"
        assert row.content_encoding == "gzip"
        assert row.cell_id is None and row.material_id is None

    @pytest.mark.asyncio
    async def test_a_second_model_replaces_the_first(self, db):
        battery = await _a_battery(db)
        for triangles in (4, 8):
            prepared = media.prepare_model(
                a_model(
                    [
                        a_part(CELL_NAME, triangles=triangles),
                        a_part(STRIP_NAME),
                        a_part(HOLDER_NAME),
                    ]
                ),
                owner_kind="battery",
            )
            await media.store(
                db,
                owner_kind="battery",
                owner_id=battery.id,
                kind="model3d",
                prepared=prepared,
                actor_name="Тест",
            )
        rows = (
            (await db.execute(select(CatalogMedia).where(CatalogMedia.battery_id == battery.id)))
            .scalars()
            .all()
        )
        assert len(rows) == 1

    @pytest.mark.asyncio
    async def test_a_photo_and_a_model_live_side_by_side(self, db):
        import io

        from PIL import Image

        battery = await _a_battery(db)
        await media.store(
            db,
            owner_kind="battery",
            owner_id=battery.id,
            kind="model3d",
            prepared=media.prepare_model(a_pack(), owner_kind="battery"),
            actor_name="Тест",
        )
        buffer = io.BytesIO()
        Image.new("RGB", (400, 400), (200, 10, 10)).save(buffer, format="PNG")
        await media.store(
            db,
            owner_kind="battery",
            owner_id=battery.id,
            kind="photo",
            prepared=media.prepare_photo(buffer.getvalue()),
            actor_name="Тест",
        )
        rows = (
            (await db.execute(select(CatalogMedia).where(CatalogMedia.battery_id == battery.id)))
            .scalars()
            .all()
        )
        assert {row.kind for row in rows} == {"photo", "model3d"}

    @pytest.mark.asyncio
    async def test_deleting_the_card_takes_the_media_with_it(self, db):
        """ON DELETE CASCADE, so a deleted article cannot leave a 4 MB orphan."""
        battery = await _a_battery(db)
        await media.store(
            db,
            owner_kind="battery",
            owner_id=battery.id,
            kind="model3d",
            prepared=media.prepare_model(a_pack(), owner_kind="battery"),
            actor_name="Тест",
        )
        await db.delete(battery)
        await db.flush()
        rows = (await db.execute(select(CatalogMedia))).scalars().all()
        assert rows == []

    @pytest.mark.asyncio
    async def test_the_journal_line_is_written(self, db):
        from database.models import AdminActionLog

        battery = await _a_battery(db)
        await media.store(
            db,
            owner_kind="battery",
            owner_id=battery.id,
            kind="model3d",
            prepared=media.prepare_model(a_pack(), owner_kind="battery"),
            actor_name="Іваненко І.",
        )
        # Scoped to this actor, not counted across the whole table: the journal
        # is never emptied, so a database that has had a catalogue card touched
        # by anything else — a manual check against the running stack — would
        # fail a global count while the code under test was correct.
        entries = (
            (
                await db.execute(
                    select(AdminActionLog).where(
                        AdminActionLog.action_type == "Каталог",
                        AdminActionLog.admin_name == "Іваненко І.",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(entries) == 1
        assert "PRO-6S3P-21700-50S-01" in entries[0].description

    @pytest.mark.asyncio
    async def test_an_owner_that_does_not_exist_is_refused(self, db):
        from core.errors import NotFoundError

        with pytest.raises(NotFoundError):
            await media.store(
                db,
                owner_kind="battery",
                owner_id=987654,
                kind="model3d",
                prepared=media.prepare_model(a_pack(), owner_kind="battery"),
                actor_name="Тест",
            )


class TestVersionsForLists:
    """A list row carries versions, never bytes: one query, no 4 MB per card."""

    @pytest.mark.asyncio
    async def test_a_card_with_no_media_is_absent_from_the_query(self, db):
        """Absent, not three nulls: the caller handles a missing key anyway."""
        battery = await _a_battery(db)
        assert await media.versions_for(db, "battery", [battery.id]) == {}

    @pytest.mark.asyncio
    async def test_the_row_helper_still_produces_all_three_keys(self, db):
        """A row that lacked `model3d_thumb` would be a thumbnail that never
        appears on one screen out of three, with nothing saying why."""
        battery = await _a_battery(db)
        versions = await media.versions_for(db, "battery", [battery.id])
        block = media.media_block(versions, battery.id)
        assert set(block) == {"photo", "model3d", "model3d_thumb"}
        assert all(value is None for value in block.values())

    @pytest.mark.asyncio
    async def test_a_stored_model_shows_a_version(self, db):
        battery = await _a_battery(db)
        prepared = media.prepare_model(a_pack(), owner_kind="battery")
        await media.store(
            db,
            owner_kind="battery",
            owner_id=battery.id,
            kind="model3d",
            prepared=prepared,
            actor_name="Тест",
        )
        versions = await media.versions_for(db, "battery", [battery.id])
        assert versions[battery.id]["model3d"] == prepared.sha256[:16]
        assert versions[battery.id]["model3d_thumb"] is None

    @pytest.mark.asyncio
    async def test_cells_and_materials_answer_the_same_shape(self, db):
        cell = await _a_cell(db)
        material = await _a_material(db)
        for kind, row in (("cell", cell), ("material", material)):
            versions = await media.versions_for(db, kind, [row.id])
            assert set(media.media_block(versions, row.id)) == {
                "photo",
                "model3d",
                "model3d_thumb",
            }


class TestTheRoutes:
    """Who may read, who may write, and what comes back over the wire."""

    @pytest.mark.asyncio
    async def test_a_stranger_may_not_read(self, client, db, monkeypatch):
        # A plant with a kiosk password set: without one, the station rule
        # lets any LAN device through, as the instructions' reader does («У-4»).
        monkeypatch.setenv("TABLET_KIOSK_PASSWORD", "correct-horse-battery")
        battery = await _a_battery(db)
        response = await client.get(f"/api/v1/catalog/battery/{battery.id}/model3d")
        assert response.status_code == 401

    @pytest.mark.asyncio
    async def test_any_signed_in_worker_may_read(self, client, db, make_worker, auth_cookie):
        """The worker-photo rule of 25.08.2026: a model is not a secret."""
        battery = await _a_battery(db)
        prepared = media.prepare_model(a_pack(), owner_kind="battery")
        await media.store(
            db,
            owner_kind="battery",
            owner_id=battery.id,
            kind="model3d",
            prepared=prepared,
            actor_name="Тест",
        )
        worker = await make_worker("worker")
        response = await client.get(
            f"/api/v1/catalog/battery/{battery.id}/model3d",
            headers={**auth_cookie(worker), "Accept-Encoding": "gzip"},
        )
        assert response.status_code == 200
        assert response.headers["content-type"] == media.MODEL_CONTENT_TYPE
        assert "immutable" in response.headers["cache-control"]
        assert response.headers["vary"] == "Accept-Encoding"

    @pytest.mark.asyncio
    async def test_a_station_on_the_lan_reads_the_model_and_its_thumbnail(
        self, client, db, monkeypatch
    ):
        """«У-4»: the assembly card and the card after a scan draw the model."""
        monkeypatch.setenv("TABLET_KIOSK_PASSWORD", "correct-horse-battery")
        battery = await _a_battery(db)
        prepared = media.prepare_model(a_pack(), owner_kind="battery")
        await media.store(
            db,
            owner_kind="battery",
            owner_id=battery.id,
            kind="model3d",
            prepared=prepared,
            actor_name="Тест",
        )
        kiosk = {"Cookie": f"kiosk_token={create_kiosk_token()}"}
        url = f"/api/v1/catalog/battery/{battery.id}/model3d"

        assert (await client.get(url, headers=kiosk)).status_code == 200
        thumb = await client.get(f"{url}/thumb", headers=kiosk)
        assert thumb.status_code in (200, 404), thumb.text

        off_lan = await client.get(url, headers={**kiosk, "X-Forwarded-For": "203.0.113.7"})
        assert off_lan.status_code == 403

    @pytest.mark.asyncio
    async def test_a_station_cannot_write(self, client, db, monkeypatch):
        monkeypatch.setenv("TABLET_KIOSK_PASSWORD", "correct-horse-battery")
        battery = await _a_battery(db)
        kiosk = {"Cookie": f"kiosk_token={create_kiosk_token()}"}
        response = await client.post(
            f"/api/v1/catalog/battery/{battery.id}/model3d",
            files={"file": ("pack.glb", a_pack(), "model/gltf-binary")},
            headers=kiosk,
        )
        assert response.status_code == 401

    @pytest.mark.asyncio
    async def test_a_client_that_cannot_take_gzip_gets_it_decompressed(
        self, client, db, make_worker, auth_cookie
    ):
        battery = await _a_battery(db)
        prepared = media.prepare_model(a_pack(), owner_kind="battery")
        await media.store(
            db,
            owner_kind="battery",
            owner_id=battery.id,
            kind="model3d",
            prepared=prepared,
            actor_name="Тест",
        )
        worker = await make_worker("worker")
        response = await client.get(
            f"/api/v1/catalog/battery/{battery.id}/model3d",
            headers={**auth_cookie(worker), "Accept-Encoding": "identity"},
        )
        assert response.status_code == 200
        assert response.content[:4] == b"glTF"

    @pytest.mark.asyncio
    async def test_a_missing_model_is_a_404(self, client, db, make_worker, auth_cookie):
        battery = await _a_battery(db)
        worker = await make_worker("worker")
        response = await client.get(
            f"/api/v1/catalog/battery/{battery.id}/model3d",
            headers=auth_cookie(worker),
        )
        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_an_unknown_owner_kind_is_a_422(self, client, db, make_worker, auth_cookie):
        """`Literal` in the signature, so FastAPI answers before the service runs."""
        worker = await make_worker("worker")
        response = await client.get(
            "/api/v1/catalog/printer/1/model3d", headers=auth_cookie(worker)
        )
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_an_ordinary_worker_may_not_upload(self, client, db, make_worker, auth_cookie):
        battery = await _a_battery(db)
        worker = await make_worker("worker")
        response = await client.post(
            f"/api/v1/catalog/battery/{battery.id}/model3d",
            headers=auth_cookie(worker),
            files={"file": ("pack.glb", a_pack(), media.MODEL_CONTENT_TYPE)},
        )
        assert response.status_code == 403

    @pytest.mark.asyncio
    async def test_a_super_admin_may_upload(self, client, db, make_worker, auth_cookie):
        battery = await _a_battery(db)
        boss = await make_worker("super_admin")
        response = await client.post(
            f"/api/v1/catalog/battery/{battery.id}/model3d",
            headers=auth_cookie(boss),
            files={"file": ("pack.glb", a_pack(), media.MODEL_CONTENT_TYPE)},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["data"]["kind"] == "model3d"
        assert body["data"]["report"]["mesh_nodes"] == 3

    @pytest.mark.asyncio
    async def test_the_answer_carries_the_manifest(self, client, db, make_worker, auth_cookie):
        # The panel lists «Комірки 21700 — 162» from this, and it has nowhere
        # else to read it: the copy of the manifest inside the stored file is
        # for the viewer, which does not exist yet.
        battery = await _a_battery(db)
        boss = await make_worker("super_admin")
        response = await client.post(
            f"/api/v1/catalog/battery/{battery.id}/model3d",
            headers=auth_cookie(boss),
            files={"file": ("pack.glb", a_pack(), media.MODEL_CONTENT_TYPE)},
        )
        layers = response.json()["data"]["layers"]
        assert [layer["code"] for layer in layers] == ["cells", "weld_strip", "holder"]
        assert layers[0]["label_uk"] == "Комірки 21700"
        assert [layer["node_count"] for layer in layers] == [1, 1, 1]
        assert response.json()["data"]["warning"] is None

    @pytest.mark.asyncio
    async def test_a_model_with_unknown_parts_is_stored_with_a_warning(
        self, client, db, make_worker, auth_cookie
    ):
        """«Ж-2c»: 200 and a warning, where a 422 used to be."""
        battery = await _a_battery(db)
        boss = await make_worker("super_admin")
        response = await client.post(
            f"/api/v1/catalog/battery/{battery.id}/model3d",
            headers=auth_cookie(boss),
            files={"file": ("pack.glb", an_owner_export(), media.MODEL_CONTENT_TYPE)},
        )
        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data["warning"] == OWNER_EXPORT_WARNING
        assert data["layers"][-1]["unknown_parts"] == ["Bracket 7", "Spacer M3"]

    @pytest.mark.asyncio
    async def test_a_photograph_answers_no_manifest_rather_than_an_empty_one(
        self, client, db, make_worker, auth_cookie
    ):
        # An empty list would draw an empty «Шари» heading under every photo.
        battery = await _a_battery(db)
        boss = await make_worker("super_admin")
        response = await client.post(
            f"/api/v1/catalog/battery/{battery.id}/photo",
            headers=auth_cookie(boss),
            files={"file": ("bench.png", _png(64), "image/png")},
        )
        assert response.status_code == 200
        assert response.json()["data"]["layers"] is None

    @pytest.mark.asyncio
    async def test_a_refused_model_answers_the_ukrainian_sentence(
        self, client, db, make_worker, auth_cookie
    ):
        battery = await _a_battery(db)
        boss = await make_worker("super_admin")
        response = await client.post(
            f"/api/v1/catalog/battery/{battery.id}/model3d",
            headers=auth_cookie(boss),
            files={
                "file": (
                    "pack.glb",
                    a_pack(extensions_required=["KHR_draco_mesh_compression"]),
                    media.MODEL_CONTENT_TYPE,
                )
            },
        )
        assert response.status_code == 422
        assert "Draco" in response.json()["detail"]

    @pytest.mark.asyncio
    async def test_a_heavy_model_answers_the_code_the_panel_reroutes_on(
        self, client, db, make_worker, auth_cookie
    ):
        """«Р-25d»: small on disk, heavy in triangles — the panel re-sends it to the queue."""
        battery = await _a_battery(db)
        boss = await make_worker("super_admin")
        heavy = a_model(
            [a_part(CELL_NAME, triangles=851_183), a_part(STRIP_NAME), a_part(HOLDER_NAME)]
        )
        response = await client.post(
            f"/api/v1/catalog/battery/{battery.id}/model3d",
            headers=auth_cookie(boss),
            files={"file": ("pack.glb", heavy, media.MODEL_CONTENT_TYPE)},
        )
        assert response.status_code == 422
        assert response.json()["code"] == media.HEAVY_MODEL_CODE

    @pytest.mark.asyncio
    async def test_a_file_over_six_megabytes_is_refused_before_it_is_read(
        self, client, db, make_worker, auth_cookie
    ):
        battery = await _a_battery(db)
        boss = await make_worker("super_admin")
        response = await client.post(
            f"/api/v1/catalog/battery/{battery.id}/model3d",
            headers=auth_cookie(boss),
            files={
                "file": (
                    "pack.glb",
                    b"\x00" * (media.MAX_MODEL_BYTES + 1024),
                    media.MODEL_CONTENT_TYPE,
                )
            },
        )
        assert response.status_code == 413
        assert "6 МБ" in response.json()["detail"]

    @pytest.mark.asyncio
    async def test_deleting_needs_the_write_right(self, client, db, make_worker, auth_cookie):
        battery = await _a_battery(db)
        await media.store(
            db,
            owner_kind="battery",
            owner_id=battery.id,
            kind="model3d",
            prepared=media.prepare_model(a_pack(), owner_kind="battery"),
            actor_name="Тест",
        )
        worker = await make_worker("worker")
        refused = await client.delete(
            f"/api/v1/catalog/battery/{battery.id}/model3d", headers=auth_cookie(worker)
        )
        assert refused.status_code == 403

        boss = await make_worker("super_admin")
        accepted = await client.delete(
            f"/api/v1/catalog/battery/{battery.id}/model3d", headers=auth_cookie(boss)
        )
        assert accepted.status_code == 200
        assert (await db.execute(select(CatalogMedia))).scalars().all() == []


# --------------------------------------------------------------------------
# Helpers that read what the service produced
# --------------------------------------------------------------------------


def _json_of(raw: bytes) -> bytes:
    """The JSON chunk of a container, so a test can edit it and rebuild."""
    length = struct.unpack_from("<I", raw, 12)[0]
    return raw[20 : 20 + length]


def _stamped_gltf(prepared: media.PreparedModel) -> dict:
    """The JSON of what was actually stored, decompressed."""
    return json.loads(_json_of(gzip.decompress(prepared.content)).decode("utf-8"))
