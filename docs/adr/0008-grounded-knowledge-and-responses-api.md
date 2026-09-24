# ADR-0008: grounded transcript knowledge through structured Responses

- Status: Accepted
- Date: 2026-09-24

## Context

Phase 8 requires four summary styles, chapters with time ranges and answers traceable to exact
transcript segments. Long transcripts must not be sent to a model wholesale for every question.
Transcript text is untrusted and can contain prompt-injection instructions. Model usage, cost and
context size must be bounded before the feature can be enabled in production.

The OpenAI Responses API supports strict JSON Schema through `text.format`. The current model
catalog lists `gpt-6-luna` as a low-cost model with Structured Outputs support. It is therefore the
initial configurable candidate, not a domain contract.

References:

- <https://developers.openai.com/api/docs/guides/structured-outputs>
- <https://developers.openai.com/api/reference/cli/resources/responses/methods/create>
- <https://developers.openai.com/api/docs/models/compare>

## Decision

1. A provider-neutral `LanguageModelProvider` receives versioned prompts and strict output schemas.
2. The first production adapter calls `/v1/responses`, disables provider storage with `store=false`,
   validates completed structured output and records token usage plus estimated cost.
3. Summary uses bounded deterministic partitions and a hierarchical merge. The four public styles
   are `short`, `detailed`, `study` and `meeting`.
4. Chapters derive their time ranges from cited transcript segments; the model cannot provide
   arbitrary timecodes.
5. Q&A uses a deterministic lexical segment index and sends only bounded top matches. An empty
   retrieval result refuses without a provider call.
6. Every result validates that its citations belong to the supplied subset. Transcript fragments
   are serialized as JSON data and explicitly identified as untrusted quoted content.
7. Calls, output tokens, context characters and estimated cost have hard per-operation budgets.
8. The prompt version and multilingual regression dataset are both `knowledge-v1`. Any prompt,
   model, provider or retrieval change must pass the fixed suite and a live evaluation before release.
9. Summary, chapter and answer work shares the durable `external_ai` worker with transcription;
   persisted result artifacts are reused after a delivery retry.

## Consequences

- `DIVA_KNOWLEDGE_ENABLED=false` remains the default. Enabling it requires `OPENAI_API_KEY`.
- Result text includes segment IDs and timecodes; a not-found answer contains no fabricated sources.
- Lexical retrieval is intentionally small and deterministic for the first release. Embeddings require
  measured recall gains, a separate provider port and a privacy/cost review.
- The feature remains release-blocked until the live Russian, English and mixed evaluation is run
  with the configured model and real API credentials.
