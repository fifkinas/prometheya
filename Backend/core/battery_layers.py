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

The second export («Р-25e», `3S4P_EVE50PL.glb`, 24.10.2026) taught two more
facts. The same kinds of part carry other names in another CAD tree, so
`PART_LAYERS` describes two trees now; and the CAD's root assembly
(`Assembly-160`, `Assembly-424`) is the name of the FILE, not of a part, so
the walk never stops on it — bodies that hang straight under it have no part
name at all.

What must never be done instead: grouping by material. The material named
`Nickel` spans eleven distinct parts, and the holder is painted with a material
called `Connector cover1`, so a material grouping produces checkboxes that hide
half of something else. The line is drawn by whether a body HAS a part name:

- a body with a part name above it is placed by that name only — a name
  missing from the table goes to the family words and then to «Інше», never
  rescued by its material, because the name is the evidence and the material
  is a guess;
- a body with no part name anywhere above it may be placed by its material,
  and only by a material name that names a material (`Nickel`, `Welding
  point`, `Reinforced tape`) — `MATERIAL_LAYERS` below.

A CAD appearance is never evidence. `[Color I05]`, `*2` — anything in square
brackets or starting with `*` — is a swatch the exporter assigned, not what the
body is made of, and it is never added to `MATERIAL_LAYERS`.

«Ж-2c» (owner, 28.10.2026: any model must be accepted and its parts sorted
sensibly) turned the refusal into a layer. A named part is placed in
three steps, and the first that answers wins:

1. the exact table, `PART_LAYERS` (and the `Kvadrat_` strip prefix) — the
   names measured on the owner's exports, never overruled;
2. the family words, `FAMILY_RULES` — `Cell`, `Strip`, `tape`, `Shell`, … in
   the name, case-folded, after `normalise`; ordered, because `Connector
   cover` is a connector before it is a cover;
3. «Інше» (`OTHER`) — everything still unknown, visible and switchable like
   any layer, its names recorded in the manifest as `unknown_parts`.

A nameless body goes by its material as before, and to «Інше» when the
material says nothing. The model is never refused for a name, and a named
body is never guessed into a real layer by its material. A checkbox that does
nothing is still the lie this module exists to prevent — «Інше» hides exactly
the parts it lists.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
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
    # «Ж-2c»: added at the end so the seven above keep their order. The case
    # is a family the two reference exports never had; the owner's third
    # export (28.10.2026) has `OuterShell`.
    Layer("shell", "Корпус"),
    # Whatever no table and no family word places. Last, because it is the
    # remainder, not a part of the battery anyone looks for.
    Layer("other", "Інше"),
)

# The remainder layer's code — the viewer paints it muted, and its manifest
# entry carries the names (`unknown_parts`) that landed in it.
OTHER = "other"

# A node name the exporter duplicated carries a `_2`, `_17` tail; the part is
# the same part. The CAD's own instance mark `#1` is the same accident written
# by the CAD rather than by the exporter, and the two stack in either order
# (`insulating ring 21700#1_1`), so every trailing run of them is dropped.
# Only an underscore- or hash-plus-digits is dropped, never a trailing number
# on its own — `Insulating ring 21700` and `Aluminum1` are the names of parts,
# and `cell_21700 _sams_50s` would lose its meaning at the first underscore if
# this were greedier.
#
# A loop from the right, not a regular expression: `(?:_\d+|#\d+)+$` is
# re-tried from every position of the name, which is quadratic on a name like
# `_1_1_1…x` — and a node name is whatever the uploaded file says it is.
_COPY_MARKS = "_#"

# The longest name the tables are consulted for. The longest key is 21
# characters; a name past 256 is not a part a person typed, it is never looked
# up, and the warning prints it cut to this length.
MAX_NAME_CHARS = 256

# The exporter's own wrapper. Compared case-folded because it is the one name
# in the tree written by the exporter rather than by a person, and a version
# bump that changes its capitalisation must not silently turn every mesh into
# an unplaced node.
_EXPORTER_LEAF_PREFIX = "geom3d"


