"""Which of the seven battery layers each mesh of an uploaded model belongs to.

The viewer's checkboxes — «сховати силовий провід» and its six neighbours —
cannot be built in the browser. `GLTFLoader` sanitises every node name it
loads: the connector the CAD calls `JST XH2.54 7P` arrives as
`JST_XH254_7P`, and `Difference` may arrive suffixed. A viewer that matched on
those names would not throw; it would tick a checkbox and hide nothing, which
is the worst failure this feature has, because the director sees the control
and believes the model. So the layer is decided here, once, at upload, and
written into glTF `extras`, where three.js hands it back verbatim as
`object.userData`.

The classifier itself is one walk, and it is the whole of the measurement of
05.09.2026 on the owner's export `6S3P_50S_STR.glb`. Every mesh in that file
sits under a leaf node the CAD exporter names `Geom3D` or `Geom3D_`; the part
name lives one or more levels above it. Walking up from each mesh to the first
ancestor whose name is not `Geom3D*` resolved 286 of 286 mesh nodes on the
source and all 245 on the optimised pack. Nothing else was needed — no
heuristics, no geometry inspection, no CAD rename.

What must never be done instead: grouping by material. The material named
`Nickel` spans eleven distinct parts, and the holder is painted with a material
called `Connector cover1`, so a material grouping produces checkboxes that hide
half of something else. `MATERIAL_LAYERS` below is a last resort on two
specific material names that places exactly one node of the reference model —
it is not a strategy, and it must not grow into one.

An unplaced node is never guessed at. `classify` reports it in `unresolved`
and the upload service refuses the file, naming the part: a missing checkbox
is a gap the director can see, a checkbox that does nothing is a lie.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from core.glb import mesh_node_indices, parent_map


@dataclass(frozen=True)
class Layer:
    """One checkbox: `code` goes into glTF extras, `label_uk` onto the screen."""

    code: str
    label_uk: str


# Display order, top to bottom in the viewer's panel: the cells first because
# they are what the battery is, then outwards through what is attached to them,
# with the two layers a person hides in order to look inside (the wire and the
# solder points) last. Node counts measured on the reference pack are in the
# comments — they are what the test asserts, not something the code reads.
LAYERS: tuple[Layer, ...] = (
    Layer("cells", "Комірки 21700"),  # 162 nodes
    Layer("weld_strip", "Нікелева стрічка"),  # 14
    Layer("balancer", "Балансир"),  # 24
    Layer("holder", "Холдер"),  # 6
    Layer("power", "Силовий провід"),  # 14
    Layer("insulation", "Ізоляційні кільця"),  # 18
    Layer("solder", "Точки пайки"),  # 7
)

# A node name the exporter duplicated carries a `_2`, `_17` tail; the part is
# the same part. Only a trailing underscore-plus-digits is dropped, never a
# trailing number on its own — `Insulating ring 21700` and `Aluminum1` are the
# names of parts, and `cell_21700 _sams_50s` would lose its meaning at the
# first underscore if this were greedier.
_TRAILING_COPY_INDEX = re.compile(r"_\d+$")

# The exporter's own wrapper. Compared case-folded because it is the one name
# in the tree written by the exporter rather than by a person, and a version
# bump that changes its capitalisation must not silently turn every mesh into
# an unplaced node.
_EXPORTER_LEAF_PREFIX = "geom3d"


def normalise(name: str) -> str:
    """Reduce a CAD node or material name to the form the tables are keyed by.

    Whitespace at the ends and letter case are both accidents of how the part
    was typed in the CAD tree; the copy index is an accident of how many of the
    part there are. Internal spaces are kept — `od=1,7 cm id=0,7 cm` and
    `jst xh2.54 7p` are names with spaces in them, not names with padding.
    """
    return _TRAILING_COPY_INDEX.sub("", name.strip()).strip().lower()


# The exact ancestor names of the owner's export, normalised, and the layer
# each one is. Read as a description of one CAD tree, because that is what it
# is: `Difference` is a boolean-operation artefact name that the owner
# confirmed is the two slotted plates, «Холдер»; `od=1,7 cm id=0,7 cm` is the
# thin harness (seven colours into a JST XH2.54 7P connector) and
# `od=4,6 cm id=2,4 cm` the thick cable (black and red silicone only), which is
# why two names that differ by three millimetres of bore land on different
# layers.
PART_LAYERS: Mapping[str, str] = {
    "cell_21700 _sams_50s": "cells",
    "od=1,7 cm id=0,7 cm": "balancer",
    "jst xh2.54 7p": "balancer",
    "difference": "holder",
    "connector xt60h-f#1": "power",
    "od=4,6 cm id=2,4 cm": "power",
    "xt60h-f": "power",
    "insulating ring 21700": "insulation",
    "soldering": "solder",
    "soldering balance": "solder",
}

# The nickel strips are the one family the CAD numbers rather than names —
# `Kvadrat_` and whatever the draughtsman appended — so a prefix identifies
# them where an exact name cannot. Tested against the case-folded name with the
# copy index still on it, not against `normalise`'s output: for a strip named
# plainly `Kvadrat_1` the copy index IS the whole tail, and stripping it first
# would leave `kvadrat`, fail this prefix, and refuse an upload over a part the
# rule was written to accept. Every name `normalise` would have matched matches
# here too — the strip only ever removes a suffix — so this is the same rule,
# widened at the end that bites.
WELD_STRIP_PREFIX = "kvadrat_"

# The last resort, and only for these two names. It exists because one node of
# the reference pack hangs directly under an ancestor that carries no part name
# at all; its material says what it is. Adding a third entry here means the
# name rules have been allowed to rot — fix the name rule instead.
MATERIAL_LAYERS: Mapping[str, str] = {
    "solder": "solder",
    "nickel": "weld_strip",
}


@dataclass(frozen=True)
class Classification:
    """The whole of what the upload service needs to store and to decide.

    `assignments` is written into each mesh node's `extras`, `manifest` is
    stored as `catalog_media.layers` and becomes the checkbox list, and
    `unresolved` is what the refusal names when it is not empty. `by_material`
    is the count the material fallback placed: it is one on the reference pack,
    and a jump in it is the signal that a new export has lost its part names —
    worth logging even on a model that classifies completely.
    """

    assignments: dict[int, str]
    manifest: list[dict[str, Any]]
    unresolved: list[str]
    by_material: int


def _ancestor_name(
    index: int, nodes: list[dict[str, Any]], parents: Mapping[int, int]
) -> str | None:
    """Name of the nearest node at or above `index` that names a real part.

    The walk starts at the mesh node itself rather than at its parent: on the
    owner's export the mesh node is always the `Geom3D` leaf and the first step
    is upward, but an export that attaches a mesh straight to the named group
    is a shape the CAD is free to produce, and it would be perverse to skip
    over the only name in the chain.

    Unnamed nodes are stepped over rather than accepted — an anonymous wrapper
    is not the group the checkbox is about.

    The `seen` set is not defensive tidiness. This runs on a file a director
    uploaded, and a `children` array that points back upward would otherwise
    spin a worker forever on a request that never returns.
    """
    current: int | None = index
    seen: set[int] = set()
    while current is not None and 0 <= current < len(nodes) and current not in seen:
        seen.add(current)
        raw = nodes[current].get("name")
        if isinstance(raw, str):
            stripped = raw.strip()
            if stripped and not stripped.lower().startswith(_EXPORTER_LEAF_PREFIX):
                return stripped
        current = parents.get(current)
    return None


def _material_layer(index: int, gltf: Mapping[str, Any]) -> str | None:
    """The fallback: what the node's own material says it is made of.

    Only consulted after the name rules have failed, and only two material
    names answer at all. The first primitive whose material is in
    `MATERIAL_LAYERS` decides — a mesh split across primitives is split by
    material, and mixing solder with nickel inside one node does not happen in
    this tree.
    """
    nodes = gltf.get("nodes") or []
    if not 0 <= index < len(nodes):
        return None
    mesh_index = nodes[index].get("mesh")
    meshes = gltf.get("meshes") or []
    if not isinstance(mesh_index, int) or not 0 <= mesh_index < len(meshes):
        return None
    materials = gltf.get("materials") or []
    for primitive in meshes[mesh_index].get("primitives") or []:
        material_index = primitive.get("material")
        if not isinstance(material_index, int) or not 0 <= material_index < len(materials):
            continue
        name = materials[material_index].get("name")
        if not isinstance(name, str):
            continue
        layer = MATERIAL_LAYERS.get(normalise(name))
        if layer is not None:
            return layer
    return None


def classify(gltf: dict[str, Any]) -> Classification:
    """Place every mesh node of a parsed glTF into one of `LAYERS`.

    Pure over the JSON chunk: no I/O, no mutation of `gltf`, and no dependency
    on the binary buffer, so the upload validator can run it before it has
    decided to keep the file at all.
    """
    nodes: list[dict[str, Any]] = gltf.get("nodes") or []
    parents = parent_map(gltf)

    assignments: dict[int, str] = {}
    unresolved: list[str] = []
    by_material = 0

    for index in mesh_node_indices(gltf):
        ancestor = _ancestor_name(index, nodes, parents)

        layer: str | None = None
        if ancestor is not None:
            layer = PART_LAYERS.get(normalise(ancestor))
            if layer is None and ancestor.strip().lower().startswith(WELD_STRIP_PREFIX):
                layer = "weld_strip"

        if layer is None:
            layer = _material_layer(index, gltf)
            if layer is not None:
                by_material += 1

        if layer is None:
            # What the refusal will print. The ancestor name is what the
            # director sees in the CAD tree, so it is preferred over the
            # `Geom3D` leaf; the index is the last resort for a node that
            # carries no name anywhere in its chain.
            raw_name = nodes[index].get("name") if 0 <= index < len(nodes) else None
            if ancestor is not None:
                unresolved.append(ancestor)
            elif isinstance(raw_name, str) and raw_name.strip():
                unresolved.append(raw_name.strip())
            else:
                unresolved.append(f"node {index}")
            continue

        assignments[index] = layer

    counts: dict[str, int] = {}
    for code in assignments.values():
        counts[code] = counts.get(code, 0) + 1

    # LAYERS order, not counting order: this list is the checkbox column, and a
    # panel whose controls reshuffle between two models is a panel nobody
    # trusts. A layer no part of this model has is dropped rather than shown
    # disabled — a battery without a balancer is a real product, not a fault.
    manifest: list[dict[str, Any]] = [
        {"code": layer.code, "label_uk": layer.label_uk, "node_count": counts[layer.code]}
        for layer in LAYERS
        if counts.get(layer.code)
    ]

    return Classification(
        assignments=assignments,
        manifest=manifest,
        unresolved=sorted(set(unresolved)),
        by_material=by_material,
    )
