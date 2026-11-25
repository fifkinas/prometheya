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

«Р-25h» (25.11.2026) drew one exception to «a name is the evidence»: a name a
CAD system gives a body by itself (`Difference`, `Union`, `Body`, …,
`CAD_ARTEFACT_NAMES`) is no evidence at all. The plant's 3S6P model had three
`Difference` bodies in «Холдер» — a piece of the XT90 cover and two solder
joints — because the first export's plates were called that. Such a body is
placed by what it belongs to: the first part up the whole chain the table or
a family word knows, else its own material, else «Інше». Every placement
carries its reason (`Classification.reasons` beside `sources`), which the
tuning screen prints, and `CLASSIFIER_VERSION` is stamped into the file so a
stored model classified by an older order is rewritten once.
"""

from collections.abc import Iterable, Mapping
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

_LAYER_CODES = frozenset(layer.code for layer in LAYERS)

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
# is. From the first, `6S3P_50S_STR.glb` (05.09.2026): `od=1,7 cm id=0,7 cm`
# is the thin harness (seven colours
# into a JST XH2.54 7P connector) and `od=4,6 cm id=2,4 cm` the thick cable
# (black and red silicone only), which is why two names that differ by three
# millimetres of bore land on different layers. From the second,
# `3S4P_EVE50PL.glb` (24.10.2026, «Р-25e»): the EVE 50PL cell, the 4-pin
# balance plug, the reinforced tape `Duct tape_2x6` (insulation, as the rings
# are), and the `Connector XT60H-F` group, whose bodies hang directly under it
# in this tree. That last key is the first tree's `Connector XT60H-F#1` too:
# `normalise` drops the `#1`, so one key serves both.
#
# `difference` was here as «Холдер» until «Р-25h»: the owner said the first
# export's `Difference` bodies were the two slotted plates, and the plant's
# 3S6P export (21.11.2026) then put a piece of the XT90 cover and two solder
# joints there. It is a CAD artefact name now (`CAD_ARTEFACT_NAMES`).
PART_LAYERS: Mapping[str, str] = {
    "cell_21700 _sams_50s": "cells",
    "cell_21700_eve 50pl": "cells",
    "od=1,7 cm id=0,7 cm": "balancer",
    "jst xh2.54 7p": "balancer",
    "jst xh2.54 4p": "balancer",
    "connector xt60h-f": "power",
    "od=4,6 cm id=2,4 cm": "power",
    "xt60h-f": "power",
    "insulating ring 21700": "insulation",
    "duct tape_2x6": "insulation",
    "soldering": "solder",
    "soldering balance": "solder",
}

# «Р-25h» — what a CAD system calls a body by itself: the boolean and feature
# operations that made it. Such a name says how the body was cut, not what it
# is, so it is never looked up as a part; the body takes the layer of the part
# it belongs to (`classify`). Only `Difference` has been seen on the plant (the
# census of 25.11.2026 over its one stored model found no other unknown name);
# the rest are here because without the set they would fall to «Інше» anyway,
# so asking the part above can only help. The set grows from what a census of
# the plant's files prints, never from guesses. Matched after `normalise` and
# with trailing digits and separators stripped (`Body1`, `Extrude-3`).
CAD_ARTEFACT_NAMES: frozenset[str] = frozenset(
    {"difference", "union", "intersection", "body", "solid", "cut", "extrude", "mirror"}
)

# What `is_cad_artefact` strips from the right of a normalised name before the
# match: the numbering a CAD appends to its operations and what separates it.
_ARTEFACT_TAIL = "0123456789 _-.#()"


def is_cad_artefact(key: str) -> bool:
    """Whether this normalised name is a CAD operation's own name for a body."""
    return key.rstrip(_ARTEFACT_TAIL) in CAD_ARTEFACT_NAMES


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
#
# `holder` came with «Р-25h», when `difference` left the exact table and no
# name was left that says «Холдер»: a `Cell holder` is the holder, so it comes
# before `cell`, and a `Holder cover` the holder before the case.
FAMILY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("insulation", ("duct tape", "tape", "kapton", "insul")),
    ("balancer", ("balancer", "bms", "jst")),
    ("power", ("xt60", "xt90", "anderson", "connector")),
    ("power", ("wire", "cable", "od=")),
    ("weld_strip", ("strip", "nickel")),
    ("holder", ("holder",)),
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
# grouping-by-material the module docstring forbids. The one exception
# («Р-25h») is a body whose only name is a CAD artefact name (`Difference`)
# with no known part above it: that name says nothing, so it is nameless.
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


