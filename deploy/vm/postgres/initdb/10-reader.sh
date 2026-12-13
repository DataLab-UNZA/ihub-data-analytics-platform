#!/bin/sh
# Runs once, when PostgreSQL creates its database (ADR-024): adds the read-only login for
# database tools such as DBeaver. pg_read_all_data lets it read every table, including the
# ones the app and the warehouse create later, and change nothing.
set -eu
: "${IHUB_READER_PASSWORD:?set IHUB_READER_PASSWORD in postgres.env}"
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  --set reader_password="$IHUB_READER_PASSWORD" <<'SQL'
CREATE ROLE ihub_reader LOGIN PASSWORD :'reader_password';
GRANT pg_read_all_data TO ihub_reader;
ALTER ROLE ihub_reader SET default_transaction_read_only = on;
SQL
