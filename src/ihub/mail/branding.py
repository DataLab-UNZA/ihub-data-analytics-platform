"""The branded HTML version of the sign-in code email.

The look follows the IDA website: Inter (with system fonts as fallback, so nothing is
downloaded), black ink on white, a thin colour spectrum along the top, and the research
blue for the small label. The page is built for speed: one small table, styles written
inline, no web fonts, no remote images and no scripts. The two logos (IDA and Infratel,
about 5 KB together) travel inside the message as inline attachments, so they show
without the reader allowing remote images.

As every iHub email (ADR-031), it contains no link other than the site's own address and
says that iHub never asks for a code.
"""

from __future__ import annotations

from email.message import EmailMessage
from html import escape
from importlib.resources import files

IDA_LOGO_CID = "ida-logo@ihub"
INFRATEL_LOGO_CID = "infratel-logo@ihub"

_FONT = "Inter,-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
_INK = "#0a0a0a"
_MUTED = "#5c5c5c"
_RULE = "#e6e6e6"
_ACCENT = "#257de0"
_SPECTRUM = "linear-gradient(90deg,#257de0,#00a888,#c98500,#6a4ce2,#d6457f)"


def _logo(name: str) -> bytes:
    """The bytes of a logo shipped with the package."""
    return files("ihub.mail").joinpath("assets", name).read_bytes()


def sign_in_code_html(code: str, valid_minutes: int) -> str:
    """The HTML body of the sign-in code email."""
    code_text = escape(code)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light only"><title>Your iHub sign-in code</title></head>
<body style="margin:0;padding:0;background:#fafafa;">
<div style="display:none;max-height:0;overflow:hidden;">Your IDA sign-in code. It expires in \
{valid_minutes} minutes.</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" \
style="background:#fafafa;font-family:{_FONT};color:{_INK};">
<tr><td align="center" style="padding:32px 16px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" \
style="max-width:560px;background:#ffffff;border:1px solid {_RULE};">
<tr><td height="3" style="height:3px;line-height:3px;font-size:0;background:{_ACCENT};\
background-image:{_SPECTRUM};">&nbsp;</td></tr>
<tr><td align="center" style="padding:32px 32px 8px;">
<img src="cid:{IDA_LOGO_CID}" width="160" height="35" alt="IDA, iHub Dynamic Analytics" \
style="display:inline-block;vertical-align:middle;border:0;">
<span style="display:inline-block;width:1px;height:32px;margin:0 18px;background:{_RULE};\
vertical-align:middle;"></span>
<img src="cid:{INFRATEL_LOGO_CID}" width="74" height="45" alt="Infratel" \
style="display:inline-block;vertical-align:middle;border:0;">
</td></tr>
<tr><td align="center" style="padding:28px 32px 0;font-size:12px;letter-spacing:0.2em;\
text-transform:uppercase;color:{_ACCENT};">Sign-in code</td></tr>
<tr><td align="center" style="padding:12px 32px 0;font-size:30px;line-height:1.1;\
letter-spacing:-0.03em;color:{_INK};"><span style="font-weight:300;">Confirm it is you,</span><br>\
<strong style="font-weight:700;">then sign in.</strong></td></tr>
<tr><td align="center" style="padding:18px 40px 0;font-size:15px;line-height:1.6;\
color:{_MUTED};">Enter this code on the IDA sign-in page. It expires in {valid_minutes} minutes \
and can be used once.</td></tr>
<tr><td style="padding:28px 32px 0;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" \
style="border:1px solid {_RULE};border-top:3px solid {_INK};">
<tr><td align="center" style="padding:22px 12px 22px 24px;font-size:36px;font-weight:700;\
letter-spacing:0.32em;color:{_INK};font-variant-numeric:tabular-nums;">{code_text}</td></tr>
</table></td></tr>
<tr><td align="center" style="padding:24px 40px 0;font-size:13px;line-height:1.6;\
color:{_MUTED};">If you did not try to sign in, you can ignore this email.<br>\
<strong style="color:{_INK};font-weight:600;">iHub never asks for your code by phone, email or \
message.</strong></td></tr>
<tr><td style="padding:28px 32px 0;"><div style="height:1px;background:{_RULE};"></div></td></tr>
<tr><td align="center" style="padding:16px 32px 28px;font-size:11px;letter-spacing:0.14em;\
text-transform:uppercase;color:#8a8a8a;">IDA · iHub Dynamic Analytics · University of Zambia \
· Infratel</td></tr>
</table></td></tr></table></body></html>
"""


def add_sign_in_html(message: EmailMessage, code: str, valid_minutes: int) -> None:
    """Add the branded HTML alternative, with both logos inline, to a plain-text message."""
    message.add_alternative(sign_in_code_html(code, valid_minutes), subtype="html")
    html_part = message.get_body(preferencelist=("html",))
    if html_part is None:  # pragma: no cover - add_alternative always adds it
        return
    for name, cid in (("ida.png", IDA_LOGO_CID), ("infratel.png", INFRATEL_LOGO_CID)):
        html_part.add_related(
            _logo(name), maintype="image", subtype="png", cid=f"<{cid}>", filename=name
        )
