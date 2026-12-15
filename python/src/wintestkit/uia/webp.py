"""Lossless WebP encoding for screenshots and replay frames."""

from io import BytesIO

from PIL import Image


def encode_webp(width: int, height: int, rgb: bytes, alpha: bytes | None = None) -> bytes:
    """Encode RGB pixels without resizing or changing their values.

    ``alpha`` (one byte per pixel) makes the image transparent where it is 0.
    """
    if width <= 0 or height <= 0:
        raise ValueError("WebP dimensions must be positive")
    if len(rgb) != width * height * 3:
        raise ValueError(f"expected {width * height * 3} bytes of RGB data, got {len(rgb)}")
    if alpha is not None and len(alpha) != width * height:
        raise ValueError(f"expected {width * height} bytes of alpha, got {len(alpha)}")
    with Image.frombytes("RGB", (width, height), rgb) as image, BytesIO() as output:
        if alpha is None:
            image.save(output, format="WEBP", lossless=True, method=1)
        else:
            with Image.frombytes("L", (width, height), alpha) as mask:
                image.putalpha(mask)
            image.save(output, format="WEBP", lossless=True, method=1)
        return output.getvalue()
