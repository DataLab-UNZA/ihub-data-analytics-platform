# ADR-027: Propose a reported publication's details from its PDF

- **Status:** Proposed
- **Date:** December 15, 2026
- **Decided by:** Chilandu Phiri, for review by Bruce Mainza or Joshua Mvula
- **Relates to:** [ADR-019](ADR-019-quarterly-research-reporting.md) (quarterly reporting), [ADR-021](ADR-021-quarterly-report-formats-and-no-equipment.md) (pypdf as a development dependency), [ADR-024](ADR-024-containers-and-postgresql-on-the-vm.md) (Nginx on the VM), [ADR-026](ADR-026-reporting-publications-linked-to-research-data.md) (matching against the research data)

## Context

Staff usually have the PDF of a publication they report. Typing its title, authors, DOI and journal again is slow, and a DOI typed by hand is easily wrong. Many publishers embed these details in the PDF, and the DOI is printed on the first page. A service that reads PDFs (a hosted AI model, GROBID, CrossRef's PDF tools) would read more, but it would send a staff member's file outside the university, and no such service is approved for the project.

## Decision

1. **Read the PDF on iHub's own API, in memory.** `POST /api/reporting/pdf-details` takes the file as the raw request body. It reads the PDF with pypdf in a worker thread (since [ADR-033](ADR-033-upload-safety.md), in a separate process with memory, CPU and time limits). The bytes are never written to disk, kept, logged or sent to any other service. They are dropped when the response is sent. Nothing is recorded in the reporting store or the audit log.
2. **Read only what is reliable.** It reads the XMP metadata (Dublin Core and PRISM: title, creators, DOI, journal, volume, issue, pages, cover date), the information dictionary (title and author) and the text of the first two pages (a DOI, and a "Published" or "Received" year). Values a word processor leaves behind, such as "Microsoft Word - draft.docx" or "anonymous", are dropped. A title is not guessed from page text.
3. **Propose; staff decide.** Each value comes with where it was found. The form lists them with tick boxes. "Fill in the ticked values" fills only empty fields and never replaces anything typed. Nothing is saved or submitted by this step. A DOI filled in this way starts the research-data search of ADR-026, which can then fill the rest from the harvested record.
4. **Check the file at each layer.**
   - The browser refuses a file that is not a PDF, is empty or is over 20 MB.
   - The API streams the body with a 20 MB cap and checks the `%PDF-` signature. It refuses password-protected and damaged files with a reason staff can read.
   - Nginx allows 21 MB on `/bff/reporting/pdf-details` only; every other path stays at 5 MB. The Next.js proxy's body buffer (`proxyClientMaxBodySize`) is raised to 21 MB to match.
   - Only staff who report for a department may send a PDF, and each person may send ten a minute.
5. **pypdf becomes a runtime dependency.** ADR-021 kept it for tests only. It is pure Python and already in the lockfile.

## Gaps, left for later

- The PDF is parsed inside the API process. pypdf caps decompression, but a deliberately hostile file could still hold a worker thread for a while. A separate parsing process with a time limit would contain that.
- Scanned PDFs have no text layer, so only their metadata is read; there is no OCR.
- Page text gives only a DOI and a year. Titles, authors and journal names in page text are not recognised, because guessing them would often be wrong.

## Consequences

- The API image needs no new system packages. pypdf is already used to check exported reports.
- `deploy/vm/nginx/ihub.conf` changes. The VM's deploy script already copies it and restarts Nginx with each release, so nothing needs doing by hand.
