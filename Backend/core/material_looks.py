"""Repair the four metal materials the CAD exporter renders as one white sheet.

The owner reported the same fault twice — the model is over-lit — and named
the cause exactly on the second pass: the nickel strip blazes, and the weld
points and the solder points vanish into it. It is not a lighting fault, and no
change to the viewer's lights fixes it. The measurement behind that:

- the CAD exporter writes every metal as spec/gloss, and `gltf-transform
  metalrough` converts those to `metallicFactor` 0 with no roughness written,
  which glTF defaults to 1.0 — a fully rough dielectric, i.e. paper;
- it also emits `KHR_materials_ior` with `ior: 1000` (a perfect mirror; glass
  is 1.5) and `KHR_materials_specular` with `specularColorFactor`
  [0.5, 0.5, 0.5] plus a `specularTexture` and a `specularColorTexture`, which
  are near-white maps;
- underneath all of that sit base textures whose mean brightness measures 219
  to 232 out of 255.

Four materials arrive in that state — `Nickel`, `Welding point` (51,408
triangles of geometry of its own), `solder` and `Aluminum1` — so the parts a
person most needs to tell apart are the ones that merge.

The base colour texture is deliberately kept and multiplied rather than
replaced: it carries the brushed grain of the strip and the burn rings around
each weld, which is the detail that makes the picture worth showing at all.
What is thrown away is the sheen: `KHR_materials_specular` is replaced whole,
because its textures are the near-white maps that caused this, and a factor
alone cannot outvote them.

One material is not one part. `Nickel` is a single material worn by 62 nodes of
the reference pack — 54 of them the plated caps and rims of the cells, 7 the
weld strip, 1 the balancer — so a value that makes the strip read as a strip
darkens the tops of the cells with it, and the two go on touching each other in
the picture. That is what the owner saw on 07.09.2026 — his words were
«лента от верхушки ячеек там одна текстурка, и она сливается».
`LAYER_LOOKS` and `split_by_layer` below answer it: the material is cloned
once for the layer that needs to differ, the
primitives of that layer's nodes are repointed at the clone, and every other
wearer keeps the original. It is scoped by LAYER and not by material name
because the material name is exactly what the two parts have in common.

Why this runs on the server and not in the viewer. The stored file is the
single truth for three readers that never share code: the panel's three.js
viewer, the automatic snapshot that becomes the card thumbnail, and the
instruction pages of batch `И`. A fix applied in the viewer would leave the
thumbnail and the printed instruction showing the white sheet, and the two
would drift the first time either was touched. The owner decided this on
05.09.2026.
"""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from core.battery_layers import normalise
from core.glb import mesh_node_indices


@dataclass(frozen=True)
class Look:
    """A metal's appearance: a base colour multiplier and its PBR constants.

    `colour` multiplies the existing base colour factor component-wise, so a
    material that already carries a tint keeps it; `specular` is the scalar
    that replaces the whole `KHR_materials_specular` object.
    """

    colour: tuple[float, float, float]
    metallic: float
    roughness: float
    specular: float


# Proven on the prototype of 05.09.2026, not derived from a formula. The two
# structural metals stay bright and fairly smooth so the pack still reads as
# metal; `welding point` is pulled far darker and rougher than anything else
# here because that is what a weld looks like after the heat — it is the
# contrast against the strip that makes the welds countable, and it is the
# single value in this table that the owner asked for by name.
LOOKS: Mapping[str, Look] = {
    "nickel": Look(colour=(0.70, 0.71, 0.73), metallic=0.90, roughness=0.48, specular=0.5),
    "aluminum1": Look(colour=(0.72, 0.73, 0.75), metallic=0.90, roughness=0.55, specular=0.5),
    "welding point": Look(colour=(0.18, 0.14, 0.12), metallic=0.30, roughness=0.90, specular=0.3),
    "solder": Look(colour=(0.46, 0.47, 0.49), metallic=0.70, roughness=0.60, specular=0.4),
}

# The same table, keyed by (layer code, material name) — consulted first, and
# only where a layer has to stop looking like the rest of its material. One
# entry today, measured on 07.09.2026: the strip goes darker and rougher than
# the plated cell caps it lies on, which is what it is in the hand — rolled
# nickel against a mirror-finished can. Read the numbers as absolute for this
# file: the exporter writes no `baseColorFactor` at all on `Nickel`, so the
# multiply below lands on glTF's default of white.
#
# A second entry is a real decision, not a tweak. It means two parts made of
# one material must be told apart in the picture, and the person to decide that
# is the owner, looking at his own screen.
LAYER_LOOKS: Mapping[tuple[str, str], Look] = {
    ("weld_strip", "nickel"): Look(
        colour=(0.34, 0.32, 0.29), metallic=0.85, roughness=0.65, specular=0.4
    ),
}

