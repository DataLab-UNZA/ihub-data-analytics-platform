"""The branded HTML emails: one layout, logos inline, no links, small and safe."""

from datetime import UTC, datetime
from email.message import EmailMessage

from ihub.auth.email_codes import lockout_message, sign_in_message
from ihub.auth.notices import AccountNotices
from ihub.mail.branding import (
    IDA_LOGO_CID,
    INFRATEL_LOGO_CID,
    email_header,
    notice_html,
    sign_in_code_html,
)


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


# --- One layout for every email ----------------------------------------------------------------


def _notices() -> list[EmailMessage]:
    sent: list[EmailMessage] = []

    class Recorder:
        def send_message(self, message: EmailMessage) -> None:
            sent.append(message)

    notices = AccountNotices(Recorder(), "ihub@unza.ac.zm", "https://ihub.example.test")
    notices.second_factor_changed("a@unza.ac.zm", enabled=True, by_admin=False)
    notices.second_factor_changed("a@unza.ac.zm", enabled=False, by_admin=True)
    notices.new_sign_in("a@unza.ac.zm", datetime(2026, 12, 19, 9, 30, tzinfo=UTC), "google", True)
    notices.role_changed(["a@unza.ac.zm"], account="b@x", old="member", new="admin", actor="c@x")
    return sent


def _every_email() -> list[EmailMessage]:
    return [_message(), lockout_message("a@unza.ac.zm", "ihub@unza.ac.zm", 15), *_notices()]


def _html(message: EmailMessage) -> str:
    part = message.get_body(preferencelist=("html",))
    assert part is not None, message["Subject"]
    return part.get_content()


def test_every_email_has_the_same_branded_header() -> None:
    for message in _every_email():
        body = _html(message)
        assert email_header() in body, message["Subject"]
        logos = {p["Content-ID"] for p in message.walk() if p.get_content_type() == "image/png"}
        assert logos == {f"<{IDA_LOGO_CID}>", f"<{INFRATEL_LOGO_CID}>"}, message["Subject"]


def test_no_email_has_the_colour_spectrum_or_a_small_label_above_the_heading() -> None:
    for message in _every_email():
        body = _html(message)
        assert "gradient" not in body.lower(), message["Subject"]
        assert "text-transform:uppercase" not in body.split(email_header())[1].split("<strong")[0]
    assert "Sign-in code" not in sign_in_code_html("482913", 10)


def test_the_two_step_notice_is_branded_and_says_what_changed() -> None:
    set_up, removed, *_ = _notices()
    assert set_up["Subject"] == "Two-step sign-in was set up"
    assert "was set up." in _html(set_up)
    assert "by an administrator" in _html(removed)
    plain = set_up.get_body(preferencelist=("plain",))
    assert plain is not None
    assert "Two-step sign-in for your iHub account was set up." in plain.get_content()


def test_a_notice_names_no_address_but_the_sites_own_and_escapes_what_it_shows() -> None:
    for message in _notices():
        body = _html(message).lower()
        for forbidden in ("href", "<script", "@import", "<link"):
            assert forbidden not in body
        at = [i for i in range(len(body)) if body.startswith("http", i)]
        assert all(body.startswith("https://ihub.example.test/", i) for i in at)
    html = notice_html(heading=("<i>", "</i>"), paragraphs=["<script>"], site=None)
    assert "<script>" not in html
    assert "<i>" not in html


def test_every_email_stays_small_so_it_opens_fast() -> None:
    for message in _every_email():
        assert len(message.as_bytes()) < 20_000, message["Subject"]


def test_the_code_stands_on_its_own_without_a_box() -> None:
    body = sign_in_code_html("482913", 10)
    row = body[body.rindex("<tr", 0, body.index("482913")) : body.index("482913")]
    assert "border" not in row
    assert body.count("<table") == 2  # the page and the card: no table around the code