# «Р-25g-a» — the names and layers people give, as data. A rule says what a
# group of parts is: its layer (None = leave it to the classifier below) and
# its name on the tables (None = the layer's label). The rules live in the
# `part_rules` table and are read by the service; this module only receives
# them, so it stays pure and its own tables above stay untouched by hand.
#
# The order a body is placed in (concept §5): the card's rules (by node, then
# by name or by appearance), the plant's rules (by name only), then the exact
# table, the family words, the material, «Інше». A plant rule never matches by
# appearance: `[Color I05]` is a swatch the CAD painted, and on another
# battery it may be anything (see `_is_appearance`).

RULE_SCOPES = ("plant", "card")
RULE_MATCH_KINDS = ("name", "appearance", "node")

# The prefix of the group key written into every mesh node as `extras.part`:
# a named body by its part name after `normalise`, a nameless body by the
# sorted set of its material names.
PART_NAMED = "n:"
PART_NAMELESS = "a:"

# Where a body's layer came from — what the tuning screen marks.
SOURCE_RULE = "rule"
SOURCE_TABLE = "table"
SOURCE_FAMILY = "family"
SOURCE_MATERIAL = "material"
SOURCE_OTHER = "other"
# «Р-25h»: a body with a CAD artefact name, placed by the part above it.
SOURCE_ANCESTOR = "ancestor"

# «Р-25h» — the order of asking this module implements, as a number stamped
# into every battery file's root `extras.classifier`. A file without it was
# stamped before the number existed (order 1, `difference` → «Холдер»). Raise
# it whenever a change here would place some stored body elsewhere: the
# start-up pass (`catalog_tuning_service.restamp_older_classifier`) rewrites
# every confirmed model whose stamp carries a smaller one, once.
CLASSIFIER_VERSION = 2


@dataclass(frozen=True)
class PartRule:
    """What a rule says about the parts it matches."""

    layer: str | None = None
    name_uk: str | None = None


@dataclass(frozen=True)
class RuleRow:
    """One `part_rules` row as the service hands it over — no ORM in this module."""

    scope: str
    match_kind: str
    match_key: str
    layer_code: str | None = None
    name_uk: str | None = None
    media_sha: str | None = None


@dataclass(frozen=True)
class PartRules:
    """The rules in force for one model, split by what they match.

    Built by `from_rows`, which drops what may never match: a plant rule by
    appearance or by node (the schema refuses both, and this refuses them a
    second time so a hand-written row cannot place a part), a node rule made
    on another file, a layer code that is not one of the nine.
    """

    card_nodes: Mapping[int, PartRule] = field(default_factory=dict)
    card_names: Mapping[str, PartRule] = field(default_factory=dict)
    card_appearances: Mapping[str, PartRule] = field(default_factory=dict)
    plant_names: Mapping[str, PartRule] = field(default_factory=dict)

    @classmethod
    def from_rows(cls, rows: Iterable[RuleRow], *, geometry_sha: str | None) -> "PartRules":
        """Sort the rows into the four lookups. A later row wins over an earlier one.

        `geometry_sha` is the digest of the file's binary chunk — the geometry
        a node rule's `pid` points into. The file's own sha changes at every
        publish (its JSON is rewritten), the binary chunk never does, so this
        is what keeps a node rule on its node across publishes and off any
        other upload.
        """
        codes = {layer.code for layer in LAYERS}
        card_nodes: dict[int, PartRule] = {}
        card_names: dict[str, PartRule] = {}
        card_appearances: dict[str, PartRule] = {}
        plant_names: dict[str, PartRule] = {}
        for row in rows:
            layer = row.layer_code if row.layer_code in codes else None
            name = (row.name_uk or "").strip() or None
            if layer is None and name is None:
                continue
            rule = PartRule(layer=layer, name_uk=name)
            key = row.match_key.strip()
            if row.scope == "plant":
                if row.match_kind == "name":
                    plant_names[normalise(key)] = rule
            elif row.scope == "card":
                if row.match_kind == "name":
                    card_names[normalise(key)] = rule
                elif row.match_kind == "appearance":
                    card_appearances[key] = rule
                elif (
                    row.match_kind == "node"
                    and geometry_sha is not None
                    and row.media_sha == geometry_sha
                    and key.isdecimal()
                ):
                    card_nodes[int(key)] = rule
        return cls(
            card_nodes=card_nodes,
            card_names=card_names,
            card_appearances=card_appearances,
            plant_names=plant_names,
        )


