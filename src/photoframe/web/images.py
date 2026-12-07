"""Serve provider renditions without exposing embedded photo location."""

from io import BytesIO

from PIL import Image

from ..image_processing import ImageProcessingError, decode_image


def public_rendition(content: bytes) -> tuple[bytes, str]:
    """Re-encode pixels so provider metadata and trailing bytes cannot leave the proxy."""
    try:
        with Image.open(BytesIO(content)) as image:
            image_format = image.format if image.format in {"PNG", "WEBP"} else "JPEG"
        with decode_image(content) as decoded:
            output = BytesIO()
            decoded.info.clear()
            decoded.save(output, format=image_format, quality=90)
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise ImageProcessingError("Photo rendition is unavailable") from exc
    return output.getvalue(), f"image/{image_format.lower()}"
