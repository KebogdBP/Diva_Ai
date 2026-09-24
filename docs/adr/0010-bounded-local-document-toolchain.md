# ADR-0010: bounded local document toolchain

- Status: Accepted
- Date: 2026-09-24

## Context

Phase 10 needs PDF page operations, image workflows, office conversion and visual signatures while
preserving module isolation. PDF and office inputs may be empty, corrupt, encrypted or deliberately
large. External converters must run with explicit argv and deadlines.

## Decision

1. `DocumentProcessor` is the only module-facing processing port. The Documents module does not
   import Images; image-to-PDF crosses the same artifact/port boundary.
2. pypdf 6.19.0 performs PDF inspection, merge, split, extract, remove, reorder and overlay assembly.
3. Poppler `pdftoppm` renders PDF pages to PNG. LibreOffice converts DOCX to PDF. Both run through
   the existing managed subprocess runner with argv-only invocation and hard timeout.
4. ReportLab creates deterministic UTF-8 text PDFs and the visual-signature overlay. Pillow assembles
   bounded static images into PDF; animated image input is rejected.
5. Inputs, combined page count and output bytes have explicit limits. Empty, corrupt and encrypted
   PDFs are rejected. Page numbers are one-based at the public boundary and validated before work.
6. Single-file operations use upload action buttons. Multi-file `/pdfmerge` and `/imagespdf` commands
   persist every artifact ID in one durable `documents_cpu` job with ownership revalidation.
7. Structural pypdf/ZIP assertions and real DOCX render inspection are both release gates. A valid
   container alone is not evidence that the visible output is usable.

## Consequences

- Initial defaults are 20 inputs, 500 combined pages and 200 MiB output per operation.
- DOCX is detected as an OOXML ZIP package and validated for `word/document.xml` before conversion.
- OCR remains outside the base Documents phase and belongs to Advanced AI with its own evaluation.
- Production deployment must provide `soffice` and `pdftoppm`; startup/deployment checks verify both.
