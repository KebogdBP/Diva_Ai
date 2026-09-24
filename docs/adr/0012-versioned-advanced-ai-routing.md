# ADR-0012: versioned Advanced AI routing and operation usage

- Status: Accepted
- Date: 2026-09-24

## Context

Document and image AI have different input/output contracts, failure modes and cost units. Provider
APIs change independently, and an unavailable provider may need a controlled fallback without
hiding invalid requests. Actual cost must be attributable to the durable operation.

The current official OpenAI documentation describes both the Image API and Responses API for image
generation, with `/v1/images/generations` for creation, `/v1/images/edits` for editing and base64
image data in the Image API response. It also documents configurable size, quality, transparent
backgrounds and input fidelity. Source:
[OpenAI image generation guide](https://developers.openai.com/api/docs/guides/image-generation).
Structured document tasks continue to use strict JSON schemas as documented in
[OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs).

## Decision

1. Local OCR uses pypdf/python-docx first and bounded Tesseract/Poppler subprocesses where pixels
   must be recognized. Page, character, stdout and timeout limits are mandatory.
2. Understand, compare and extract receive OCR pages as untrusted JSON data. Extraction creates a
   closed strict schema from at most 50 requested fields and represents missing values as `null`.
3. Image upscale, background removal, style and generation use `ImageAIProvider`. Input/output bytes,
   prompt characters and integer microunit cost are bounded before the result enters ArtifactStore.
4. Language and image routes have an explicit version, ordered providers, per-task feature flags and
   fallback only for `ExternalServiceUnavailableError`. Validation failures are never retried on a
   different provider.
5. The default image model is the currently documented `gpt-image-2.5-sunburst`, but model, endpoint,
   route version and every Advanced AI group are environment-configurable. All are disabled by
   default and require explicit production enablement.
6. Migration 0006 stores append-only, idempotent usage rows keyed by operation and usage key.
   `/status` sums and displays actual persisted cost in integer microunits.
7. Advanced capabilities require the `advanced_ai` entitlement. A verified Stars credit purchase
   moves the account to the Pro plan; free users cannot invoke paid provider work accidentally.

## Consequences

- OCR can be enabled without an external key; document/image providers cannot.
- Adding a second provider is a routing-table change, not a domain or Telegram rewrite.
- Deterministic evaluation profiles cover all eight capabilities. Live style/generation semantic
  quality remains an external release gate whenever no provider key is available.
- Pricing remains configured integer microunits per image/token and must be updated from measured
  billing data before enabling paid production traffic.
