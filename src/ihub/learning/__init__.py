"""Learning analytics from Moodle course logs, for the Learning dashboard (ADR-036).

The logs name people and record their addresses, so they are personal data. They are read from a
git-ignored folder, never written anywhere, and only aggregates with small counts hidden leave
this package. Each person is replaced by a keyed hash the moment their row is read: no name and
no network address is kept. The steps mirror the student module (ADR-022):
:mod:`~ihub.learning.extract` reads the exports (raw), :mod:`~ihub.learning.records` cleans,
pseudonymises and de-duplicates them (staging, intermediate) and
:mod:`~ihub.learning.analytics` builds what the API serves (mart).
"""