def normalise(name: str) -> str:
    """Reduce a CAD node or material name to the form the tables are keyed by.

    Whitespace at the ends and letter case are both accidents of how the part
    was typed in the CAD tree; the copy index (`_N`) and the instance mark
    (`#N`) are accidents of how many of the part there are. Internal spaces
    are kept — `od=1,7 cm id=0,7 cm` and `jst xh2.54 7p` are names with spaces
    in them, not names with padding.

    Linear in the length of the name: each step of the loop removes one
    `_digits` or `#digits` group from the right and never looks at a character
    twice.
    """
    text = name.strip()
    end = len(text)
    while True:
        start = end
        while start > 0 and text[start - 1].isdecimal():
            start -= 1
        if start == end or start == 0 or text[start - 1] not in _COPY_MARKS:
            break
        end = start - 1
    return text[:end].strip().lower()


def _shown(name: str) -> str:
    """A name as the warning prints it: cut at `MAX_NAME_CHARS`."""
    return name if len(name) <= MAX_NAME_CHARS else name[:MAX_NAME_CHARS] + "…"


# The exact ancestor names of the owner's exports, normalised, and the layer
# each one is. Read as a description of two CAD trees, because that is what it
# is. From the first, `6S3P_50S_STR.glb` (05.09.2026): `Difference` is a
# boolean-operation artefact name that the owner confirmed is the two slotted
# plates, «Холдер»; `od=1,7 cm id=0,7 cm` is the thin harness (seven colours
# into a JST XH2.54 7P connector) and `od=4,6 cm id=2,4 cm` the thick cable
# (black and red silicone only), which is why two names that differ by three
# millimetres of bore land on different layers. From the second,
# `3S4P_EVE50PL.glb` (24.10.2026, «Р-25e»): the EVE 50PL cell, the 4-pin
# balance plug, the reinforced tape `Duct tape_2x6` (insulation, as the rings
# are), and the `Connector XT60H-F` group, whose bodies hang directly under it
# in this tree. That last key is the first tree's `Connector XT60H-F#1` too:
# `normalise` drops the `#1`, so one key serves both.
PART_LAYERS: Mapping[str, str] = {
    "cell_21700 _sams_50s": "cells",
    "cell_21700_eve 50pl": "cells",
    "od=1,7 cm id=0,7 cm": "balancer",
    "jst xh2.54 7p": "balancer",
    "jst xh2.54 4p": "balancer",
    "difference": "holder",
    "connector xt60h-f": "power",
    "od=4,6 cm id=2,4 cm": "power",
    "xt60h-f": "power",
    "insulating ring 21700": "insulation",
    "duct tape_2x6": "insulation",
    "soldering": "solder",
    "soldering balance": "solder",
}

# The nickel strips are the one family the CAD numbers rather than names —
# `Kvadrat_` and whatever the draughtsman appended — so a prefix identifies
# them where an exact name cannot. Tested against the case-folded name with the
# copy index still on it, not against `normalise`'s output: for a strip named
# plainly `Kvadrat_1` the copy index IS the whole tail, and stripping it first
# would leave `kvadrat`, fail this prefix, and send to «Інше» a part the
# rule was written to accept. Every name `normalise` would have matched matches
# here too — the strip only ever removes a suffix — so this is the same rule,
# widened at the end that bites.
WELD_STRIP_PREFIX = "kvadrat_"

# «Ж-2c» — the second step, after the exact table: a word the CAD author put in
# the name says what family the part belongs to. Matched as a substring of the
# normalised (case-folded) name, because CAD names glue words together
# (`OuterShell`) and number them (`Strip 3P`). The ORDER is the rule: the first
# family whose word occurs wins, so the more specific families come first —
# `Connector cover` is a connector, `Cell insulator` is insulation, `Balancer
# wire` is the balancer. A JST plug is the balancer and an XT60 the power lead,
# as the exact table already classes them; a bare wire or cable is the power
# lead, «Силовий провід» being the one cable layer there is.
FAMILY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("insulation", ("duct tape", "tape", "kapton", "insul")),
    ("balancer", ("balancer", "bms", "jst")),
    ("power", ("xt60", "xt90", "anderson", "connector")),
    ("power", ("wire", "cable", "od=")),
    ("weld_strip", ("strip", "nickel")),
    ("shell", ("shell", "case", "housing", "cover", "outer")),
    ("cells", ("cell",)),
)


