"""The image formats Pillow may decode when the bytes came from a client.

Exactly three, 21.10.2026: JPEG, PNG and WebP. Every `Image.open` on bytes a
person sent us — a worker's photograph, a catalogue photo or snapshot, a
texture embedded in an uploaded GLB — passes this tuple as `formats=`, and
Pillow then tries only those plugins and raises `UnidentifiedImageError` for
anything else, before any other decoder sees a byte.

Why a whitelist rather than "whatever Pillow can read": Pillow 12.3.0 carried
eight open advisories in its TIFF, GIF, PDF and morphology code, fixed only in
13.0.0, which `rembg` (the background cut-out in `services/photo_service.py`)
refused until 2.0.86 (pillow is on 13.0.0 since 22.10.2026). While CI's
pip-audit ignored those ids, this tuple is what made ignoring them honest, and
it stays: the decoders a request never needs are never reached from one. It is also simply
what the plant accepts — the photo refusal has always named these three:
«Підійде JPEG, PNG або WebP»
— and glTF allows image/png, image/jpeg and (via EXT_texture_webp) image/webp.

iPhone JPEGs that carry MP-extension data (a depth map, a second frame) still
open: the JPEG plugin is registered as
`Image.register_open(JpegImageFile.format, jpeg_factory, _accept)`, and
`jpeg_factory` itself adopts such a file into an `MpoImageFile` — so "MPO" is
not needed in the tuple (read in Pillow 12.3.0's JpegImagePlugin.py and checked
on a two-frame MPO, 21.10.2026). HEIC was never supported (no pillow-heif) and
still is not.
"""

from typing import Final

CLIENT_IMAGE_FORMATS: Final[tuple[str, ...]] = ("JPEG", "PNG", "WEBP")
