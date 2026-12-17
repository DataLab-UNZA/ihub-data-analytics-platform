"""Shared test fixtures."""

from collections.abc import Iterator
from pathlib import Path

import duckdb
import pytest

from ihub.db.postgres import close_pools
from tests.store_backends import database_url_for_tests, drop_test_schemas

#: Settings that change how sign-in and mail behave. dbt loads a local .env into the
#: process environment, so without this a developer's real SMTP or auth settings could
#: leak into later tests (and a test could send real email).
_ISOLATED_PREFIXES = (
    "IHUB_ENV",
    "IHUB_AUTH_",
    "IHUB_SMTP_",
    "IHUB_MAIL_",
    "IHUB_GOOGLE_",
    "IHUB_WORKSPACE_",
)
_ISOLATED_NAMES = (
    "IHUB_ALLOWED_EMAIL_DOMAIN",
    "IHUB_BOOTSTRAP_ADMINS",
    "IHUB_PUBLIC_URL",
    "IHUB_REQUIRE_SIGN_IN",
)


@pytest.fixture(autouse=True)
def _isolate_auth_and_mail_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Every test starts without auth or mail settings from the environment."""
    import os

    for name in list(os.environ):
        if name.startswith(_ISOLATED_PREFIXES) or name in _ISOLATED_NAMES:
            monkeypatch.delenv(name)
    # Rate-limit counters go to a file of the test's own, so tests never share counts.
    monkeypatch.setenv("IHUB_SECURITY_DB_PATH", str(tmp_path / "security.sqlite"))
    # Two-step sign-in (ADR-031) is tested on its own; elsewhere one sign-in is enough.
    monkeypatch.setenv("IHUB_REQUIRE_SECOND_FACTOR", "false")


def build_mart_db(db: Path) -> Path:
    """Create a tiny research mart (five publications, 2019 to 2022) at ``db``."""
    with duckdb.connect(str(db)) as con:
        con.execute("CREATE SCHEMA marts")
        con.execute(
            "CREATE TABLE marts.dim_year (year_key INT, year INT, decade_start INT, "
            "decade_label VARCHAR)"
        )
        con.execute(
            "INSERT INTO marts.dim_year VALUES "
            "(2019,2019,2010,'2010s'),(2020,2020,2020,'2020s'),"
            "(2021,2021,2020,'2020s'),(2022,2022,2020,'2020s')"
        )
        con.execute(
            "CREATE TABLE marts.dim_publication_type (type_key VARCHAR, type_label VARCHAR)"
        )
        con.execute(
            "INSERT INTO marts.dim_publication_type VALUES ('t1','Article'),('t2','Review')"
        )
        con.execute(
            "CREATE TABLE marts.dim_venue (venue_key VARCHAR, venue_id VARCHAR, venue_name VARCHAR)"
        )
        con.execute(
            "INSERT INTO marts.dim_venue VALUES "
            "('v1','S1','The Lancet'),('v2','S2','Medical Journal of Zambia'),(NULL,NULL,'x'),"
            "('v0',NULL,'Unknown venue')"
        )
        con.execute(
            "CREATE TABLE marts.dim_publication (publication_key VARCHAR, title VARCHAR, "
            "doi VARCHAR, "
            "doi_url VARCHAR, primary_source_system VARCHAR, primary_record_url VARCHAR)"
        )
        con.execute(
            """
            INSERT INTO marts.dim_publication VALUES
            ('p1','Malaria in Zambia','10.1/a','https://doi.org/10.1/a','openalex','https://openalex.org/W1'),
            ('p2','Maternal health','10.1/b','https://doi.org/10.1/b','openalex','https://openalex.org/W2'),
            ('p3','=HYPERLINK("x")',NULL,NULL,'openalex','https://openalex.org/W3'),
            ('p4','100% sure_thing',NULL,NULL,'openalex','https://openalex.org/W4'),
            ('p5','Zambian soils','10.1/e',NULL,'ojs',NULL)
            """
        )
        con.execute(
            """
            CREATE TABLE marts.fact_publication (
                publication_key VARCHAR, venue_key VARCHAR, year_key INT, type_key VARCHAR,
                cited_by_count INT, n_authors INT, is_oa BOOLEAN, oa_status VARCHAR,
                in_openalex BOOLEAN, in_repository BOOLEAN, in_ojs BOOLEAN)
            """
        )
        con.execute(
            """
            INSERT INTO marts.fact_publication VALUES
            ('p1','v1',2019,'t1',10,3,true,'gold',true,false,false),
            ('p2','v1',2020,'t2',20,5,false,'closed',true,true,false),
            ('p3','v2',2020,'t1',0,1,true,'green',true,false,false),
            ('p4','v0',2022,'t1',5,2,false,'closed',true,false,false),
            ('p5','v2',2022,'t1',1,1,true,'diamond',false,true,true)
            """
        )
        # The sources behind each publication, consistent with the in_<source> flags above:
        # p1, p3, p4 OpenAlex only; p2 OpenAlex, the repository and ORCID; p5 OJS and the
        # repository.
        con.execute(
            "CREATE TABLE marts.dim_source_system (source_system_key VARCHAR, "
            "source_system VARCHAR, source_name VARCHAR, source_kind VARCHAR, description VARCHAR)"
        )
        con.execute(
            """
            INSERT INTO marts.dim_source_system VALUES
            ('sOA','openalex','OpenAlex','bibliographic index',NULL),
            ('sOR','orcid','ORCID','researcher registry',NULL),
            ('sDS','dspace_oai','UNZA Institutional Repository (IRIMS)',
             'institutional repository',NULL),
            ('sOJ','ojs','UNZA journals (OJS)','journal platform',NULL)
            """
        )
        con.execute(
            "CREATE TABLE marts.bridge_publication_source (publication_key VARCHAR, "
            "source_system_key VARCHAR, source_record_id VARCHAR, source_url VARCHAR, "
            "match_rule VARCHAR)"
        )
        con.execute(
            """
            INSERT INTO marts.bridge_publication_source VALUES
            ('p1','sOA','W1','https://openalex.org/W1','doi'),
            ('p2','sOA','W2','https://openalex.org/W2','doi'),
            ('p2','sDS','oai:rims:1/2','https://rims.unza.ac.zm/handle/1/2','doi'),
            ('p2','sOR','0000-0001:7',NULL,'doi'),
            ('p3','sOA','W3','https://openalex.org/W3','single_record'),
            ('p4','sOA','W4','https://openalex.org/W4','single_record'),
            ('p5','sOJ','oai:ojs:article/5','https://journals.unza.zm/index.php/x/article/view/5','doi'),
            ('p5','sDS','oai:rims:1/5','https://rims.unza.ac.zm/handle/1/5','doi')
            """
        )
    return db


@pytest.fixture(scope="session")
def mart_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A tiny research mart, built once per test run."""
    return build_mart_db(tmp_path_factory.mktemp("mart") / "mart.duckdb")


@pytest.fixture(scope="session")
def insights_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The tiny mart plus organisations, authors and topics, built once per test run."""
    from tests.insights_helpers import build_insights_db

    return build_insights_db(tmp_path_factory.mktemp("insights") / "insights.duckdb")


@pytest.fixture(scope="session", autouse=True)
def _postgres_cleanup() -> Iterator[None]:
    """Drop the schemas PostgreSQL-backed tests created, and close the pools (ADR-024)."""
    yield
    if database_url_for_tests():
        drop_test_schemas()
    close_pools()