# glTF's own default when `baseColorFactor` is absent. Spelled out because the
# multiply below has to have something to multiply, and reading the default
# from the spec is what keeps an untinted material untinted.
_DEFAULT_BASE_COLOUR: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0)

# What `KHR_materials_ior` should have said. 1000 is the exporter asking for a
# mirror; 1.5 is glass, and it is the value glTF itself defaults to.
_GLASS_IOR = 1.5


def _base_colour_factor(pbr: Mapping[str, Any]) -> tuple[float, float, float, float]:
    """Read the existing base colour factor, tolerating what an exporter wrote.

    The spec says four numbers, but this runs over a file produced by a chain
    of tools that is not ours; a short array or a non-numeric entry falls back
    to the default component rather than raising, because the alternative is a
    500 on an upload whose only real fault is a cosmetic one.
    """
    raw = pbr.get("baseColorFactor")
    if not isinstance(raw, list):
        return _DEFAULT_BASE_COLOUR
    channels: list[float] = []
    for position, default in enumerate(_DEFAULT_BASE_COLOUR):
        value = raw[position] if position < len(raw) else default
        channels.append(float(value) if isinstance(value, (int, float)) else default)
    return (channels[0], channels[1], channels[2], channels[3])


def apply_looks(gltf: dict[str, Any]) -> int:
    """Rewrite every material named in `LOOKS`, in place; return how many.

    Only the four measured names are touched, matched through
    `battery_layers.normalise` so an exporter's copy index or capitalisation
    does not decide whether the fix lands. Every other material — the cell
    wraps, the insulation, the holder's `Connector cover1` — is left
    byte-identical, because they were never the fault and a global tone pass
    would flatten the colours the layers are recognised by.

    Runs after `split_by_layer`, so a clone that layer scoping has already
    dressed is invisible here: `Nickel (weld_strip)` does not normalise to any
    key of `LOOKS`, which is what keeps the strip's own numbers from being
    multiplied by the cells' on the way past.
    """
    materials = gltf.get("materials")
    if not isinstance(materials, list):
        return 0

    rewritten = 0
    for material in materials:
        name = material.get("name")
        if not isinstance(name, str):
            continue
        look = LOOKS.get(normalise(name))
        if look is None:
            continue

        _wear(material, look)
        rewritten += 1

    return rewritten


def split_by_layer(gltf: dict[str, Any], assignments: Mapping[int, str]) -> int:
    """Give a layer its own copy of a material it shares; return how many copies.

    Runs before `apply_looks` and after the layer codes are stamped, on the
    material as the exporter wrote it — so the numbers in `LAYER_LOOKS` are the
    ones that reach the screen, not those numbers multiplied by the ones in
    `LOOKS`.

    The mesh is cloned, never repointed in place, whenever more than one layer
    wears it. Nothing in the 6S3P does — 63 meshes across 245 nodes, each mesh
    inside a single layer — but a mesh is an addressable thing in glTF and an
    exporter that instances one across two groups is writing a legal file. The
    clone is a new primitive list over the SAME accessors: no vertex is copied,
    it costs one more draw call for the nodes that were split off, and the
    alternative is repainting a cell cap because a strip shares its geometry.
    """
    nodes = gltf.get("nodes")
    meshes = gltf.get("meshes")
    materials = gltf.get("materials")
    if not isinstance(nodes, list) or not isinstance(meshes, list):
        return 0
    if not isinstance(materials, list):
        return 0

    # Which layers wear each mesh. `None` is a node the classifier did not
    # place, and it counts as a wearer of its own: on a battery there are none
    # (an unplaced node is a refusal), but a cell or a material model is not
    # classified at all, and an unplaced node must keep the material it came
    # with rather than quietly follow whatever layer was split off first.
    wearers: dict[int, set[str | None]] = {}
    for index in mesh_node_indices(gltf):
        mesh_index = nodes[index]["mesh"]
        if isinstance(mesh_index, int) and 0 <= mesh_index < len(meshes):
            wearers.setdefault(mesh_index, set()).add(assignments.get(index))

    material_clones: dict[tuple[str, str], int] = {}
    mesh_clones: dict[tuple[int, str], int] = {}

    for index in sorted(assignments):
        if not 0 <= index < len(nodes):
            continue
        layer = assignments[index]
        source = nodes[index].get("mesh")
        if not isinstance(source, int) or not 0 <= source < len(meshes):
            continue

        repaint = _primitives_to_repaint(meshes[source], materials, layer)
        if not repaint:
            # Either nothing here wears a split material, or this node has
            # already been moved onto the clone by an earlier pass over the
            # same mesh — the clone's name matches no key, so this is where a
            # second visit stops.
            continue

        if len(wearers.get(source, set())) > 1:
            target = mesh_clones.get((source, layer))
            if target is None:
                target = len(meshes)
                meshes.append(_clone_mesh(meshes[source]))
                mesh_clones[(source, layer)] = target
            nodes[index]["mesh"] = target
        else:
            target = source

        for position, material_index, name, look in repaint:
            clone = material_clones.get((layer, name))
            if clone is None:
                clone = len(materials)
                materials.append(_clone_material(materials[material_index], layer, look))
                material_clones[(layer, name)] = clone
            meshes[target]["primitives"][position]["material"] = clone

    return len(material_clones)