NO_RULES = PartRules()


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
    # «Р-25g-a», per mesh node index: the group key (`extras.part`), the name a
    # rule gave (absent = the layer's label), and where the layer came from
    # (one of the `SOURCE_*` words). `part_names` is the group key → the name
    # the CAD tree shows for it, the way the tuning screen prints it.
    parts: dict[int, str] = field(default_factory=dict)
    names: dict[int, str] = field(default_factory=dict)
    sources: dict[int, str] = field(default_factory=dict)
    part_names: dict[str, str] = field(default_factory=dict)
    # «Р-25h», per mesh node index: what the `ancestor` and `material` sources
    # rest on — the CAD name of the part above, or the material's name — so
    # the tuning screen can say «за деталлю вище: XT90H-F with cover».
    reasons: dict[int, str] = field(default_factory=dict)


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


def _named_layer(name: str) -> tuple[str | None, str | None]:
    """The layer the exact table or a family word gives this part name, and which of the two.

    `(None, None)` for a name neither knows, for a name past `MAX_NAME_CHARS`
    (never looked up) and for a CAD artefact name, which is no evidence.
    """
    if len(name) > MAX_NAME_CHARS:
        return None, None
    key = normalise(name)
    if is_cad_artefact(key):
        return None, None
    layer = PART_LAYERS.get(key)
    if layer is None and name.lower().startswith(WELD_STRIP_PREFIX):
        layer = "weld_strip"
    if layer is not None:
        return layer, SOURCE_TABLE
    layer = family_layer(key)
    if layer is not None:
        return layer, SOURCE_FAMILY
    return None, None