def family_layer(name: str) -> str | None:
    """The layer a family word in this normalised name points to, or None."""
    for code, words in FAMILY_RULES:
        if any(word in name for word in words):
            return code
    return None


# THE rule for a body with no part name above it, and never for any other. The
# reference pack has four such bodies and the second export thirty-nine, all
# hanging straight under the root assembly through unnamed nodes; for them
# the material is the only thing the file says. A named body never reaches this
# table — an unknown name goes to «Інше», because rescuing it by material is the
# grouping-by-material the module docstring forbids.
#
# Every key is a material name that names a material. A CAD appearance —
# anything in square brackets (`[Color I05]`) or starting with `*` (`*2`) — is a
# swatch, not evidence, and is never added here, whatever it would place: a
# nameless body that carries only an appearance lands in «Інше» and is named by it.
MATERIAL_LAYERS: Mapping[str, str] = {
    "solder": "solder",
    "nickel": "weld_strip",
    "welding point": "weld_strip",
    "paper1": "insulation",
    "reinforced tape": "insulation",
    "reinforced black tape": "insulation",
}

# What `unresolved_nameless` says for a nameless body whose primitives carry no
# material at all — shown to the director in the upload warning, so Ukrainian.
NO_MATERIAL_UK = "без матеріалу"

# How a nameless body in «Інше» is listed in `unknown_parts`: it has no name,
# so it is listed by what the file does say about it — its materials.
NAMELESS_UK = "без назви"


@dataclass(frozen=True)
class Classification:
    """The whole of what the upload service needs to store and to decide.

    `assignments` is written into each mesh node's `extras`, `manifest` is
    stored as `catalog_media.layers` and becomes the checkbox list.
    `unresolved` holds the part names no rule knows, and `unresolved_nameless`
    the material names of the bodies that have no part name at all and whose
    material places them nowhere (sorted, deduplicated, `NO_MATERIAL_UK` for a
    body with no material), `nameless_bodies` how many such bodies there are.
    Since «Ж-2c» all of them are in `OTHER`, and `unknown_parts` is the one
    list the manifest and the upload warning print: the unknown names, then
    each kind of nameless body by its materials. `by_material` is the count
    the material rule placed: four on the reference pack, and a jump in it is
    the signal that a new export has lost its part names. `by_family` is the
    count the family words placed — zero on both reference exports, and the
    number to read when a new export lands somewhere unexpected.
    """

    assignments: dict[int, str]
    manifest: list[dict[str, Any]]
    unresolved: list[str]
    by_material: int
    unresolved_nameless: list[str] = field(default_factory=list)
    nameless_bodies: int = 0
    by_family: int = 0
    unknown_parts: list[str] = field(default_factory=list)


def _part_name(node: Mapping[str, Any]) -> str | None:
    """The node's name if it is one a person gave, else None.

    Unnamed nodes, blank names and the exporter's `Geom3D*` wrappers all
    answer None — none of them is the group a checkbox is about.
    """
    raw = node.get("name")
    if not isinstance(raw, str):
        return None
    stripped = raw.strip()
    if not stripped or stripped.lower().startswith(_EXPORTER_LEAF_PREFIX):
        return None
    return stripped


