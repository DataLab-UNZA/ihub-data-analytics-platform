"""Student records from anonymised SIS extracts, for the student dashboard (ADR-022).

The extracts are personal data even without names: they are read from a git-ignored folder,
never written anywhere, and only aggregates with small counts hidden leave this package.
The steps mirror the research pipeline: :mod:`~ihub.students.extract` reads the workbooks
(raw), :mod:`~ihub.students.records` cleans and de-duplicates them (staging, intermediate) and
:mod:`~ihub.students.analytics` builds what the API serves (mart).
"""
