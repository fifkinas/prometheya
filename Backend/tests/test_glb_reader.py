"""The binary glTF reader's arithmetic, tested without a database or a fixture file.

`Backend/core/glb.py` is the one module in the catalog-media path that reads a
stranger's bytes, and the only one whose defects are silent: a wrong box does
not raise, it frames the camera on empty space and inflates the ratio that
decides whether a file is refused as "a layout exported beside the pack".

The case that motivated the file is `test_a_quantized_box_is_decoded`. Every
model that goes through the shipped pipeline ends with `gltf-transform
quantize`, which stores positions as normalized SHORT; the glTF specification
says an accessor's `min`/`max` are then written in the component's own integer
space, so a reader that transforms them as-is gets a box 32767 times too large.
Measured on the real 6S3P export, the pack's own frame box came out as
+-4919 x +-11529 instead of 0.51 x 0.70 x 1.99.

Boxes are built here in-test rather than loaded from a .glb, so the numbers a
failure prints are the numbers the test wrote.
"""

import io
import json
import struct

import pytest
from PIL import Image

from core.glb import (
    Glb,
    GlbError,
    box_union,
    image_sizes,
    mesh_node_box,
    node_world_matrices,
    read_glb,
    write_glb,
)

# glTF component types, by their numeric code, so the tests below read as the
# specification does rather than as four magic numbers.
BYTE = 5120
UNSIGNED_BYTE = 5121
SHORT = 5122
UNSIGNED_SHORT = 5123
FLOAT = 5126


def _model(
    accessors: list[dict],
    nodes: list[dict],
    roots: list[int] | None = None,
) -> Glb:
    """A container with one mesh per accessor and one node per entry given.

    No BIN chunk: nothing under test reads vertex data. That is the module's
    whole premise -- a box comes from the accessor's declared bounds, never
    from decoding a buffer -- so a test that supplied one would be exercising a
    path that does not exist.
    """
    gltf = {
        "asset": {"version": "2.0"},
        "scenes": [{"nodes": roots if roots is not None else list(range(len(nodes)))}],
        "nodes": nodes,
        "meshes": [
            {"primitives": [{"attributes": {"POSITION": index}}]} for index in range(len(accessors))
        ],
        "accessors": accessors,
    }
    return Glb(gltf=gltf, bin=b"")


def _position(
    component_type: int,
    low: list,
    high: list,
    *,
    normalized: bool = False,
) -> dict:
    accessor = {
        "componentType": component_type,
        "count": 8,
        "type": "VEC3",
        "min": low,
        "max": high,
    }
    if normalized:
        accessor["normalized"] = True
    return accessor


def _box_of(glb: Glb, node_index: int = 0):
    matrices = node_world_matrices(glb.gltf)
    return mesh_node_box(glb, node_index, matrices[node_index])


def _flat(box) -> list[float]:
    """A box as six numbers: `pytest.approx` refuses nested structures."""
    low, high = box
    return [low[0], low[1], low[2], high[0], high[1], high[2]]


def _size(box) -> tuple[float, float, float]:
    low, high = box
    return (high[0] - low[0], high[1] - low[1], high[2] - low[2])


