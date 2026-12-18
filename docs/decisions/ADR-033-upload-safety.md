# ADR-033: Upload safety: photos drawn again, PDFs read in a sandbox

- **Status:** Proposed
- **Date:** December 18, 2026
- **Decided by:** Bruce Mainza, for review by Lighton Phiri
- **Related:** [ADR-027](ADR-027-reporting-details-from-a-pdf.md) (details from a PDF), [ADR-028](ADR-028-security-baseline-and-threat-model.md) (row 20), [ADR-030](ADR-030-rate-limits-and-lockout-in-the-app.md) (rate limits)

## Context

iHub takes two kinds of file from users: a profile photo (PNG, JPEG or WebP, up to 2 MB) and a publication's PDF for quarterly reporting (up to 20 MB, ADR-027). Both were checked by type and size only.

- **Photos** were stored and served exactly as uploaded. A file can be a valid image and also something else: an HTML page or script appended to it (a polyglot), or a script or the place it was taken hidden in its metadata. A small file can also claim billions of pixels and fill the memory of whoever decodes it (a decompression bomb).
- **PDFs** were parsed in the API process. While writing this ADR we measured pypdf on a hostile but valid PDF. Reading a page's text costs about 1 s of CPU and 40 MB of memory per megabyte of page content, and pypdf allows 75 MB of decompressed content per stream. A 124 KB file is enough for 50 MB. Read in the API, that file would hold a worker for about a minute and need about 2 GB of memory, which is the whole API container. A parser bug would also run with the API's settings and secrets.

## Decision

1. **Every photo is drawn again** (`ihub.auth.profile.reencode_avatar`), with Pillow, now a direct dependency:
   - the type is read from the first bytes, and Pillow may decode only that format;
   - an image with more than 50 megapixels is refused from its header, before anything is decoded. Pillow's own bomb warning is also treated as a refusal. The process-wide `Image.MAX_IMAGE_PIXELS` is left alone, because other libraries use it;
   - only the first frame is kept, turned the way the camera recorded, scaled to at most 512 × 512 pixels and copied into a new image;
   - it is saved as WebP (quality 85). EXIF, XMP, colour profiles, comments, extra frames and anything after the image data are left behind. Only the new file is stored, and it is served as `image/webp`;
   - a photo stored before this change is drawn again the first time it is asked for. One that cannot be drawn again is deleted instead of served.
2. **Every PDF is read in a sandbox** (`ihub.reporting.pdf_sandbox.SandboxedPdfExtractor`, a Proxy with the same call as `pdf_details.extract`):
   - a fresh process, `python -I -B -m ihub.reporting.pdf_sandbox`, gets the file on its standard input and answers in JSON;
   - before it reads a byte, it sets hard limits on itself: 512 MB of memory, 10 s of CPU, no file writes, no core dumps, no new processes and 64 open files;
   - the API kills it after 15 s in all. It inherits no environment variables, so none of the API's secrets, and no open files;
   - each API worker reads one PDF at a time, so PDFs never hold more than 1 GB in the 2 GB API container. A request that waits more than 20 s for its turn gets `429` and "try again in a minute";
   - a PDF that breaks a limit, crashes the reader or gives an answer that cannot be read gets the usual "The PDF could not be read. Enter the details by hand." The API logs which limit was hit, but never the file;
   - the reporting service takes the reader as an injected `PdfReading` (Protocol). The sandbox is the default, so the safe path needs no wiring.
3. **Tests use real hostile files**, written byte by byte in `tests/image_samples.py` and `tests/pdf_samples.py`. None is committed. They cover:
   - photos: decompression bombs above and below Pillow's own limit, scripts in PNG text, EXIF, XMP, ICC and JPEG comments, a polyglot, an animation, a turned photo, damaged and disguised files;
   - PDFs: the text flood above, stopped by the CPU limit and by the clock; the same file under a lowered memory limit, measured from a fresh process; a page tree that repeats itself; an isolation check that no secret reaches the child.

## Consequences

- A PDF costs a process start (about 0.3 s) on top of the reading. That is acceptable for ten PDFs a minute per person (ADR-030).
- The sandbox does not cut off the network. pypdf makes no network calls, and doing more needs Linux namespaces or seccomp, which the API container's dropped capabilities do not allow. Scanning the images themselves is M8.
- `RLIMIT_NPROC` is not enforced for root. The API container runs as user 10001, so it applies there.
- Photos are smaller, and every photo is now WebP, which all supported browsers show.
