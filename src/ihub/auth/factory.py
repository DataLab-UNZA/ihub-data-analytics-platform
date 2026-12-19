"""Builds the authentication service from settings, refusing unsafe set-ups (ADR-010).

- ``IHUB_ALLOWED_EMAIL_DOMAIN=*`` accepts any verified email address.
- ``IHUB_ENV`` defaults to production. Only ``development`` allows a temporary secret
  (sign-ins end when the API restarts) and the console email sender.
- Accounts live in PostgreSQL when ``IHUB_DATABASE_URL`` is set (ADR-024). Otherwise they
  live in a local SQLite file inside the app (ADR-018), which a new container loses, so
  production then needs ``IHUB_ALLOW_EPHEMERAL_AUTH=true`` to accept that.
- A sign-in method is offered only when it is configured: Google needs the client ID,
  client secret and public URL; email codes need a mail transport (ihub.mail).
- ``IHUB_REQUIRE_SECOND_FACTOR`` (default true) makes sensitive permissions need two-step
  sign-in (ADR-031). Account notices use the same mail transport as the codes.
"""

from __future__ import annotations

import logging
import secrets

from ihub.auth.config import (
    ANY_DOMAIN,
    MIN_SECRET_BYTES,
    AuthConfig,
    Clock,
    parse_email_list,
    utc_now,
)
from ihub.auth.email_codes import EmailCodeService, EmailSender, MailCodeSender
from ihub.auth.errors import AuthNotConfiguredError
from ihub.auth.google import GoogleOAuthClient
from ihub.auth.notices import AccountNotices
from ihub.auth.second_factor import SecondFactorService
from ihub.auth.service import AuthService
from ihub.auth.tokens import TokenService
from ihub.mail.registry import MailNotConfiguredError, transport_from_settings
from ihub.security.factory import event_bus
from ihub.settings import Settings
from ihub.storage import auth_store, is_durable

logger = logging.getLogger(__name__)


def _secret(settings: Settings, development: bool) -> bytes:
    if settings.ihub_auth_secret is not None:
        secret = settings.ihub_auth_secret.get_secret_value().encode()
        if len(secret) < MIN_SECRET_BYTES:
            raise AuthNotConfiguredError(
                f"Sign-in is not available: IHUB_AUTH_SECRET must be at least "
                f"{MIN_SECRET_BYTES} characters."
            )
        return secret
    if development:
        logger.warning(
            "IHUB_AUTH_SECRET is not set: using a temporary secret. "
            "Everyone is signed out when the API restarts."
        )
        return secrets.token_bytes(MIN_SECRET_BYTES)
    raise AuthNotConfiguredError("Sign-in is not available: IHUB_AUTH_SECRET is not set.")


def _email_sender(settings: Settings) -> EmailSender | None:
    """Codes go through the configured mail transport (ihub.mail); None if there is none."""
    try:
        transport = transport_from_settings(settings)
    except MailNotConfiguredError as exc:
        raise AuthNotConfiguredError(f"Email sign-in is not available: {exc}") from exc
    if transport is None:
        return None
    sender = settings.ihub_smtp_from or settings.ihub_smtp_username or "ihub@localhost"
    return MailCodeSender(transport, sender)


def _google(settings: Settings, config: AuthConfig) -> GoogleOAuthClient | None:
    secret = settings.ihub_google_client_secret
    redirect_uri = config.google_redirect_uri
    if not (settings.ihub_google_client_id and secret and redirect_uri):
        missing = [
            name
            for name, value in (
                ("IHUB_GOOGLE_CLIENT_ID", settings.ihub_google_client_id),
                ("IHUB_GOOGLE_CLIENT_SECRET", secret),
                ("IHUB_PUBLIC_URL", redirect_uri),
            )
            if not value
        ]
        # Half set up means someone meant to offer Google: warn. Not set up at all: say so.
        log = logger.warning if settings.ihub_google_client_id or secret else logger.info
        log(
            "Google sign-in is off, so the login page shows no Google button; missing: %s",
            ", ".join(missing),
        )
        return None
    return GoogleOAuthClient(
        settings.ihub_google_client_id,
        secret.get_secret_value(),
        redirect_uri,
        config.allowed_domain,
    )


def build_auth_service(settings: Settings, *, clock: Clock = utc_now) -> AuthService:
    """The configured service, or AuthNotConfiguredError explaining what is missing."""
    environment = settings.ihub_env.strip().lower()
    development = environment == "development"
    secret = _secret(settings, development)
    if settings.ihub_allowed_email_domain.strip() == ANY_DOMAIN:
        logger.warning("IHUB_ALLOWED_EMAIL_DOMAIN=*: any verified email address can sign in.")
    if not development and not is_durable(settings) and not settings.ihub_allow_ephemeral_auth:
        raise AuthNotConfiguredError(
            "Sign-in is not available: set IHUB_DATABASE_URL to keep accounts in PostgreSQL, "
            "or IHUB_ALLOW_EPHEMERAL_AUTH=true to keep them in the app's local SQLite file "
            "(lost whenever the container is replaced)."
        )
    config = AuthConfig(
        secret=secret,
        allowed_domain=settings.ihub_allowed_email_domain,
        environment=environment,
        public_url=settings.ihub_public_url,
        bootstrap_admins=parse_email_list(settings.ihub_bootstrap_admins),
        require_second_factor=settings.ihub_require_second_factor,
    )
    store = auth_store(settings)
    sender = _email_sender(settings)
    mail = sender if isinstance(sender, MailCodeSender) else None
    return AuthService(
        config,
        store,
        tokens=TokenService(config, store.refresh_tokens, clock),
        email_codes=EmailCodeService(
            config,
            store.email_challenges,
            sender,
            clock,
            events=event_bus(store.audit, clock),
        ),
        google=_google(settings, config),
        clock=clock,
        second_factors=SecondFactorService(config, store.second_factors, clock),
        notices=AccountNotices(mail, mail.sender_address if mail else "", config.public_url),
    )
