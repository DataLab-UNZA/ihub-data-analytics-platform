"""The branded HTML sign-in code email: logos inline, no links, small and safe."""

from email.message import EmailMessage

from ihub.auth.email_codes import sign_in_message
from ihub.mail.branding import IDA_LOGO_CID, INFRATEL_LOGO_CID, sign_in_code_html


def _message() -> EmailMessage:
    return sign_in_message("a@unza.ac.zm", "ihub@unza.ac.zm", "482913", 10)


def test_the_email_has_plain_text_first_and_html_as_the_alternative() -> None:
    message = _message()
    assert message.get_content_type() == "multipart/alternative"
    plain = message.get_body(preferencelist=("plain",))
    html = message.get_body(preferencelist=("html",))
    assert plain is not None
    assert html is not None
    assert "482913" in plain.get_content()
    body = html.get_content()
    assert "482913" in body
    assert "10 minutes" in body
    assert "iHub never asks for your code by phone, email or" in body


def test_both_logos_travel_inside_the_message() -> None:
    message = _message()
    images = {
        part["Content-ID"]: part
        for part in message.walk()
        if part.get_content_type() == "image/png"
    }
    assert set(images) == {f"<{IDA_LOGO_CID}>", f"<{INFRATEL_LOGO_CID}>"}
    html = message.get_body(preferencelist=("html",))
    assert html is not None
    body = html.get_content()
    assert f"cid:{IDA_LOGO_CID}" in body
    assert f"cid:{INFRATEL_LOGO_CID}" in body
    for part in images.values():
        payload = part.get_payload(decode=True)
        assert isinstance(payload, bytes)
        assert payload.startswith(b"\x89PNG")


def test_the_html_carries_no_links_scripts_or_remote_files() -> None:
    body = sign_in_code_html("482913", 10).lower()
    for forbidden in ("http", "href", "<script", "@import", "<link"):
        assert forbidden not in body


def test_the_code_is_escaped() -> None:
    assert "<b>" not in sign_in_code_html("<b>", 10)


def test_the_whole_email_stays_small_so_it_opens_fast() -> None:
    assert len(_message().as_bytes()) < 20_000
