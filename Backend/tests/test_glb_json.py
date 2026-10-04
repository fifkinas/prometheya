"""`read_glb_json`: the JSON chunk of an upload on disk, the BIN chunk never read («Р-25»).

The big door hands this reader a file of up to 500 MB, so what is pinned is
what it reads as much as what it returns: twelve bytes of header, eight of
chunk header, the JSON — and nothing of the binary, even when the binary is
garbage that `read_glb` would refuse.
"""

import io
import json
import struct

import pytest

from core.glb import (
    CHUNK_BIN,
    CHUNK_JSON,
    GLB_MAGIC,
    GlbError,
    GlbJsonTooLargeError,
    read_glb,
    read_glb_json,
)

GLTF = {"asset": {"version": "2.0"}, "nodes": [{"name": "Пакет 6S3P"}], "scene": 0}


def _padded(payload: bytes, filler: bytes) -> bytes:
    return payload + filler * ((4 - len(payload) % 4) % 4)


def _glb(gltf: dict, *, binary: bytes | None = None, bin_header: bytes | None = None) -> bytes:
    body = _padded(json.dumps(gltf, ensure_ascii=False).encode("utf-8"), b" ")
    chunks = struct.pack("<II", len(body), CHUNK_JSON) + body
    if binary is not None:
        payload = _padded(binary, b"\0")
        chunks += (bin_header or struct.pack("<II", len(payload), CHUNK_BIN)) + payload
    return struct.pack("<III", GLB_MAGIC, 2, 12 + len(chunks)) + chunks


class CountingFile(io.BytesIO):
    """A file that remembers how many bytes were read out of it."""

    def __init__(self, raw: bytes) -> None:
        super().__init__(raw)
        self.bytes_read = 0

    def read(self, size: int | None = -1) -> bytes:
        chunk = super().read(size)
        self.bytes_read += len(chunk)
        return chunk


def _json_length(raw: bytes) -> int:
    return struct.unpack_from("<I", raw, 12)[0]


def test_the_json_is_returned_and_the_binary_is_never_read():
    raw = _glb(GLTF, binary=b"\x01" * 4096)
    handle = CountingFile(raw)

    assert read_glb_json(handle, max_json_bytes=1024) == GLTF
    assert handle.bytes_read == 20 + _json_length(raw)


def test_a_binary_read_glb_refuses_does_not_stop_the_json():
    """A BIN chunk header that claims past the end: the whole-file reader refuses it."""
    bogus = struct.pack("<II", 1 << 30, CHUNK_BIN)
    raw = _glb(GLTF, binary=b"\x02" * 64, bin_header=bogus)
    with pytest.raises(GlbError):
        read_glb(raw)

    assert read_glb_json(io.BytesIO(raw), max_json_bytes=1024) == GLTF


def test_a_json_chunk_past_the_cap_is_refused_before_it_is_read():
    raw = _glb(GLTF)
    handle = CountingFile(raw)

    with pytest.raises(GlbJsonTooLargeError) as refused:
        read_glb_json(handle, max_json_bytes=16)

    assert refused.value.declared == _json_length(raw)
    assert refused.value.limit == 16
    assert handle.bytes_read == 20


def test_a_truncated_upload_is_not_a_glb():
    raw = _glb(GLTF, binary=b"\x03" * 256)

    with pytest.raises(GlbError, match="declares"):
        read_glb_json(io.BytesIO(raw[:-8]), max_json_bytes=1024)


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"glTF",
        b"this is a text file and not a model at all",
        struct.pack("<III", GLB_MAGIC, 1, 12),
        struct.pack("<III", GLB_MAGIC, 2, 12),
    ],
    ids=["empty", "short", "text", "version-1", "no-chunks"],
)
def test_what_is_not_a_glb_v2_is_refused(raw):
    with pytest.raises(GlbError):
        read_glb_json(io.BytesIO(raw), max_json_bytes=1024)


def test_a_file_that_opens_with_the_binary_chunk_is_refused():
    payload = b"\0" * 8
    chunks = struct.pack("<II", len(payload), CHUNK_BIN) + payload
    raw = struct.pack("<III", GLB_MAGIC, 2, 12 + len(chunks)) + chunks

    with pytest.raises(GlbError, match="must open with JSON"):
        read_glb_json(io.BytesIO(raw), max_json_bytes=1024)


def test_a_json_chunk_longer_than_the_file_is_refused():
    body = b'{"asset":{"version":"2.0"}}\x20'
    raw = struct.pack("<III", GLB_MAGIC, 2, 20 + len(body)) + struct.pack(
        "<II", len(body) + 64, CHUNK_JSON
    )
    raw += body

    with pytest.raises(GlbError, match="claims"):
        read_glb_json(io.BytesIO(raw), max_json_bytes=1024)