def _ancestor_names(
    nodes: list[dict[str, Any]], parents: Mapping[int, int]
) -> tuple[list[str | None], list[str | None]]:
    """Per node, the name of the nearest node at or above it that names a part — and its owner.

    The second list («Р-25h») is, per node, the name of the first node above
    that nearest named one which the exact table or a family word recognises
    — the part a body with a CAD artefact name belongs to. Unknown names
    between are walked past, the root assembly is never an owner, and None
    means nothing above is known.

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
    recognised = [name is not None and _named_layer(name)[0] is not None for name in named]
    nearest: list[int | None] = [None] * count  # nearest named node at or above
    topmost: list[int | None] = [None] * count  # topmost named node at or above
    known: list[int | None] = [None] * count  # nearest recognised named node at or above
    known_above: list[int | None] = [None] * count  # the same, strictly above
    assemblies: set[int] = set()
    visited = [False] * count

    def sweep(root: int) -> None:
        visited[root] = True
        stack: list[tuple[int, int | None]] = [(root, None)]
        while stack:
            index, parent = stack.pop()
            above_top = topmost[parent] if parent is not None else None
            known_above[index] = known[parent] if parent is not None else None
            known[index] = index if recognised[index] else known_above[index]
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
    owners: list[str | None] = []
    for index in range(count):
        holder = nearest[index]
        if holder is None or holder in assemblies:
            answers.append(None)
            owners.append(None)
            continue
        answers.append(named[holder])
        owner = known_above[holder]
        owners.append(None if owner is None or owner in assemblies else named[owner])
    return answers, owners


def _is_appearance(name: str) -> bool:
    """A CAD appearance swatch (`[Color I05]`, `*2`), which is never evidence.

    Checked in code rather than left to the absence of such keys in
    `MATERIAL_LAYERS`, so that a key added there by mistake still places
    nothing: the swatch says which colour the CAD painted a face, not what the
    body is made of.
    """
    stripped = name.strip()
    return stripped.startswith("*") or (stripped.startswith("[") and stripped.endswith("]"))


def _unsplit(name: str) -> str:
    """A material name without the `" (layer)"` tail `split_by_layer` gives its clone.

    The stored file carries `Nickel (weld_strip)` where the upload carried
    `Nickel` (`core/material_looks.py`). A saved model is classified again at
    every publish («Р-25g-a»), and a nameless strip body must then land where
    it landed at upload and keep its group key — so the clone answers to the
    material it was cloned from. Only a tail that names one of the nine layers
    is dropped; `Paper (1)` is a name.
    """
    stripped = name.strip()
    if stripped.endswith(")"):
        head, sep, tail = stripped[:-1].rpartition(" (")
        if sep and tail in _LAYER_CODES:
            return head.strip()
    return stripped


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
            names.append(_unsplit(name))
    return names


def _material_layer(material_names: list[str]) -> tuple[str, str] | None:
    """What a NAMELESS body's own material says it is made of: (layer, material name).

    Only consulted for a body with no part name above it, or («Р-25h») with
    only a CAD artefact name and no known part above — never as a rescue for
    a name the table does not know. The first primitive whose material is in
    `MATERIAL_LAYERS` decides — a mesh split across primitives is split by
    material, and mixing solder with nickel inside one node does not happen in
    either tree. An appearance swatch is skipped, never looked up.
    """
    for name in material_names:
        if len(name) > MAX_NAME_CHARS or _is_appearance(name):
            continue
        layer = MATERIAL_LAYERS.get(normalise(name))
        if layer is not None:
            return layer, name
    return None


def part_key(ancestor: str | None, material_names: list[str]) -> str:
    """The group key a mesh node is stamped with as `extras.part` («Р-25g-a»).

    A named body is grouped by its part name after `normalise` — the 162 cells
    of the reference pack are one group, whatever copy index each carries. A
    nameless body is grouped by what the file does say about it, the sorted set
    of its material names: the eight `[Color I05]` faces of the second export
    are one group, and two bodies of the same materials always share a key.
    """
    if ancestor is not None:
        return PART_NAMED + normalise(ancestor[:MAX_NAME_CHARS])
    return PART_NAMELESS + appearance_key(material_names)


def appearance_key(material_names: list[str]) -> str:
    """What an appearance rule of a card matches: the body's materials, sorted, deduplicated."""
    return ", ".join(sorted({name for name in material_names if len(name) <= MAX_NAME_CHARS}))


def nameless_label(material_names: list[str]) -> str:
    """How a nameless body is listed — «без назви (…)», as the upload warning prints it."""
    shown = sorted({_shown(name) for name in material_names})
    return f"{NAMELESS_UK} ({', '.join(shown)})" if shown else NAMELESS_UK


def _first(*rules: PartRule | None) -> tuple[str | None, str | None]:
    """The layer of the first rule that sets one, and the name of the first that names."""
    layer: str | None = None
    name: str | None = None
    for rule in rules:
        if rule is None:
            continue
        if layer is None and rule.layer is not None:
            layer = rule.layer
        if name is None and rule.name_uk is not None:
            name = rule.name_uk
    return layer, name