def _primitives_to_repaint(
    mesh: Mapping[str, Any], materials: list[Any], layer: str
) -> list[tuple[int, int, str, Look]]:
    """Positions in this mesh whose material this layer is supposed to differ on."""
    found: list[tuple[int, int, str, Look]] = []
    primitives = mesh.get("primitives")
    if not isinstance(primitives, list):
        return found
    for position, primitive in enumerate(primitives):
        material_index = primitive.get("material")
        if not isinstance(material_index, int) or not 0 <= material_index < len(materials):
            continue
        name = materials[material_index].get("name")
        if not isinstance(name, str):
            continue
        normalised = normalise(name)
        look = LAYER_LOOKS.get((layer, normalised))
        if look is not None:
            found.append((position, material_index, normalised, look))
    return found


def _clone_mesh(mesh: Mapping[str, Any]) -> dict[str, Any]:
    """A copy of the mesh whose primitives can be repointed without touching the original.

    Shallow everywhere except the primitives, which are the only thing about to
    be written to. `attributes` and `indices` are carried by reference on
    purpose: they are accessor INDICES, so the copy draws the very same
    vertices out of the very same buffer.
    """
    clone = dict(mesh)
    primitives = mesh.get("primitives")
    if isinstance(primitives, list):
        clone["primitives"] = [dict(primitive) for primitive in primitives]
    return clone


def _clone_material(material: Mapping[str, Any], layer: str, look: Look) -> dict[str, Any]:
    """The same material under a second name, wearing the layer's look.

    Deep-copied because the look is written into `pbrMetallicRoughness` and
    `extensions`, and a shared sub-dict would put the strip's roughness on the
    cells' caps — the exact fault this whole function exists to undo.

    The name is what a person reads in a glTF inspector when they ask why one
    pack has two nickels, so it says which layer the second one is for.
    """
    clone = deepcopy(dict(material))
    clone["name"] = f"{material.get('name')} ({layer})"
    _wear(clone, look)
    return clone


def _wear(material: dict[str, Any], look: Look) -> None:
    """Put one look on one material, in place.

    Alpha is carried through untouched: nothing in either table is transparent
    today, and a future translucent cover must not be made opaque by a metal
    correction.
    """
    pbr = material.setdefault("pbrMetallicRoughness", {})
    red, green, blue, alpha = _base_colour_factor(pbr)
    pbr["baseColorFactor"] = [
        red * look.colour[0],
        green * look.colour[1],
        blue * look.colour[2],
        alpha,
    ]
    # The `baseColorTexture` entry is untouched on purpose: it is the brushed
    # grain and the burn rings, and it is multiplied by the factor above rather
    # than replaced by it.
    pbr["metallicFactor"] = look.metallic
    pbr["roughnessFactor"] = look.roughness

    extensions = material.get("extensions")
    if isinstance(extensions, dict):
        if "KHR_materials_ior" in extensions:
            ior = extensions["KHR_materials_ior"]
            if isinstance(ior, dict):
                ior["ior"] = _GLASS_IOR
            else:
                extensions["KHR_materials_ior"] = {"ior": _GLASS_IOR}
        if "KHR_materials_specular" in extensions:
            # Replaced whole rather than edited: the object's two textures are
            # the near-white sheen maps, and leaving either of them in place
            # keeps the material white however low the factor goes.
            extensions["KHR_materials_specular"] = {"specularFactor": look.specular}
