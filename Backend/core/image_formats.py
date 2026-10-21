"""The image formats Pillow may decode when the bytes came from a client.

Exactly three, 21.10.2026: JPEG, PNG and WebP. Every `Image.open` on bytes a
person sent us — a worker's photograph, a catalogue photo or snapshot, a
texture embedded in an uploaded GLB — passes this tuple as `formats=`, and
Pillow then tries only those plugins and raises `UnidentifiedImageError` for
anything else, before any other decoder sees a byte.

Why a whitelist rather than "whatever Pillow can read": Pillow 12.3.0 carries
eight open advisories in its TIFF, GIF, PDF and morphology code, and the only
release that fixes them (13.0.0) is refused by the resolver because `rembg`
(the background cut-out in `services/photo_service.py`) pins `pillow<13`. CI's
pip-audit ignores those ids, and this tuple is what makes ignoring them honest:
the vulnerable decoders are never reached from a request. It is also simply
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
