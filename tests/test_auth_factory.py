"""Building the auth service from settings: safe defaults and clear refusals (ADR-010)."""

from pathlib import Path

import pytest

from ihub.auth.errors import AuthNotConfiguredError
from ihub.auth.factory import build_auth_service
from ihub.settings import Settings

SECRET = "a-local-development-secret-of-48-characters-long"


def settings(tmp_path: Path, **values: object) -> Settings:
    return Settings(_env_file=None, ihub_auth_db_path=tmp_path / "auth.sqlite", **values)


def test_production_is_the_default_and_needs_a_secret(tmp_path: Path) -> None:
    with pytest.raises(AuthNotConfiguredError, match="IHUB_AUTH_SECRET is not set"):
        build_auth_service(settings(tmp_path))


def test_production_refuses_a_temporary_user_store(tmp_path: Path) -> None:
    with pytest.raises(AuthNotConfiguredError, match="IHUB_ALLOW_EPHEMERAL_AUTH=true"):
        build_auth_service(settings(tmp_path, ihub_auth_secret=SECRET))


def test_production_can_explicitly_use_an_ephemeral_store(tmp_path: Path) -> None:
    service = build_auth_service(
        settings(tmp_path, ihub_auth_secret=SECRET, ihub_allow_ephemeral_auth=True)
    )
    assert service.methods == {"google": False, "email_code": False}


def test_short_secrets_are_refused(tmp_path: Path) -> None:
    with pytest.raises(AuthNotConfiguredError, match="at least 32"):
        build_auth_service(settings(tmp_path, ihub_env="development", ihub_auth_secret="short"))


def test_development_runs_with_a_temporary_secret_and_console_codes(tmp_path: Path) -> None:
    service = build_auth_service(settings(tmp_path, ihub_env="development"))
    assert service.methods == {"google": False, "email_code": True}
    assert service.allowed_domain == "unza.ac.zm"


def test_google_is_offered_only_when_fully_configured(tmp_path: Path) -> None:
    partial = settings(tmp_path, ihub_env="development", ihub_google_client_id="id")
    assert build_auth_service(partial).methods["google"] is False
    full = settings(
        tmp_path,
        ihub_env="development",
        ihub_google_client_id="id",
        ihub_google_client_secret="secret",
        ihub_public_url="http://localhost:3000",
    )
    assert build_auth_service(full).methods["google"] is True


def test_a_half_configured_google_sign_in_says_what_is_missing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # The button only shows when all three are set: adding the redirect address in the
    # Google Cloud console is not enough, so the log must name what the server lacks.
    partial = settings(tmp_path, ihub_env="development", ihub_google_client_id="id")
    with caplog.at_level("WARNING"):
        assert build_auth_service(partial).methods["google"] is False
    assert "Google sign-in is off" in caplog.text
    assert "IHUB_GOOGLE_CLIENT_SECRET" in caplog.text
    assert "IHUB_PUBLIC_URL" in caplog.text
    assert "IHUB_GOOGLE_CLIENT_ID" not in caplog.text.split("missing:")[1]


def test_without_any_google_setting_it_is_noted_but_not_warned(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    unused = settings(tmp_path, ihub_env="development", ihub_public_url="https://x.test")
    with caplog.at_level("INFO"):
        build_auth_service(unused)
    [record] = [r for r in caplog.records if "Google sign-in is off" in r.getMessage()]
    assert record.levelname == "INFO"
    assert "IHUB_GOOGLE_CLIENT_ID, IHUB_GOOGLE_CLIENT_SECRET" in record.getMessage()
