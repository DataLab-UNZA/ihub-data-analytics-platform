"""Account notices by email (ADR-031): new sign-ins, role changes and two-step changes.

Every notice is plain text and ends with the same warning, and the only address it ever
names is the site's own (``IHUB_PUBLIC_URL``), so a real notice can never be confused with
a phishing email that asks for a code or links elsewhere. A notice that cannot be sent is
logged and dropped: it must never stop a sign-in.

Design: :class:`AccountNotices` writes the messages; any :class:`NoticeSender` delivers
them (Dependency Inversion), here the same mail sender that sends sign-in codes.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import datetime
from email.message import EmailMessage
from typing import Protocol

from ihub.mail.transport import MailDeliveryError

logger = logging.getLogger(__name__)

WARNING = (
    "iHub never asks for your password or a code by phone, email or message, and its\n"
    "emails contain no links other than the site's own address."
)


class NoticeSender(Protocol):
    """Delivers a finished notice; raises MailDeliveryError when it cannot."""

    def send_message(self, message: EmailMessage) -> None:
        """Deliver the message."""
        ...


def notice_message(
    *, to: str, sender: str, subject: str, body: str, site: str | None
) -> EmailMessage:
    """A plain-text notice with the standard warning and, if known, the site's address."""
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = to
    where = f"\nYour account: {site.rstrip('/')}/account\n" if site else ""
    message.set_content(f"{body}\n{where}\n{WARNING}\n\niHub Analytics, University of Zambia\n")
    return message


class AccountNotices:
    """Writes and sends account notices; silent when no mail is configured."""

    def __init__(self, sender: NoticeSender | None, sender_address: str, site: str | None) -> None:
        self._sender = sender
        self._from = sender_address
        self._site = site

    def new_sign_in(self, to: str, when: datetime, method: str, second_factor: bool) -> None:
        """Tell the holder of a sensitive role that their account was signed in to."""
        steps = "with two-step sign-in" if second_factor else "without two-step sign-in"
        self._send(
            to,
            "New sign-in to your iHub account",
            f"Your iHub account was signed in to on {_when(when)} ({_method(method)}, {steps}).\n"
            "If this was you, there is nothing to do. If it was not, open your account page,\n"
            "sign out every session and tell the iHub team.",
        )

    def role_changed(
        self, recipients: Iterable[str], *, account: str, old: str, new: str, actor: str
    ) -> None:
        """Tell every administrator, and the user, that a role changed."""
        for to in sorted(set(recipients)):
            self._send(
                to,
                "An iHub role was changed",
                f"The role of {account} changed from {old} to {new}, by {actor}.\n"
                "Their sessions were signed out. If this change was not expected, tell the\n"
                "iHub team at once.",
            )

    def second_factor_changed(self, to: str, *, enabled: bool, by_admin: bool) -> None:
        """Tell the user their two-step sign-in was set up or removed."""
        what = "set up" if enabled else "removed"
        who = " by an administrator" if by_admin else ""
        self._send(
            to,
            f"Two-step sign-in was {what}",
            f"Two-step sign-in for your iHub account was {what}{who}.\n"
            "If you did not expect this, tell the iHub team at once.",
        )

    def _send(self, to: str, subject: str, body: str) -> None:
        if self._sender is None:
            return
        message = notice_message(
            to=to, sender=self._from, subject=subject, body=body, site=self._site
        )
        try:
            self._sender.send_message(message)
        except MailDeliveryError:
            logger.warning("Account notice not sent (mail failed): %s", subject)


def _when(moment: datetime) -> str:
    return moment.strftime("%d %B %Y at %H:%M UTC")


def _method(method: str) -> str:
    return {"google": "Google", "email_code": "an emailed code"}.get(method, method)