def classify(gltf: dict[str, Any], rules: PartRules | None = None) -> Classification:
    """Place every mesh node of a parsed glTF into one of `LAYERS`.

    Pure over the JSON chunk: no I/O, no mutation of `gltf`, and no dependency
    on the binary buffer, so the upload validator can run it before it has
    decided to keep the file at all.

    Three paths, and a body takes exactly one. A body with a part name above
    it is placed by the exact table, then by the family words, then into
    `OTHER`. A body whose nearest name is a CAD artefact name («Р-25h») is
    placed by the first known part above it, then by its material, then into
    `OTHER`. A body with no part name above it is placed by its material, or
    into `OTHER`. Every mesh node gets a layer; nothing is refused here.

    `rules` («Р-25g-a») go first: the card's (by node, by name or by
    appearance), then the plant's (by name). A rule that sets no layer leaves
    the layer to the steps above and only names the part. Without rules the
    answer is exactly what it was before rules existed.
    """
    rules = rules or NO_RULES
    nodes: list[dict[str, Any]] = gltf.get("nodes") or []
    parents = parent_map(gltf)
    ancestors, owners = _ancestor_names(nodes, parents)

    assignments: dict[int, str] = {}
    parts: dict[int, str] = {}
    names: dict[int, str] = {}
    sources: dict[int, str] = {}
    reasons: dict[int, str] = {}
    part_names: dict[str, str] = {}
    unresolved: list[str] = []
    nameless: list[str] = []
    nameless_parts: list[str] = []
    nameless_bodies = 0
    by_material = 0
    by_family = 0

    for index in mesh_node_indices(gltf):
        ancestor = ancestors[index] if 0 <= index < len(ancestors) else None
        material_names = _material_names(index, gltf)
        group = part_key(ancestor, material_names)
        parts[index] = group
        if group not in part_names:
            part_names[group] = (
                _shown(ancestor) if ancestor is not None else nameless_label(material_names)
            )

        # The rules first. A name past `MAX_NAME_CHARS` is never looked up —
        # neither by the table nor by a rule; a node rule still reaches it.
        looked_up = ancestor is not None and len(ancestor) <= MAX_NAME_CHARS
        key = normalise(ancestor) if looked_up and ancestor is not None else None
        if ancestor is None:
            ruled_layer, ruled_name = _first(
                rules.card_nodes.get(index),
                rules.card_appearances.get(appearance_key(material_names)),
            )
        else:
            ruled_layer, ruled_name = _first(
                rules.card_nodes.get(index),
                rules.card_names.get(key) if key is not None else None,
                rules.plant_names.get(key) if key is not None else None,
            )
        if ruled_name is not None:
            names[index] = ruled_name

        layer: str | None = ruled_layer
        if layer is not None:
            sources[index] = SOURCE_RULE
        elif ancestor is not None and key is not None and is_cad_artefact(key):
            # «Р-25h»: `Difference` says how the body was cut, not what it is.
            # The part it belongs to decides, then its own material, then
            # «Інше» — where its name is listed like any unknown name.
            owner = owners[index] if 0 <= index < len(owners) else None
            if owner is not None:
                layer, _ = _named_layer(owner)
                sources[index] = SOURCE_ANCESTOR
                reasons[index] = _shown(owner)
            else:
                found = _material_layer(material_names)
                if found is not None:
                    layer, material = found
                    by_material += 1
                    sources[index] = SOURCE_MATERIAL
                    reasons[index] = material
            if layer is None:
                unresolved.append(_shown(ancestor))
                layer = OTHER
                sources[index] = SOURCE_OTHER
        elif ancestor is not None:
            layer, source = _named_layer(ancestor)
            if layer is not None and source is not None:
                sources[index] = source
                if source == SOURCE_FAMILY:
                    by_family += 1
            else:
                # The name is what the director sees in the CAD tree, and it
                # is what the warning prints. The material is not consulted:
                # an unknown name is a gap in the table, not a nameless body.
                unresolved.append(_shown(ancestor))
                layer = OTHER
                sources[index] = SOURCE_OTHER
        else:
            found = _material_layer(material_names)
            if found is None:
                shown = sorted({_shown(name) for name in material_names})
                nameless.extend(shown or [NO_MATERIAL_UK])
                nameless_parts.append(nameless_label(material_names))
                nameless_bodies += 1
                layer = OTHER
                sources[index] = SOURCE_OTHER
            else:
                layer, material = found
                by_material += 1
                sources[index] = SOURCE_MATERIAL
                reasons[index] = material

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
        parts=parts,
        names=names,
        sources=sources,
        part_names=part_names,
        reasons=reasons,
    )
