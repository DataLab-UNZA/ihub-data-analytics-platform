"""The branded HTML versions of iHub's emails: one layout for all of them.

Every email (the sign-in code, the lockout notice and the account notices) shares one page:
the IDA and Infratel logos at the top, a two-part heading, the message, the
standard warning and the footer. Only the message differs, so a change to the look is made
once, here (Open/Closed: a new email supplies its content and reuses the page).

The look follows the IDA website: Inter (with system fonts as fallback, so nothing is
downloaded) and black ink on white. There is no colour band along the top and no small
label above the heading. The page is built for speed: one small table, styles written
inline, no web fonts, no remote images and no scripts. The two logos (about 5 KB together)
travel inside the message as inline attachments, so they show without the reader allowing
remote images.

As every iHub email (ADR-031), it contains no link, names no address but the site's own,
and says that iHub never asks for a code.
"""

from __future__ import annotations

from collections.abc import Sequence
from email.message import EmailMessage
from html import escape
from importlib.resources import files

IDA_LOGO_CID = "ida-logo@ihub"
INFRATEL_LOGO_CID = "infratel-logo@ihub"

_FONT = "Inter,-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
_INK = "#0a0a0a"
_MUTED = "#5c5c5c"
_RULE = "#e6e6e6"
_NEVER_ASKS = "iHub never asks for your password or a code by phone, email or message."


def _logo(name: str) -> bytes:
    """The bytes of a logo shipped with the package."""
    return files("ihub.mail").joinpath("assets", name).read_bytes()


def email_header() -> str:
    """The row of logos every iHub email starts with."""
    return f"""<tr><td align="center" style="padding:32px 32px 8px;">
<img src="cid:{IDA_LOGO_CID}" width="160" height="35" alt="IDA, iHub Dynamic Analytics" \
style="display:inline-block;vertical-align:middle;border:0;">
<span style="display:inline-block;width:1px;height:32px;margin:0 18px;background:{_RULE};\
vertical-align:middle;"></span>
<img src="cid:{INFRATEL_LOGO_CID}" width="74" height="45" alt="Infratel" \
style="display:inline-block;vertical-align:middle;border:0;">
</td></tr>"""


def _page(
    *, title: str, preheader: str, heading: tuple[str, str], content: str, warning: str
) -> str:
    """The shared page around one email's content. Every argument but ``content`` is text."""
    light, bold = (escape(part) for part in heading)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light only"><title>{escape(title)}</title></head>
<body style="margin:0;padding:0;background:#fafafa;">
<div style="display:none;max-height:0;overflow:hidden;">{escape(preheader)}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" \
style="background:#fafafa;font-family:{_FONT};color:{_INK};">
<tr><td align="center" style="padding:32px 16px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" \
style="max-width:560px;background:#ffffff;border:1px solid {_RULE};">
{email_header()}
<tr><td align="center" style="padding:28px 32px 0;font-size:30px;line-height:1.1;\
letter-spacing:-0.03em;color:{_INK};"><span style="font-weight:300;">{light}</span><br>\
<strong style="font-weight:700;">{bold}</strong></td></tr>
{content}
<tr><td align="center" style="padding:24px 40px 0;font-size:13px;line-height:1.6;\
color:{_MUTED};">{warning}</td></tr>
<tr><td style="padding:28px 32px 0;"><div style="height:1px;background:{_RULE};"></div></td></tr>
<tr><td align="center" style="padding:16px 32px 28px;font-size:11px;letter-spacing:0.14em;\
text-transform:uppercase;color:#8a8a8a;">IDA · iHub Dynamic Analytics · University of Zambia \
· Infratel</td></tr>
</table></td></tr></table></body></html>
"""


def _paragraph(text: str) -> str:
    return f"""<tr><td align="center" style="padding:18px 40px 0;font-size:15px;line-height:1.6;\
color:{_MUTED};">{escape(text)}</td></tr>"""


def _strong(text: str) -> str:
    return f'<strong style="color:{_INK};font-weight:600;">{escape(text)}</strong>'


def sign_in_code_html(code: str, valid_minutes: int) -> str:
    """The HTML body of the sign-in code email."""
    code_box = f"""<tr><td style="padding:28px 32px 0;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" \
style="border:1px solid {_RULE};border-top:3px solid {_INK};">
<tr><td align="center" style="padding:22px 12px 22px 24px;font-size:36px;font-weight:700;\
letter-spacing:0.32em;color:{_INK};font-variant-numeric:tabular-nums;">{escape(code)}</td></tr>
</table></td></tr>"""
    return _page(
        title="Your iHub sign-in code",
        preheader=f"Your IDA sign-in code. It expires in {valid_minutes} minutes.",
        heading=("Confirm it is you,", "then sign in."),
        content=_paragraph(
            f"Enter this code on the IDA sign-in page. It expires in {valid_minutes} minutes "
            "and can be used once."
        )
        + code_box,
        warning="If you did not try to sign in, you can ignore this email.<br>"
        + _strong("iHub never asks for your code by phone, email or message."),
    )


def notice_html(*, heading: tuple[str, str], paragraphs: Sequence[str], site: str | None) -> str:
    """The HTML body of an account notice: its paragraphs, then the account page's address.

    The address is shown as text, never as a link, and only the site's own is ever named.
    """
    content = "".join(_paragraph(text) for text in paragraphs)
    if site:
        content += _paragraph(f"Your account: {site.rstrip('/')}/account")
    return _page(
        title=" ".join(heading),
        preheader=paragraphs[0] if paragraphs else " ".join(heading),
        heading=heading,
        content=content,
        warning=_strong(_NEVER_ASKS),
    )


def add_branded_html(message: EmailMessage, html: str) -> None:
    """Add ``html`` as the alternative to a plain-text message, with both logos inline."""
    message.add_alternative(html, subtype="html")
    html_part = message.get_body(preferencelist=("html",))
    if html_part is None:  # pragma: no cover - add_alternative always adds it
        return
    for name, cid in (("ida.png", IDA_LOGO_CID), ("infratel.png", INFRATEL_LOGO_CID)):
        html_part.add_related(
            _logo(name), maintype="image", subtype="png", cid=f"<{cid}>", filename=name
        )


def add_sign_in_html(message: EmailMessage, code: str, valid_minutes: int) -> None:
    """Add the branded HTML version of the sign-in code email to its plain-text message."""
    add_branded_html(message, sign_in_code_html(code, valid_minutes))
