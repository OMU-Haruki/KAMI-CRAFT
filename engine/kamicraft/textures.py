"""Saving texture pictures for the PDF and the website without spoiling them."""

from __future__ import annotations

import io

from PIL import Image

FLAT_COLOURS = 16384  # a picture with fewer distinct colours is flat art, not a photo


def is_flat_art(img: Image.Image) -> bool:
    """Drawings, labels and plain colours: few distinct colours. JPEG rings around every sharp edge
    of such pictures (the 'noise' around text and outlines), so they are kept lossless."""
    small = img.convert("RGB")
    small.thumbnail((256, 256), Image.NEAREST)  # nearest: keep real colours, do not blend new ones
    return small.getcolors(maxcolors=FLAT_COLOURS) is not None


def encode_texture(img: Image.Image, max_px: int | None = None, quality: int = 92) -> tuple[bytes, str]:
    """(bytes, mime type) of the picture: PNG for flat art, high quality JPEG for photographs."""
    im = img.convert("RGB")
    if max_px and max(im.size) > max_px:
        im = im.copy()
        im.thumbnail((max_px, max_px), Image.LANCZOS)
    buf = io.BytesIO()
    if is_flat_art(im):
        im.save(buf, "PNG", optimize=True)
        return buf.getvalue(), "image/png"
    im.save(buf, "JPEG", quality=quality, subsampling=0)  # no colour smearing between pixels
    return buf.getvalue(), "image/jpeg"
