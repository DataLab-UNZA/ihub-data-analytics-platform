"""Time-based one-time passwords (RFC 6238) for the second sign-in step (ADR-031).

Pure functions on the standard library: HMAC-SHA1 over a 30-second counter, six digits,
the same as Google Authenticator, Microsoft Authenticator and every other authenticator
app. SHA-1 is what those apps implement; inside HMAC it has no known weakness.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import secrets
import struct
from datetime import datetime
from urllib.parse import quote, urlencode

import segno

DIGITS = 6
STEP_SECONDS = 30
SECRET_BYTES = 20
"""160 bits, the length RFC 4226 recommends."""
ISSUER = "iHub Analytics"


def new_secret() -> bytes:
    """A fresh random TOTP secret."""
    return secrets.token_bytes(SECRET_BYTES)


def to_base32(secret: bytes) -> str:
    """The secret as people type it into an authenticator app (no padding)."""
    return base64.b32encode(secret).decode("ascii").rstrip("=")


def counter_at(when: datetime) -> int:
    """The 30-second time step that ``when`` falls in."""
    return int(when.timestamp()) // STEP_SECONDS


def code_for(secret: bytes, counter: int) -> str:
    """The six-digit code for one time step (RFC 4226 dynamic truncation)."""
    digest = hmac.new(secret, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**DIGITS).zfill(DIGITS)


def matching_counter(secret: bytes, code: str, now: datetime, *, after: int) -> int | None:
    """The time step whose code is ``code``, allowing one step either side of now.

    Steps at or before ``after`` (the last one used) never match, so a code cannot be
    used twice. Returns None when nothing matches.
    """
    if len(code) != DIGITS or not code.isdigit():
        return None
    current = counter_at(now)
    for counter in (current - 1, current, current + 1):
        if counter > after and hmac.compare_digest(code_for(secret, counter), code):
            return counter
    return None


def provisioning_uri(secret: bytes, account: str) -> str:
    """The ``otpauth://`` address an authenticator app reads from the QR code."""
    label = quote(f"{ISSUER}:{account}", safe="")
    query = urlencode(
        {
            "secret": to_base32(secret),
            "issuer": ISSUER,
            "algorithm": "SHA1",
            "digits": DIGITS,
            "period": STEP_SECONDS,
        }
    )
    return f"otpauth://totp/{label}?{query}"


def qr_svg(uri: str) -> str:
    """The address as an SVG QR code (served as an image, never inserted as HTML)."""
    buffer = io.BytesIO()
    segno.make(uri, error="m").save(
        buffer, kind="svg", scale=5, border=2, xmldecl=False, svgns=True, nl=False
    )
    return buffer.getvalue().decode("utf-8")
