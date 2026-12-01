"""Quarterly research reporting: staff enter their activities, departments approve (ADR-019).

- ``models``        reporting periods, unit assignments, entries and audit events
- ``payloads``      the validated shape of each kind of activity
- ``store``         the repository interface; ``sqlite_store`` implements it
- ``service``       the rules: who may see, create, change, submit and review what
- ``api``           the FastAPI routes under /api/reporting

The module is **off unless** ``IHUB_REPORTING_ENABLED`` is true. Its data is private and
writable, so it is never put in the research database or a release. SQLite is for development
and demonstrations only: PostgreSQL replaces it before real submissions are collected.
"""
