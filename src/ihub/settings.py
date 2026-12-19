"""Runtime settings, read from environment variables (or a local .env file).

Never hard-code secrets. Every name used here must also appear in .env.example.
"""

from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from ihub.security.client_ip import DEFAULT_TRUSTED


class Settings(BaseSettings):
    """Every setting the app reads, from the environment or a local ``.env`` file."""

    model_config = SettingsConfigDict(env_file=".env", env_prefix="", extra="ignore")

    # Storage
    ihub_duckdb_path: Path = Path("data/ihub.duckdb")
    # Private HR roster used to credit schools (ADR-012). Git-ignored; absent in production.
    ihub_staff_roster_path: Path = Path("data/private/staff_roster.csv")
    # Anonymised student records extracts (ADR-022). Git-ignored; absent in production.
    ihub_student_records_dir: Path = Path("data/private/students")
    # Moodle course log downloads (ADR-036). Git-ignored; absent in production.
    ihub_learning_logs_dir: Path = Path("data/private/learning")
    # Published CSV of the public staff list (names, title, occupation, school; ADR-017)
    unza_staff_list_url: str | None = None

    # OpenAlex
    openalex_mailto: str | None = None
    openalex_api_key: str | None = None

    # ORCID public API (client credentials)
    orcid_client_id: str | None = None
    orcid_client_secret: str | None = None

    # OJS REST API (optional; OAI-PMH needs no token)
    ojs_api_token: str | None = None

    # GitHub token for the data refresh (ihub.warehouse), optional. Without one GitHub allows
    # 60 requests an hour per address, which a shared CI runner can use up; with one, 1,000.
    # Read access to public repositories is all it needs.
    ihub_github_token: SecretStr | None = None

    # Environment: "production" (the safe default) or "development" (local conveniences).
    ihub_env: str = "production"

    # Authentication and access control (ADR-010)
    ihub_require_sign_in: bool = True
    ihub_auth_secret: SecretStr | None = None
    ihub_public_url: str | None = None
    ihub_allowed_email_domain: str = "unza.ac.zm"
    ihub_bootstrap_admins: str = ""
    # Two-step sign-in (ADR-031): holders of sensitive permissions (users, students, named
    # staff, quarterly reporting oversight) need an authenticator app code to use them.
    ihub_require_second_factor: bool = True
    # PostgreSQL for the app's own data (accounts, saved charts, reporting) and the loaded
    # research mart (ADR-024), e.g. postgresql://ihub:<password>@postgres:5432/ihub.
    # Empty: each store is a local SQLite file below (development and tests).
    ihub_database_url: SecretStr | None = None
    # The API's own PostgreSQL login (ADR-032): it may read and change the app's rows but not
    # create, alter or drop tables. Only the migration job (run as the owner) reads these, to
    # create or update the login; the API reaches it through IHUB_DATABASE_URL.
    ihub_app_db_role: str = "ihub_app"
    ihub_app_db_password: SecretStr | None = None
    ihub_auth_db_path: Path = Path("data/auth.sqlite")
    # Explicitly allow the SQLite account store in production when IHUB_DATABASE_URL is not
    # set. It is for demonstrations only: a new container starts with no accounts.
    ihub_allow_ephemeral_auth: bool = False
    # Saved charts and dashboards (ihub.workspace)
    ihub_workspace_db_path: Path = Path("data/workspace.sqlite")
    # Quarterly research reporting (ihub.reporting, ADR-019): off unless switched on,
    # because its SQLite file is lost wherever the disk is temporary.
    ihub_reporting_enabled: bool = False
    ihub_reporting_db_path: Path = Path("data/reporting.sqlite")
    ihub_reporting_school: str = "School of Natural and Applied Sciences"
    # Rate limits inside the app (ihub.security, ADR-030). Counters are kept in PostgreSQL
    # when IHUB_DATABASE_URL is set, else in this SQLite file.
    ihub_rate_limits_enabled: bool = True
    ihub_security_db_path: Path = Path("data/security.sqlite")
    # Networks whose X-Forwarded-For header is believed: where Nginx and the web server run.
    ihub_trusted_proxies: str = DEFAULT_TRUSTED
    ihub_google_client_id: str | None = None
    ihub_google_client_secret: SecretStr | None = None
    # Outgoing mail (ihub.mail): smtp, console, or a registered transport
    ihub_mail_transport: str | None = None
    ihub_smtp_host: str | None = None
    ihub_smtp_port: int = 587
    ihub_smtp_username: str | None = None
    ihub_smtp_password: SecretStr | None = None
    ihub_smtp_from: str | None = None
    ihub_smtp_ssl: bool = False


def get_settings() -> Settings:
    """The settings of this process, read once."""
    return Settings()