def _ancestor_names(nodes: list[dict[str, Any]], parents: Mapping[int, int]) -> list[str | None]:
    """Per node, the name of the nearest node at or above it that names a part.

    The answer starts at the node itself rather than at its parent: on the
    owner's export the mesh node is always the `Geom3D` leaf and the name is
    above it, but an export that attaches a mesh straight to the named group
    is a shape the CAD is free to produce, and it would be perverse to skip
    over the only name in the chain.

    Unnamed nodes are stepped over rather than accepted — an anonymous wrapper
    is not the group the checkbox is about.

    The CAD's root assembly is not a part either: its name is the name of the
    FILE. Both exports are SimLab glTF, and both have the same shape — node 0
    unnamed, carrying only the Y-up axis matrix, and the assembly as node 1
    under it (`Assembly-160`, `Assembly-424`), with the parts as its children.
    A body that hangs under the assembly through unnamed nodes only has no
    part name, and None is the honest answer; returning `Assembly-424` made
    the second export's refusal list the file itself as a part it could not
    place. The root assembly is a topmost named node (nothing named above it)
    with other named nodes below it — not «a node without a parent», because
    of that unnamed node 0, and not every topmost named node, because in a
    single-part model the topmost named node IS the part.

    One pass from the top down, O(nodes): each node's answers are its parent's
    answers plus its own name, so nothing is ever walked twice. An earlier
    version walked up from every named node and from every mesh, which is
    nodes × depth — on a file a director uploaded, a 100 000-deep chain would
    have held a worker for hours. A `children` array that points back upward
    (a cycle, which the spec forbids) cannot spin the pass either: a node the
    top-down sweep never reached is taken as a root of its own, once.
    """
    count = len(nodes)
    children: list[list[int]] = [[] for _ in range(count)]
    for child, parent in parents.items():
        if 0 <= child < count and 0 <= parent < count:
            children[parent].append(child)

    named: list[str | None] = [_part_name(node) for node in nodes]
    nearest: list[int | None] = [None] * count  # nearest named node at or above
    topmost: list[int | None] = [None] * count  # topmost named node at or above
    assemblies: set[int] = set()
    visited = [False] * count

    def sweep(root: int) -> None:
        visited[root] = True
        stack: list[tuple[int, int | None]] = [(root, None)]
        while stack:
            index, parent = stack.pop()
            above_top = topmost[parent] if parent is not None else None
            if named[index] is not None:
                nearest[index] = index
                if above_top is not None:
                    # A named node below a named node: the topmost one is an
                    # assembly, whatever else it is.
                    assemblies.add(above_top)
                topmost[index] = above_top if above_top is not None else index
            else:
                nearest[index] = nearest[parent] if parent is not None else None
                topmost[index] = above_top
            for child in children[index]:
                if not visited[child]:
                    visited[child] = True
                    stack.append((child, index))

    for index in range(count):
        if index not in parents and not visited[index]:
            sweep(index)
    for index in range(count):
        if not visited[index]:
            sweep(index)

    answers: list[str | None] = []
    for index in range(count):
        holder = nearest[index]
        answers.append(None if holder is None or holder in assemblies else named[holder])
    return answers


def _is_appearance(name: str) -> bool:
    """A CAD appearance swatch (`[Color I05]`, `*2`), which is never evidence.

    Checked in code rather than left to the absence of such keys in
    `MATERIAL_LAYERS`, so that a key added there by mistake still places
    nothing: the swatch says which colour the CAD painted a face, not what the
    body is made of.
    """
    stripped = name.strip()
    return stripped.startswith("*") or (stripped.startswith("[") and stripped.endswith("]"))


def _material_names(index: int, gltf: Mapping[str, Any]) -> list[str]:
    """The material names of the node's primitives, in primitive order."""
    nodes = gltf.get("nodes") or []
    if not 0 <= index < len(nodes):
        return []
    mesh_index = nodes[index].get("mesh")
    meshes = gltf.get("meshes") or []
    if not isinstance(mesh_index, int) or not 0 <= mesh_index < len(meshes):
        return []
    materials = gltf.get("materials") or []
    names: list[str] = []
    for primitive in meshes[mesh_index].get("primitives") or []:
        material_index = primitive.get("material")
        if not isinstance(material_index, int) or not 0 <= material_index < len(materials):
            continue
        name = materials[material_index].get("name")
        if isinstance(name, str) and name.strip():
            names.append(name.strip())
    return names


