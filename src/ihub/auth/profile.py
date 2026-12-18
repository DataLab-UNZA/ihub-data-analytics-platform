"""Rules for what users may put in their own profile: name, phone and photo.

The photo's type is read from its first bytes, never from the browser's label, so a file
that only claims to be an image is refused. A photo is never kept as uploaded (ADR-033): it is
decoded and drawn again as a small WebP image, which keeps only the pixels. Metadata (EXIF,
XMP, colour profiles, comments), extra frames and anything appended to the file, such as a
script hidden in a polyglot file, are left behind. An image with more pixels than
:data:`MAX_AVATAR_PIXELS` is refused before it is decoded, so a small file that would expand
to gigabytes in memory (a decompression bomb) costs nothing.
"""

from __future__ import annotations

import io
import re
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError

from ihub.auth.errors import InvalidRequestError

MAX_NAME_LENGTH = 100
MIN_PHONE_DIGITS = 7
MAX_PHONE_DIGITS = 15
MAX_AVATAR_BYTES = 2 * 1024 * 1024
#: The most pixels an uploaded photo may have (a 48-megapixel phone photo fits).
MAX_AVATAR_PIXELS = 50_000_000
#: Photos are stored at most this many pixels wide and high.
AVATAR_SIZE = 512
AVATAR_TYPE = "image/webp"
_WEBP_QUALITY = 85
_RIFF_HEADER = 12  # "RIFF", the length, "WEBP"
_FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}
_PHONE_CHARS = re.compile(r"^\+?[0-9 ()\-]+$")
_UNREADABLE = "The photo could not be read. Try another PNG, JPEG or WebP image."


def clean_name(value: str | None) -> str | None:
    """Trimmed display name, or None for empty."""
    if value is None:
        return None
    name = " ".join(value.split())
    if len(name) > MAX_NAME_LENGTH:
        raise InvalidRequestError(
            f"Your name can have at most {MAX_NAME_LENGTH} characters.", reason="name_too_long"
        )
    return name or None


def clean_phone(value: str | None) -> str | None:
    """A phone number with 7 to 15 digits (international format allowed), or None for empty."""
    if value is None:
        return None
    phone = " ".join(value.split())
    if not phone:
        return None
    digits = sum(char.isdigit() for char in phone)
    if not _PHONE_CHARS.match(phone) or not MIN_PHONE_DIGITS <= digits <= MAX_PHONE_DIGITS:
        raise InvalidRequestError(
            "Enter a phone number with 7 to 15 digits, for example +260 97 123 4567.",
            reason="bad_phone",
        )
    return phone


def image_type(data: bytes) -> str:
    """The media type of a PNG, JPEG or WebP image; InvalidRequestError for anything else."""
    if len(data) > MAX_AVATAR_BYTES:
        raise InvalidRequestError("The photo must be 2 MB or smaller.", reason="photo_too_large")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= _RIFF_HEADER and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    raise InvalidRequestError("Upload a PNG, JPEG or WebP image.", reason="photo_type")


def reencode_avatar(data: bytes) -> bytes:
    """``data`` drawn again as a WebP image of at most 512 x 512 pixels, with nothing else kept.

    Raises :class:`InvalidRequestError` for a file that is too large, not a PNG, JPEG or WebP
    image, has too many pixels, or cannot be decoded.
    """
    expected = _FORMATS[image_type(data)]
    try:
        with warnings.catch_warnings():
            # Pillow only warns between its own limit and twice that; refuse those too.
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data), formats=[expected]) as image:
                width, height = image.size  # read from the header: nothing is decoded yet
                if width * height > MAX_AVATAR_PIXELS:
                    raise _too_many_pixels()
                image.draft("RGB", (AVATAR_SIZE, AVATAR_SIZE))  # JPEG decodes at a smaller scale
                drawn = _redrawn(image)
    except InvalidRequestError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise _too_many_pixels() from None
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
        raise InvalidRequestError(_UNREADABLE, reason="photo_unreadable") from None
    out = io.BytesIO()
    drawn.save(out, format="WEBP", quality=_WEBP_QUALITY, method=4)
    return out.getvalue()


def _redrawn(image: Image.Image) -> Image.Image:
    """The first frame, upright, scaled down, as fresh RGB or RGBA pixels with no metadata."""
    upright = ImageOps.exif_transpose(image)  # the turn the camera recorded, before EXIF goes
    mode = "RGBA" if "A" in upright.getbands() or "transparency" in upright.info else "RGB"
    pixels = upright.convert(mode)
    pixels.thumbnail((AVATAR_SIZE, AVATAR_SIZE))
    clean = Image.new(mode, pixels.size)
    clean.paste(pixels)
    return clean


def _too_many_pixels() -> InvalidRequestError:
    return InvalidRequestError(
        "The photo has too many pixels. Use a smaller image.", reason="photo_too_large"
    )
