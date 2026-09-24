# ADR-0009: bounded Pillow image module

- Status: Accepted
- Date: 2026-09-24

## Context

Phase 9 requires local image inspection and deterministic transforms without coupling Images to
Documents. Compressed images can expand to unsafe memory sizes, formats disagree on transparency
and metadata, and EXIF orientation can make stored dimensions differ from visible dimensions.

## Decision

1. Image domain values and the `ImageProcessor` port contain no Pillow types. Pillow 12.3.0 is the
   initial infrastructure adapter and is pinned as a direct dependency.
2. The module exposes inspect, resize, compress, convert, crop, rotate and metadata stripping through
   typed commands and the existing durable artifact workflow.
3. Input is limited by decoded pixel count and maximum dimensions before loading; output is written
   to a temporary file and bounded by bytes before streamed intake.
4. EXIF orientation is normalized before every transform. Inspect reports visible dimensions and the
   source orientation.
5. PNG/WebP preserve alpha. JPEG conversion composites alpha over white. ICC profiles are preserved
   during ordinary transforms and removed by the explicit metadata-strip operation. EXIF and other
   metadata are not copied to transformed output.
6. Animated files can be inspected but are rejected by transformations in the basic module. Silent
   first-frame conversion is forbidden.
7. Image work uses the `CPU_DOCUMENTS` resource class and `documents_cpu` durable queue. The Images
   module has no import from Documents.

## Consequences

- Default limits are 40 million decoded pixels and 100 MiB output, configurable through external
  settings but never inferred from untrusted metadata alone.
- GIF is accepted for inspection; JPEG, PNG and WebP are the supported output formats.
- Golden transparent-image fixtures, property tests and real Pillow transforms form the release gate.
- Documents may later consume image ports through an application workflow, but cannot import the
  Images implementation directly.