class TestNormalizedBounds:
    """An integer accessor's declared bounds are in integer space, not in metres."""

    def test_a_quantized_box_is_decoded(self):
        """The regression: normalized SHORT +-32767 is a unit cube, not a stadium."""
        glb = _model(
            [_position(SHORT, [-32767, -32767, -32767], [32767, 32767, 32767], normalized=True)],
            [{"mesh": 0}],
        )
        box = _box_of(glb)
        assert box is not None
        assert _flat(box) == pytest.approx([-1.0, -1.0, -1.0, 1.0, 1.0, 1.0])

    def test_the_node_scale_applies_after_decoding(self):
        """Decode, then transform -- in that order, or the scale means nothing.

        0.02 is the order of magnitude a cell node carries in the real export;
        undecoded it would put the box at +-655 instead of +-0.02.
        """
        glb = _model(
            [_position(SHORT, [-32767, -32767, -32767], [32767, 32767, 32767], normalized=True)],
            [{"mesh": 0, "scale": [0.02, 0.02, 0.02]}],
        )
        assert _flat(_box_of(glb)) == pytest.approx([-0.02, -0.02, -0.02, 0.02, 0.02, 0.02])

    def test_an_unsigned_short_uses_the_full_range(self):
        """UNSIGNED_SHORT divides by 65535, not 32767: it has no sign to spend."""
        glb = _model(
            [_position(UNSIGNED_SHORT, [0, 0, 0], [65535, 65535, 65535], normalized=True)],
            [{"mesh": 0}],
        )
        assert _flat(_box_of(glb)) == pytest.approx([0.0, 0.0, 0.0, 1.0, 1.0, 1.0])

    def test_a_signed_byte_clamps_at_minus_one(self):
        """-128/127 is below -1, and the specification clamps rather than wraps."""
        glb = _model(
            [_position(BYTE, [-128, -128, -128], [127, 127, 127], normalized=True)],
            [{"mesh": 0}],
        )
        assert _flat(_box_of(glb)) == pytest.approx([-1.0, -1.0, -1.0, 1.0, 1.0, 1.0])

    def test_an_unsigned_byte_divides_by_255(self):
        glb = _model(
            [_position(UNSIGNED_BYTE, [0, 0, 0], [255, 255, 255], normalized=True)],
            [{"mesh": 0}],
        )
        assert _flat(_box_of(glb)) == pytest.approx([0.0, 0.0, 0.0, 1.0, 1.0, 1.0])

    def test_an_integer_accessor_that_is_not_normalized_is_left_alone(self):
        """Without the flag the integers ARE the coordinates, and 1000 means 1000."""
        glb = _model(
            [_position(SHORT, [-1000, -1000, -1000], [1000, 1000, 1000])],
            [{"mesh": 0}],
        )
        assert _flat(_box_of(glb)) == pytest.approx(
            [-1000.0, -1000.0, -1000.0, 1000.0, 1000.0, 1000.0]
        )

    def test_a_float_accessor_is_left_alone(self):
        glb = _model(
            [_position(FLOAT, [-0.5, -0.25, -0.125], [0.5, 0.25, 0.125])],
            [{"mesh": 0}],
        )
        assert _flat(_box_of(glb)) == pytest.approx([-0.5, -0.25, -0.125, 0.5, 0.25, 0.125])

    def test_normalized_on_a_float_accessor_is_ignored(self):
        """The specification forbids the combination.

        A file that writes it anyway is read literally rather than divided by a
        number float has no business having. Refusing here would turn a
        validator's nit into a director who cannot upload a working model.
        """
        glb = _model(
            [_position(FLOAT, [-2.0, -2.0, -2.0], [2.0, 2.0, 2.0], normalized=True)],
            [{"mesh": 0}],
        )
        assert _flat(_box_of(glb)) == pytest.approx([-2.0, -2.0, -2.0, 2.0, 2.0, 2.0])


class TestTheLayoutRatio:
    """The measurement refusal 11 stands on: scene size against cells size."""

    def test_mixed_encodings_measure_the_same_world(self):
        """A quantized part and a plain-float part of one size must measure alike.

        This is the refusal's failure mode made concrete. Undecoded, the
        quantized half of a file is 32767 times the size of the other half, and
        an ordinary pack is refused for a cause that is not real.
        """
        glb = _model(
            [
                _position(SHORT, [-32767, -32767, -32767], [32767, 32767, 32767], normalized=True),
                _position(FLOAT, [-1.0, -1.0, -1.0], [1.0, 1.0, 1.0]),
            ],
            [{"mesh": 0}, {"mesh": 1}],
        )
        matrices = node_world_matrices(glb.gltf)
        quantized = mesh_node_box(glb, 0, matrices[0])
        plain = mesh_node_box(glb, 1, matrices[1])
        assert _flat(quantized) == pytest.approx(_flat(plain))

        scene = box_union([quantized, plain])
        assert max(_size(scene)) / max(_size(quantized)) == pytest.approx(1.0)


class TestTheTransformedCorners:
    """A rotated box is framed by its corners, and never smaller than its content."""

    def test_a_rotation_widens_the_box_it_does_not_shrink_it(self):
        """45 degrees about Z: a 2-unit square's box grows to 2*sqrt(2) on both axes.

        Taking the transformed box instead of the box of transformed corners
        would keep 2.0 here, and clip the model as soon as the pack turns.
        """
        half = 2**0.5 / 2
        glb = _model(
            [_position(FLOAT, [-1.0, -1.0, 0.0], [1.0, 1.0, 0.0])],
            # Column-major, the layout glTF uses: a Z rotation of 45 degrees.
            [
                {
                    "mesh": 0,
                    "matrix": [
                        half,
                        half,
                        0.0,
                        0.0,
                        -half,
                        half,
                        0.0,
                        0.0,
                        0.0,
                        0.0,
                        1.0,
                        0.0,
                        0.0,
                        0.0,
                        0.0,
                        1.0,
                    ],
                }
            ],
        )
        width, height, depth = _size(_box_of(glb))
        assert width == pytest.approx(2 * 2**0.5)
        assert height == pytest.approx(2 * 2**0.5)
        assert depth == pytest.approx(0.0)

    def test_a_parent_transform_reaches_the_child(self):
        """A world matrix is the path that reaches the node, not the node's own."""
        glb = _model(
            [_position(SHORT, [-32767, 0, 0], [32767, 0, 0], normalized=True)],
            [
                {"children": [1], "translation": [10.0, 0.0, 0.0]},
                {"mesh": 0, "scale": [3.0, 1.0, 1.0]},
            ],
            roots=[0],
        )
        matrices = node_world_matrices(glb.gltf)
        assert _flat(mesh_node_box(glb, 1, matrices[1])) == pytest.approx(
            [7.0, 0.0, 0.0, 13.0, 0.0, 0.0]
        )


