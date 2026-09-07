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

Why this runs on the server and not in the viewer. The stored file is the
single truth for three readers that never share code: the panel's three.js
viewer, the automatic snapshot that becomes the card thumbnail, and the
instruction pages of batch `И`. A fix applied in the viewer would leave the
thumbnail and the printed instruction showing the white sheet, and the two
would drift the first time either was touched. The owner decided this on
05.09.2026.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from core.battery_layers import normalise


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
    "welding point": Look(colour=(0.30, 0.25, 0.22), metallic=0.35, roughness=0.85, specular=0.3),
    "solder": Look(colour=(0.46, 0.47, 0.49), metallic=0.70, roughness=0.60, specular=0.4),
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

    Alpha is carried through untouched: nothing in this table is transparent
    today, and a future translucent cover must not be made opaque by a metal
    correction.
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

        pbr = material.setdefault("pbrMetallicRoughness", {})
        red, green, blue, alpha = _base_colour_factor(pbr)
        pbr["baseColorFactor"] = [
            red * look.colour[0],
            green * look.colour[1],
            blue * look.colour[2],
            alpha,
        ]
        # The `baseColorTexture` entry is untouched on purpose: it is the
        # brushed grain and the burn rings, and it is multiplied by the factor
        # above rather than replaced by it.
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
                # Replaced whole rather than edited: the object's two textures
                # are the near-white sheen maps, and leaving either of them in
                # place keeps the material white however low the factor goes.
                extensions["KHR_materials_specular"] = {"specularFactor": look.specular}

        rewritten += 1

    return rewritten
