# ADR-0007: subtitle-first transcription and timestamp-capable provider

- Status: Accepted
- Date: 2026-09-24

## Context

Phase 7 requires reusable normalized segments, language, timecodes, five export formats, measured
cost and a provider-independent contract. The production Telegram path must survive process restarts
and must not pay for a second transcription when only the export format changes.

The current OpenAI file transcription API accepts files up to 25 MB. The current API reference
exposes segment timestamps through `whisper-1` with `verbose_json`; the newer plain transcription
models do not expose that response shape. `whisper-1` currently costs USD 0.006 per audio minute and
is scheduled for removal on 2027-02-26.

References:

- <https://developers.openai.com/api/reference/cli/resources/audio/subresources/transcriptions/methods/create>
- <https://developers.openai.com/api/docs/guides/speech-to-text>
- <https://developers.openai.com/api/docs/models/whisper-1>
- <https://developers.openai.com/api/docs/deprecations>

## Decision

1. Embedded subtitles are attempted first through FFprobe/FFmpeg and cost nothing.
2. Provider fallback uses a narrow `TranscriptionProvider` contract. The initial production adapter
   calls `/v1/audio/transcriptions` with `whisper-1`, `verbose_json` and segment timestamps.
3. FFmpeg converts audio/video to mono 16 kHz, 64 kbps MP3 chunks no longer than 20 minutes. Each
   chunk remains below the provider's 25 MB request limit and is temporary.
4. Provider DTOs are normalized into immutable `Transcript` and `TranscriptSegment` values before
   persistence. Cache identity includes source checksum, provider, model, language and parameters.
5. Transcription/export/delivery runs in the SQLite durable queue under `external_ai`. A persisted
   export is reused after delivery retry; a cached transcript is reused for another output format.
6. Usage stores billed milliseconds and estimated micro-USD. The initial estimate is proportional
   to USD 0.006/minute and must be compared with provider billing during live evaluation.
7. The versioned evaluation set is `tests/fixtures/transcription/evaluation-v1.json`; release gates
   record WER, CER, latency and cost for Russian, English and mixed speech.

## Consequences

- An `OPENAI_API_KEY` is required only when `DIVA_TRANSCRIPTION_ENABLED=true`; the secret is never
  committed or rendered by settings.
- TXT, DOCX, PDF, SRT and VTT are deterministic views over one persisted transcript.
- `whisper-1` is a time-bounded compatibility choice. Migration to a timestamp-capable successor is
  mandatory before 2027-02-26 and requires the same evaluation suite.
- Live provider quality cannot be asserted in CI. Unit, contract and integration tests use fakes;
  an explicitly invoked evaluation run owns paid API calls.