class TestBoundsThatAreNotThere:
    """A file outside the spec leaves the node unmeasured; it never crashes."""

    def test_a_missing_min_leaves_the_node_unmeasured(self):
        accessor = _position(FLOAT, [0.0, 0.0, 0.0], [1.0, 1.0, 1.0])
        del accessor["min"]
        glb = _model([accessor], [{"mesh": 0}])
        assert _box_of(glb) is None

    def test_a_two_component_min_leaves_the_node_unmeasured(self):
        glb = _model([_position(FLOAT, [0.0, 0.0], [1.0, 1.0])], [{"mesh": 0}])
        assert _box_of(glb) is None

    def test_a_node_without_a_mesh_has_no_box(self):
        glb = _model([], [{"name": "empty"}])
        assert _box_of(glb) is None

    def test_a_non_numeric_bound_is_refused_not_returned(self):
        glb = _model([_position(FLOAT, ["x", 0.0, 0.0], [1.0, 1.0, 1.0])], [{"mesh": 0}])
        with pytest.raises(GlbError):
            _box_of(glb)


class TestTheContainer:
    """Re-emitting a container must not change what reading it back gives."""

    def test_a_round_trip_preserves_the_json(self):
        glb = _model(
            [_position(SHORT, [-32767, -32767, -32767], [32767, 32767, 32767], normalized=True)],
            [{"mesh": 0, "name": "Cell_21700 _Sams_50S_1"}],
        )
        again = read_glb(write_glb(glb))
        assert again.gltf == glb.gltf
        assert _flat(_box_of(again)) == pytest.approx(_flat(_box_of(glb)))

    def test_a_truncated_container_is_refused(self):
        raw = write_glb(_model([], [{"name": "empty"}]))
        with pytest.raises(GlbError):
            read_glb(raw[:8])

    def test_a_file_that_is_not_glb_is_refused(self):
        with pytest.raises(GlbError):
            read_glb(b'{"asset": {"version": "2.0"}}')

    def test_a_json_chunk_that_is_not_json_is_refused(self):
        payload = b"not json at all "
        raw = struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(payload))
        raw += struct.pack("<II", len(payload), 0x4E4F534A) + payload
        with pytest.raises(GlbError):
            read_glb(raw)

    def test_a_cyclic_node_tree_terminates(self):
        """A malformed file must not hang a worker: the visited set is the guard."""
        gltf = {
            "asset": {"version": "2.0"},
            "scenes": [{"nodes": [0]}],
            "nodes": [{"children": [1]}, {"children": [0]}],
        }
        matrices = node_world_matrices(gltf)
        assert set(matrices) == {0, 1}

    def test_the_json_chunk_stays_valid_after_padding(self):
        """The spec pads the JSON chunk with spaces, so a reader may concatenate it."""
        glb = _model([_position(FLOAT, [0.0, 0.0, 0.0], [1.0, 1.0, 1.0])], [{"mesh": 0}])
        raw = write_glb(glb)
        length = struct.unpack_from("<I", raw, 12)[0]
        chunk = raw[20 : 20 + length]
        assert length % 4 == 0
        assert json.loads(chunk.decode("utf-8")) == glb.gltf


def _textured(texture: bytes, mime: str | None) -> Glb:
    """A container whose only content is one texture embedded in its BIN chunk.

    The same three entries the catalog-media tests write for a PNG texture:
    an image pointing at a bufferView that spans the whole blob.
    """
    image: dict = {"bufferView": 0}
    if mime is not None:
        image["mimeType"] = mime
    gltf = {
        "asset": {"version": "2.0"},
        "images": [image],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(texture)}],
        "buffers": [{"byteLength": len(texture)}],
    }
    return Glb(gltf=gltf, bin=texture)


def _encoded(pillow_format: str, side: int = 8) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (side, side), (128, 128, 128)).save(buffer, format=pillow_format)
    return buffer.getvalue()


class TestTextureHeaders:
    """Only the formats glTF allows are measured; every other decoder is refused.

    A TIFF or GIF texture is valid bytes to Pillow, but its decoders carry
    open advisories on the pinned Pillow (core/image_formats.py), so it must be
    refused as "not an image" before they run.
    """

    @pytest.mark.parametrize(
        ("pillow_format", "mime"),
        [("PNG", "image/png"), ("JPEG", "image/jpeg"), ("WEBP", "image/webp")],
    )
    def test_the_three_gltf_formats_are_measured(self, pillow_format, mime):
        assert image_sizes(_textured(_encoded(pillow_format, 16), mime)) == [(mime, 16, 16)]

    def test_an_undeclared_mime_falls_back_to_pillows_verdict(self):
        assert image_sizes(_textured(_encoded("WEBP"), None)) == [("image/webp", 8, 8)]

    @pytest.mark.parametrize("pillow_format", ["TIFF", "GIF"])
    def test_a_texture_in_another_format_is_not_an_image(self, pillow_format):
        texture = _encoded(pillow_format)
        with pytest.raises(GlbError, match=r"image 0 is \d+ bytes that are not an image"):
            image_sizes(_textured(texture, "image/png"))
