# Advanced AI evaluation v1

## Scope

The versioned dataset is `tests/fixtures/advanced_ai_evaluation_v1.json`. It has one mandatory
profile for every Phase 12 capability: OCR, understand, compare, extract, upscale, background
removal, style transfer and generation. Every profile owns an integer input/output/cost budget and
a quality threshold; no provider default is treated as an unlimited budget.

## Release gates

- Contract gate: strict schemas, input ownership, feature flags, byte/page/character/time limits,
  retry classification, output MIME validation and persisted operation usage must pass locally.
- Deterministic content gate: OCR and structured document fixtures must meet all expected terms;
  threshold is 1.0.
- Structural image gate: output must be a valid bounded image; upscale must increase dimensions and
  background removal must expose an alpha channel.
- Live semantic gate: style and generation require prompt/subject adherence of at least 0.8 on the
  configured provider. This gate is never replaced with a fake score and needs an external API key.

The local 2026-09-24 run passed the contract and deterministic gates. Live provider evaluation was
not run because `OPENAI_API_KEY` is absent; the status remains explicitly open rather than claiming
provider quality from mocked responses.