def _material_layer(material_names: list[str]) -> str | None:
    """What a NAMELESS body's own material says it is made of.

    Only consulted for a body with no part name above it — never as a rescue
    for a name the table does not know. The first primitive whose material is
    in `MATERIAL_LAYERS` decides — a mesh split across primitives is split by
    material, and mixing solder with nickel inside one node does not happen in
    either tree. An appearance swatch is skipped, never looked up.
    """
    for name in material_names:
        if len(name) > MAX_NAME_CHARS or _is_appearance(name):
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

    Two paths, and a body takes exactly one. A body with a part name above it
    is placed by the exact table, then by the family words, then into
    `OTHER`. A body with no part name above it is placed by its material, or
    into `OTHER`. Every mesh node gets a layer; nothing is refused here.
    """
    nodes: list[dict[str, Any]] = gltf.get("nodes") or []
    parents = parent_map(gltf)
    ancestors = _ancestor_names(nodes, parents)

    assignments: dict[int, str] = {}
    unresolved: list[str] = []
    nameless: list[str] = []
    nameless_parts: list[str] = []
    nameless_bodies = 0
    by_material = 0
    by_family = 0

    for index in mesh_node_indices(gltf):
        ancestor = ancestors[index] if 0 <= index < len(ancestors) else None

        layer: str | None = None
        if ancestor is not None:
            # A name past `MAX_NAME_CHARS` is never looked up: no part a
            # person typed is that long, and it lands in «Інше» under its
            # first characters, never rescued by its material.
            if len(ancestor) <= MAX_NAME_CHARS:
                key = normalise(ancestor)
                layer = PART_LAYERS.get(key)
                if layer is None and ancestor.lower().startswith(WELD_STRIP_PREFIX):
                    layer = "weld_strip"
                if layer is None:
                    layer = family_layer(key)
                    if layer is not None:
                        by_family += 1
            if layer is None:
                # The name is what the director sees in the CAD tree, and it
                # is what the warning prints. The material is not consulted:
                # an unknown name is a gap in the table, not a nameless body.
                unresolved.append(_shown(ancestor))
                layer = OTHER
        else:
            material_names = _material_names(index, gltf)
            layer = _material_layer(material_names)
            if layer is None:
                shown = sorted({_shown(name) for name in material_names})
                nameless.extend(shown or [NO_MATERIAL_UK])
                nameless_parts.append(
                    f"{NAMELESS_UK} ({', '.join(shown)})" if shown else NAMELESS_UK
                )
                nameless_bodies += 1
                layer = OTHER
            else:
                by_material += 1

        assignments[index] = layer

    counts: dict[str, int] = {}
    for code in assignments.values():
        counts[code] = counts.get(code, 0) + 1

    unknown_parts = sorted(set(unresolved)) + sorted(set(nameless_parts))

    # LAYERS order, not counting order: this list is the checkbox column, and a
    # panel whose controls reshuffle between two models is a panel nobody
    # trusts. A layer no part of this model has is dropped rather than shown
    # disabled — a battery without a balancer is a real product, not a fault.
    manifest: list[dict[str, Any]] = []
    for known in LAYERS:
        if not counts.get(known.code):
            continue
        entry: dict[str, Any] = {
            "code": known.code,
            "label_uk": known.label_uk,
            "node_count": counts[known.code],
        }
        if known.code == OTHER:
            entry["unknown_parts"] = unknown_parts
        manifest.append(entry)

    return Classification(
        assignments=assignments,
        manifest=manifest,
        unresolved=sorted(set(unresolved)),
        by_material=by_material,
        unresolved_nameless=sorted(set(nameless)),
        nameless_bodies=nameless_bodies,
        by_family=by_family,
        unknown_parts=unknown_parts,
    )
