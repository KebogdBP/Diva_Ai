# Diva_Ai — Development Status

Последнее обновление: 2026-12-18
Текущая фаза: **Phase 13 Scale and operations — DONE**
Состояние продукта: **Все локальные фазы реализованы; multi-provider AI подключён, live evaluation продолжается**

## 1. Правила этого документа

- Это единственный источник текущего состояния разработки.
- Обновляется в том же pull request, который меняет статус пункта.
- `[x]` ставится только при наличии проверяемого evidence.
- Незавершённый пункт не отмечается частично: при необходимости добавляется подпункт.
- Блокировка записывается с причиной и следующим действием.
- История завершённых фаз не удаляется.

Статусы фаз:

- `NOT STARTED`;
- `IN PROGRESS`;
- `BLOCKED`;
- `DONE`.

## 2. Сводка

| Фаза | Статус | Прогресс | Блокирующий результат |
|---|---|---:|---|
| 0. Product baseline | DONE | 10/10 | — |
| 1. Engineering foundation | IN PROGRESS | 11/12 | Branch protection требует GitHub Pro либо публичный репозиторий |
| 2. Core operation platform | DONE | 11/11 | — |
| 3. Telegram shell | DONE | 9/9 | — |
| 4. File intake/delivery | DONE | 10/10 | — |
| 5. Video/Audio MVP | DONE | 12/12 | — |
| 6. Durable execution | DONE | 8/8 | — |
| 7. Transcription/exports | IN PROGRESS | 9/10 | Live provider evaluation требует API key |
| 8. Summary/Q&A | IN PROGRESS | 8/9 | Live model evaluation требует API key |
| 9. Images | DONE | 7/7 | — |
| 10. Documents | DONE | 8/8 | — |
| 11. Billing | DONE | 8/8 | — |
| 12. Advanced AI | IN PROGRESS | 5/6 | Live semantic provider evaluation требует API key |
| 13. Scale/operations | DONE | 8/8 | — |

## 3. Phase 0 checklist

- [x] Создано продуктовое описание. Evidence: `PROJECT_VISION.md`.
- [x] Создано глубокое проектное видение. Evidence: `PROJECT_VISION.md`.
- [x] Зафиксирована целевая архитектура и дерево проекта. Evidence: `ARCHITECTURE.md`.
- [x] Создан фазный план с Definition of Done. Evidence: `ROADMAP.md`.
- [x] Создан обязательный стандарт качества. Evidence: `QUALITY_STANDARD.md`.
- [x] Создан индекс документации. Evidence: `README.md`.
- [x] Описаны 15 основных пользовательских flows. Evidence: `docs/product/user-flows.md`.
- [x] Создан capability catalog с приоритетами MVP. Evidence: `docs/product/capability-catalog.md`.
- [x] Создан ADR-0001 о модульном монолите. Evidence: `docs/adr/0001-modular-monolith.md`.
- [x] Утверждены начальные метрики и лимиты-гипотезы. Evidence: `docs/product/metrics-and-limits.md`.

## 4. Phase 1 checklist

- [x] Выбран Python 3.13 после проверки локального окружения и Raspberry Pi 3.13.5. Evidence: `.python-version`, `pyproject.toml`.
- [x] Создан `pyproject.toml`.
- [x] Создан `src/diva` package.
- [x] Подключён `uv.lock`.
- [x] Настроен Ruff.
- [x] Настроен strict mypy.
- [x] Настроен pytest с importlib mode.
- [x] Настроены line/branch coverage gates.
- [x] Настроены property-based tests через Hypothesis.
- [x] Создана локальная команда полной проверки. Evidence: `scripts/check.sh`.
- [ ] Настроить GitHub Actions и branch protection. Actions готовы; branch protection заблокирован тарифом приватного репозитория GitHub.
- [x] Подготовлены GitHub Actions CI и CodeQL, Dependabot для uv и Actions. CodeQL сохраняет SARIF artifact, поскольку GitHub Code Scanning недоступен для текущего приватного репозитория. Evidence: `.github/`.

## 5. Phase 2 checklist

- [x] Реализованы строго типизированные UUIDv4 IDs, `UserId`, инъецируемая генерация, UTC `Clock` и `Result`. Evidence: `src/diva/core/identifiers.py`, `time.py`, `result.py`.
- [x] Реализованы `Operation`, полный набор статусов, единая таблица переходов и идемпотентный повтор состояния. Evidence: `src/diva/core/operations.py`.
- [x] Реализованы неизменяемые `Artifact` и `Workspace` contracts с ownership, TTL, checksum и безопасными storage keys. Evidence: `src/diva/core/artifacts.py`.
- [x] Создан декларативный capability registry без центрального `if/elif`. Evidence: `src/diva/core/capabilities.py`.
- [x] Создана typed error taxonomy со стабильными кодами и retry classification. Evidence: `src/diva/core/errors.py`.
- [x] Созданы repository ports и unit-of-work boundary. Evidence: `src/diva/application/ports/`.
- [x] Подключены SQLite и checksum-защищённые SQL-миграции. Evidence: `src/diva/infrastructure/database/`, `migrations/versions/`, ADR-0002.
- [x] Реализованы operations, events, sessions, jobs и artifacts repositories. Evidence: `src/diva/infrastructure/database/repositories.py`, общий fake/SQLite contract suite.
- [x] Реализован bounded in-process job executor с concurrency limits, cancellation и явным `durable = False`. Evidence: `src/diva/application/job_executor.py`.
- [x] Реализованы structured audit events с immutable JSON-scalar payload и append-only repository. Evidence: `src/diva/core/events.py`.
- [x] Выполнены restart/recovery и полный repository contract suite. Новое SQLite connection восстанавливает operation, event, session, job и artifact metadata; все job/operation statuses классифицированы.

Evidence завершения Phase 2: 265 тестов, 100% line/branch coverage `diva.core` и `diva.application`, общий fake/SQLite repository contract suite, migration/restart integration tests, architecture tests, Ruff и strict mypy.

## 6. Phase 3 checklist

- [x] Выполнен dependency spike `aiogram 3.31.0` на Python 3.13.15 локально и Python 3.13.5 на Raspberry Pi ARM64 во временном virtualenv. Evidence: `pyproject.toml`, `uv.lock`, ADR-0003.
- [x] Реализованы composition root и lifecycle long polling с гарантированным закрытием HTTP session. Evidence: `src/diva/bootstrap.py`, `interfaces/telegram/app.py`.
- [x] Реализованы тонкие handlers `/start`, `/help`, `/status`, `/cancel` через typed application protocol. Evidence: `interfaces/telegram/common_router.py`.
- [x] Добавлены correlation, user context и safe error boundary middleware. Evidence: `interfaces/telegram/middleware.py`.
- [x] `/start` использует persistent Session repository с ключом user+chat; разные чаты одного пользователя и restart покрыты тестами.
- [x] Реализован callback codec с 22-символьным operation token, строгим decode и лимитом Telegram 64 bytes.
- [x] Реализован router registry с runtime feature flag `DIVA_TELEGRAM_COMMON_ENABLED`.
- [x] Добавлены русские presenters для всех operation statuses, cancel outcomes и каждого публичного error code.
- [x] Защищены повторные и устаревшие cancel callbacks через ownership и terminal-state checks; handlers, middleware, callback, lifecycle, DB restart и composition root покрыты тестами.

Evidence завершения Phase 3: 318 тестов, 97.73% общей line/branch coverage, 100% `diva.core` и `diva.application`, Ruff, strict mypy, sdist/wheel build; Telegram `getMe` подтвердил локально настроенного `@idivaibot` без раскрытия токена. SQL-миграции проверены внутри wheel.

## 7. Phase 4 checklist

- [x] Реализован Telegram upload adapter для document/video/audio без полной буферизации файла в RAM.
- [x] Реализован HTTP content source с total timeout, bounded redirects и классификацией 4xx/5xx/partial body.
- [x] Добавлены magic-byte MIME detection, проверка заявленного MIME, zero-byte и hard size limits.
- [x] HTTP streaming проверяет каждый redirect и фактический DNS result connector; private/loopback/link-local адреса запрещены.
- [x] Реализован централизованный filesystem workspace/artifact store с безопасными keys, mode 0600/0700 и атомарной публикацией `.part`.
- [x] SHA-256 считается во время записи; чтение и delivery повторно проверяют size/checksum и ownership.
- [x] Реализован Telegram delivery adapter с обработкой обрыва отправки.
- [x] Реализованы HMAC temporary links и HTTP download adapter для fallback крупных файлов.
- [x] Реализованы TTL cleanup service и lifecycle worker; cleanup выполняется после expiry, ошибки и отмены.
- [x] Добавлен контроль свободного диска и конфигурируемые лимиты 100 MiB / 500 MiB / 5 GiB watermark.

Evidence завершения Phase 4: 439 тестов, 97.79% общей line/branch coverage, 100% `diva.core` и `diva.application`; общий fake/filesystem ArtifactStore contract, fake/Telegram Delivery contract, локальные HTTP integration tests без публичной сети, Ruff и strict mypy проходят. `aiohttp 3.14.3` и `aiofiles 25.1.0` импортируются на Raspberry Pi / Python 3.13.5; `/srv/apps/diva-ai` имеет 10,182,361,088 свободных bytes при watermark 5 GiB. Evidence: `src/diva/application/file_*`, `src/diva/infrastructure/{storage,intake,delivery}`, `tests/contract/test_file_ports_contract.py`, ADR-0004.

## 8. Phase 5 checklist

- [x] Проведён read-only аудит старого DIVA: доступный каталог содержит только документы, исходного `app/downloader.py` в нём нет; старый проект не изменялся.
- [x] Добавлены typed media values, команды, результаты и полная публичная error taxonomy.
- [x] Реализован async subprocess runner: только argv, без shell, с timeout, process group, TERM/KILL и cancellation tests.
- [x] Реализованы общие FFprobe/FFmpeg adapters с проверкой return code, metadata и непустого output.
- [x] Реализован yt-dlp adapter с pinned dependency, URL/DNS guard, byte и playlist limits.
- [x] Реализованы независимые `video.inspect/download/convert/trim/gif` service contracts.
- [x] Реализованы независимые `audio.inspect/download/extract_from_video/convert/compress/trim` service contracts.
- [x] Добавлены capability manifests, resource classes и in-process concurrency limits.
- [x] Добавлены независимые `/video` и `/audio` menus и runtime flags `DIVA_VIDEO_ENABLED` / `DIVA_AUDIO_ENABLED`.
- [x] Реализован идемпотентный media processing → result artifact → delivery workflow с cleanup при ошибке и отмене.
- [x] Подключено чтение FFmpeg/yt-dlp progress к нормализованным throttled operation events и отдельно ограниченным Telegram message updates.
- [x] Durable worker показывает живой Telegram progress bar и повторные попытки; HTML audio pages
  получают bounded fallback к явному embedded MP3/audio URL; YouTube запускает JS challenges через
  Deno и pinned `yt-dlp-ejs`.
- [x] Telegram callbacks связаны с typed media commands; `/vdownload` и `/adownload` проводят URL через тот же workflow; E2E покрывает upload → real FFmpeg → stub delivery и local link → real yt-dlp → stub delivery без публичной сети.

Evidence завершения Phase 5: 600 тестов, 96.98% общей line/branch coverage, 100% `diva.core` и `diva.application`; golden FFmpeg/FFprobe integration и два E2E smoke на динамическом 1-second fixture, subprocess cancellation/timeout, command construction, output failure, progress throttling, callback codec, playlist/quality/bitrate/time boundaries и architecture isolation tests. Локально доступны FFmpeg/FFprobe 8.1.2 и pinned yt-dlp 2026.8.19; Raspberry Pi имеет FFmpeg/FFprobe 7.1.5, Python 3.13.5 и принимает dry-run установки yt-dlp 2026.8.19. Evidence: `src/diva/{modules,application/media_actions.py,application/media_workflow.py,application/progress.py,infrastructure/media,interfaces/telegram/media_router.py}`, `tests/e2e/test_media_mvp.py`, ADR-0005.

## 9. Phase 6 checklist

- [x] Реализован immutable durable Job/JobLease contract со stage, attempt, `available_at`, terminal states и проверяемыми переходами.
- [x] Реализованы атомарный SQLite claim и lease heartbeat без удержания DB lock во время внешней работы.
- [x] Добавлены классификация transient/permanent ошибок и ограниченный exponential backoff.
- [x] Добавлены terminal failed/dead-letter semantics после исчерпания попыток и audit events для каждого исхода.
- [x] Реализовано восстановление просроченных lease и продолжение operation из `RUNNING`/`DELIVERING` после рестарта.
- [x] Claim применяет per-user и per-resource concurrency limits между worker одного SQLite-файла.
- [x] Добавлен delivery ledger: стабильный idempotency key, сохранённый external ID и безопасная остановка неопределённого повтора.
- [x] Выполнен Redis/worker spike: для single-process Raspberry Pi оставлена SQLite queue; условия пересмотра зафиксированы в ADR-0006.

Evidence завершения Phase 6: 708 тестов, 96.93% общей line/branch coverage и 100% `diva.core`/`diva.application`; unit, SQLite integration и real-FFmpeg E2E проверяют duplicate claim, lost heartbeat, retryable/non-retryable failure, queued/running cancellation, crash до/после delivery side effect, восстановление `DELIVERING`, повторную доставку без повторной обработки и restart state matrix. Evidence: `migrations/versions/0003_durable_execution.sql`, `src/diva/{core/jobs.py,core/delivery.py,application/durable_jobs.py,application/durable_worker.py,application/durable_media.py,application/delivery_ledger.py}`, `tests/{unit,integration,e2e}`, ADR-0006.

Production evidence Phase 6: PR #11 и CodeQL/CI зелёные; merge `87fb5565c662f482fab73d23f3ddb54da94c78ea` развёрнут на Raspberry Pi. `diva-ai.service` active, enabled, `NRestarts=0`, schema migration 3 применена, `@idivaibot` отвечает через `getMe`, старый `media-downloader-bot.service` остаётся active. Atomic claim benchmark на Raspberry Pi, 100 jobs: p50 4.756 ms, p95 5.379 ms, max 6.291 ms.

## 10. Phase 7 checklist

- [x] Добавлены provider-neutral `Transcript`, `TranscriptSegment`, language, speaker, confidence и timecodes.
- [x] Созданы `SubtitleSource`, `AudioPreparer` и `TranscriptionProvider` contracts.
- [x] Реализована детерминированная нормализация chunks, границ и дублей.
- [x] Добавлены SQLite migration/repository для transcripts и segments с restart tests.
- [x] Реализован subtitle-first fallback к provider и ownership/input validation.
- [x] Реализован cache по checksum и параметрам; повтор не вызывает provider.
- [x] Реализованы TXT, DOCX, PDF, SRT и VTT exporters; DOCX/PDF прошли render + visual QA.
- [x] Реализованы production FFmpeg SubtitleSource, bounded AudioPreparer и OpenAI adapter.
- [x] Подключён durable Telegram flow транскрибации и всех пяти экспортов.
- [x] Для URL добавлен subtitles-first flow: ручные/автоматические субтитры платформы, STT fallback,
  отдельная bounded-выгрузка публичных комментариев и понятная кнопка транскрипта для аудиофайла.
- [ ] Провести provider evaluation на фиксированном русском/английском/mixed evaluation set.

## 11. Phase 8 checklist

- [x] Добавлены provider-neutral structured model contracts, provenance и usage/cost accounting.
- [x] Реализованы summary templates: short, detailed, study и meeting.
- [x] Реализована bounded hierarchical summarization длинных transcript.
- [x] Главы получают time ranges только из подтверждающих transcript segments.
- [x] Создан deterministic retrieval index; Q&A получает только bounded subset сегментов.
- [x] Grounded answers требуют segment references и явно отказываются при отсутствии данных.
- [x] Transcript изолирован как недоверенный JSON; prompt injection и schema violations покрыты тестами.
- [x] Добавлен versioned RU/EN/mixed evaluation dataset с retrieval precision/recall regression gate.
- [ ] Выполнить live regression evaluation configured model по summary, groundedness, refusal, latency и cost.

Evidence реализации Phase 8: `src/diva/intelligence/{language,retrieval,knowledge,durable_knowledge}.py`,
OpenAI Responses adapter, durable Telegram commands, `tests/fixtures/knowledge/evaluation-v1.json`,
ADR-0008. Локальный фиксированный retrieval dataset проходит с precision=1.0 и recall=1.0; live
model evaluation не запускается без внешнего секрета. Полный локальный gate: 887 тестов, 95.63%
общей line/branch coverage, Ruff, strict mypy и сборка sdist/wheel.

## 12. Phase 9 checklist

- [x] Добавлены image domain values и независимый `ImageProcessor` port.
- [x] Реализованы inspect, resize, compress, convert, crop, rotate и strip metadata.
- [x] Pixel, dimension и output-byte limits защищают декомпрессию, память и результат.
- [x] EXIF orientation нормализуется; прозрачность PNG/WebP и JPEG compositing определены тестами.
- [x] Animation имеет явную inspect-only политику; ICC и metadata имеют определённое поведение.
- [x] Image actions подключены к Telegram и durable `documents_cpu` worker.
- [x] Golden RGBA fixture, real-Pillow tests и property tests проходят; Images не зависит от Documents.

Evidence завершения Phase 9: Pillow 12.3.0 adapter, `src/diva/core/images.py`,
`src/diva/application/ports/images.py`, `src/diva/modules/images`, `src/diva/infrastructure/images`,
ADR-0009. Полный gate: 913 тестов, 95.21% общей line/branch
coverage, Ruff, strict mypy и сборка sdist/wheel.

## 13. Phase 10 checklist

- [x] Добавлены document domain values и независимый `DocumentProcessor` port.
- [x] Реализованы PDF merge, split, extract, remove и reorder с one-based page semantics.
- [x] Реализованы PDF → PNG ZIP и images → PDF без импорта Documents → Images.
- [x] Реализованы DOCX/TXT → PDF через bounded LibreOffice и ReportLab.
- [x] Реализована визуальная подпись PDF с сохранением структуры страниц.
- [x] Добавлены input/page/output limits и corrupt/encrypted/empty/large negative tests.
- [x] Операции подключены к Telegram и durable `documents_cpu`, включая multi-file commands.
- [x] Structural tests, real bundled LibreOffice conversion и render/visual QA проходят.

Evidence завершения Phase 10: `src/diva/core/documents.py`,
`src/diva/application/ports/documents.py`, `src/diva/modules/documents`,
`src/diva/infrastructure/documents`, ADR-0010. Контрольный DOCX → PDF через bundled
LibreOffice: 1 страница, 28,570 bytes; повторный PNG-render визуально проверен без clipping/overlap.
Полный gate Phase 10: 948 тестов, 95.12% общей line/branch coverage, Ruff, strict mypy и сборка
sdist/wheel.

## 14. Phase 11 checklist

- [x] Добавлены immutable plans, entitlements и server-owned credit offers.
- [x] Добавлены integer-only balances и reserve/commit/release state machine без `float`.
- [x] Миграция 0005 хранит accounts, reservations, append-only payments и quota counters.
- [x] Telegram Stars boundary проверяет user-bound payload, `XTR` и точную сумму offer.
- [x] Payment callbacks идемпотентны при повторной доставке и рестарте процесса.
- [x] Terminal durable-job transition атомарно commit/release существующий резерв.
- [x] Queue claim учитывает plan priority, сохраняя per-user/resource admission limits.
- [x] Reconciliation и support diagnostics без пользовательского содержимого покрыты тестами.

Evidence завершения Phase 11: `src/diva/core/billing.py`,
`src/diva/application/billing.py`, `src/diva/infrastructure/payments`, migration 0005 и ADR-0011.
Полный gate Phase 11: 974 теста, 94.03% общей line/branch coverage, Ruff, strict mypy и сборка
sdist/wheel. Production invoice UI выключен до утверждения владельцем реальных offers/prices.

## 15. Phase 12 checklist

- [x] Добавлен bounded local OCR для PDF/DOCX/TXT/images с page/char/subprocess limits.
- [x] Реализованы structured document understand, compare и closed-schema extract.
- [x] Реализованы provider-neutral image upscale/background/style/generation contracts и adapter.
- [x] Versioned routes поддерживают feature flags и fallback только для transient failure.
- [x] Migration 0006 сохраняет actual operation usage/cost; `/status` показывает microunits.
- [ ] Выполнить live semantic evaluation всех внешних capabilities на фиксированном наборе;
  наличие credentials само по себе не считается доказательством качества.

Evidence локальной реализации Phase 12: `src/diva/intelligence/document_ai.py`, `image_ai.py`,
`routing.py`, `durable_advanced.py`, local/OpenAI adapters, evaluation dataset v1 и ADR-0012.
Telegram UX поддерживает как `/aigenerate <описание>`, так и двухшаговый сценарий
`/aigenerate` → описание следующим сообщением с TTL и явной отменой. Production smoke подтвердил
доступность Cloudflare FLUX route без раскрытия credentials.
Локальные contract/deterministic gates проходят; Tesseract 5.5.2 и Poppler 4.06 обнаружены. Полный
gate: 1,041 тест, 91.91% общей line/branch coverage, Ruff, strict mypy и сборка sdist/wheel.

Дополнение 2026-09-25: добавлены Gemini/Groq/Cloudflare OpenAI-compatible structured adapters,
Groq Whisper, Replicate image adapter, ordered transient fallback и кнопочный Telegram UX для
OCR/document/image AI. После транскрипции доступны кнопки summary, chapters и conversational Q&A.
Тестовый режим без billing не требует entitlement. Production credentials остаются только во
внешнем `.env`; секреты не записываются в Git.

Server smoke 2026-09-25: Gemini, Groq и Cloudflare structured output отвечают валидным JSON;
Groq Whisper вернул timestamped transcript; Cloudflare FLUX вернул JPEG; Replicate authentication
валидна, но predictions заблокированы внешним `402 Insufficient credit`. Video 480p с FFmpeg trim
и MP3 128 kbps прошли реальные YouTube download smokes через selective proxy.

## 16. Phase 13 checklist

- [x] Определены измеримые 50 ms p95 thresholds для SQLite enqueue/claim/settle.
- [x] Локальный 1,000-job soak прошёл: enqueue p95 6.677 ms, claim 15.479 ms, settle 7.481 ms.
- [x] PostgreSQL, Redis и object storage отложены по измеренным критериям ADR-0013.
- [x] Сохранены отдельные worker pools: media, documents, network x2 и external AI.
- [x] Добавлены OpenTelemetry OTLP traces/metrics без пользовательского содержимого.
- [x] Добавлены dashboard, SLO alerts и сценарные цели queue wait/failure/health.
- [x] Добавлены ежедневный verified backup/restore drill, health, Telegram smoke и rollback.
- [x] Выполнен 1,000-job soak и release/backup smoke на целевом Raspberry Pi.

Локальный gate Phase 13: 1,061 тест, 91.30% общей line/branch coverage, Ruff, strict mypy и сборка
sdist/wheel. Evidence: `src/diva/infrastructure/{capacity,health,observability}.py`,
`src/diva/infrastructure/database/backup.py`, `deploy/`, operations runbook и ADR-0013.
Production evidence: PR #12 и #13 прошли CI, CodeQL и Sonar Security Rating A; release
`902d613ddaf2c68693cee8e792426699da5ed168` развёрнут на Raspberry Pi. 1,000-job target soak:
enqueue p95 4.703 ms, claim 20.183 ms, settle 6.018 ms, throughput 44.31 jobs/s. Schema 6,
`diva-ai.service` active/enabled, `NRestarts=0`, Telegram smoke подтвердил `@idivaibot`. Daily
backup timer active/enabled; немедленный restore drill завершился `success`, snapshot и manifest
имеют mode `0600`. Старый `media-downloader-bot.service` остался active.

## 17. Ближайший milestone

**Milestone: live provider validation**

Следующие действия:

1. Проверить production credentials Gemini, Groq, Cloudflare и Replicate через server smoke.
2. Выполнить live evaluations Phase 7, 8 и 12 на фиксированных RU/EN/mixed datasets.
3. Включать AI feature flags по одному только после прохождения их quality thresholds.
4. Утвердить production Stars offers/prices перед включением billing UI.

## 18. Активные решения

| Решение | Состояние | Где зафиксировать |
|---|---|---|
| Модульный монолит | принято | `docs/adr/0001-modular-monolith.md` |
| Telegram как основной интерфейс | принято | Project Vision |
| Video/Audio перед Documents/Images | принято | Roadmap |
| AI provider abstraction | принято | Architecture |
| SQLite на старте | принято | `docs/adr/0002-sqlite-and-migrations.md` |
| Telegram framework | aiogram 3.31.0 | `docs/adr/0003-aiogram-telegram-adapter.md` |
| File platform | streamed local ArtifactStore | `docs/adr/0004-streamed-artifact-platform.md` |
| Media execution | managed subprocess + FFmpeg/FFprobe/yt-dlp adapters | `docs/adr/0005-managed-media-toolchain.md` |
| Production Python | Python 3.13 | `.python-version`, целевой Raspberry Pi 3.13.5 |
| Durable queue technology | SQLite leases; Redis отложен до bottleneck/multi-host | `docs/adr/0006-sqlite-durable-execution.md` |
| Транскрибация | OpenAI `whisper-1` как временный timestamp-capable adapter | `docs/adr/0007-transcription-provider-and-exports.md` |
| Transcript knowledge | bounded retrieval + OpenAI Responses structured output | `docs/adr/0008-grounded-knowledge-and-responses-api.md` |
| Images | bounded Pillow adapter за независимым port | `docs/adr/0009-bounded-pillow-image-module.md` |
| Documents | bounded pypdf/Poppler/LibreOffice toolchain за port | `docs/adr/0010-bounded-local-document-toolchain.md` |
| Billing | integer ledger + idempotent Telegram Stars boundary | `docs/adr/0011-integer-credit-ledger-and-telegram-stars.md` |
| Advanced AI | versioned routes + local OCR + per-operation usage | `docs/adr/0012-versioned-advanced-ai-routing.md` |
| Scale/operations | measured single-host thresholds; distributed services deferred | `docs/adr/0013-measured-single-host-operations.md` |

## 19. Риски текущей фазы

| Риск | Как снимаем |
|---|---|
| Слишком широкий MVP | capability catalog с приоритетами Must/Should/Later |
| Архитектура сложнее потребности | создаём только используемые abstractions и файлы |
| Документация устаревает | Status и docs входят в Definition of Done PR |
| Выбор несовместимого Python/dependency stack | отдельный dependency spike на целевой среде |
| Требование «всё покрыто» превращается в формальные тесты | branch + behavior + mutation/evaluation, а не только процент строк |
| Контракты ядра начинают отражать детали SQLite | сначала application ports и общий contract suite, затем adapter |
| Повторный запрос создаёт дубликат operation | уникальный idempotency key и одинаковые contract tests для fake/SQLite |
| Недоверенный файл исчерпывает RAM или диск | streaming hard limits, magic validation, disk watermark и cleanup во всех исходах |
| Media subprocess зависает или оставляет дочерние процессы | timeout, process groups, cooperative cancel и forced termination tests |
| yt-dlp после initial DNS следует на private redirect/rebinding | перед публичным запуском обязателен OS/container egress policy; initial guard не объявляется полной защитой |
| Crash после Telegram send, но до фиксации external ID | delivery остаётся reserved и требует reconciliation; автоматический дубль запрещён |
| SQLite writer становится bottleneck | короткие claim-транзакции, измерение latency; Redis только по порогу ADR-0006 |
| Transcript содержит prompt injection | fragment JSON считается недоверенным; citations валидируются по переданному subset |
| AI-ответ правдоподобен без основания | обязательные segment references либо явный not-found; regression dataset и live eval |
| Image decompression bomb исчерпывает память | decoded pixel/dimension limits до load и output byte limit |
| PDF/office parser зависает или раздувает output | page/input/output limits и managed subprocess timeout |
| Повторный или изменённый payment callback начисляет credits дважды | unique provider IDs, exact offer validation и atomic replay test |
| Fallback скрывает ошибку запроса или удваивает стоимость | fallback только для transient failures; idempotent operation usage keys |

## 20. Журнал обновлений

### 2026-09-23

- Утверждены шесть базовых документов нового Diva_Ai.
- Завершён Phase 0: добавлены user flows, capability catalog, метрики/лимиты и ADR-0001.
- Начат Phase 1: выбран Python 3.13, создан `src`-package, lockfile и полный локальный check.
- Evidence локальной проверки: Ruff, strict mypy, 15 pytest tests, 98.68% coverage, wheel и sdist build.
- Создан PR #1; CI и CodeQL зелёные. Branch protection недоступен для текущего приватного репозитория без GitHub Pro.
- PR #1 объединён в `main`; начат Phase 2 в отдельной ветке `codex/core-operation-platform`.
- Реализованы IDs/Clock/Result, operation state machine, Artifact/Workspace, capability registry и typed errors.
- Добавлены exhaustive, boundary, negative, property-based и architecture tests; `diva.core` имеет 100% line/branch coverage.
- Принят ADR-0002: SQLite за repository ports, последовательные SQL-миграции и checksum applied schema.
- Реализованы Unit of Work, SQLite operation/event repositories, optimistic concurrency и DB-backed idempotency.
- Добавлены общий fake/SQLite contract suite, migration rollback/checksum tests и restart/recovery integration test.
- Добавлены Session и Job domain contracts, repositories для sessions/jobs/artifacts и schema migration 0002.
- Реализован ограниченный in-process executor с resource-class concurrency и безопасной классификацией ошибок.
- Phase 2 завершена: полный repository contract suite и restart восстановления всех metadata проходят.
- Зафиксирован и проверен `aiogram 3.31.0` локально и на Raspberry Pi ARM64; принят ADR-0003.
- Реализованы Telegram composition root/lifecycle, `/start`, `/help`, `/status`, `/cancel`, middleware, presenters, callback codec и feature-flagged router registry.
- Токен остаётся только в локальном `.env`; Telegram `getMe` подтвердил бота `@idivaibot` без публикации секрета.
- Phase 3 завершена: 318 тестов, 97.73% общей coverage, полный quality gate и wheel со встроенными SQL-миграциями проходят.

### 2026-09-24

- Принят ADR-0004: потоковый ArtifactStore, SSRF-safe HTTP intake, magic MIME и HMAC temporary links.
- Telegram file updates создают идемпотентную operation, проходят streaming validation и сохраняются с SHA-256.
- Добавлены filesystem storage, HTTP/Telegram content sources, Telegram delivery, signed download endpoint и TTL worker.
- Начат Phase 5: добавлены независимые Video/Audio services, managed subprocess, FFmpeg/FFprobe и yt-dlp adapters.
- Добавлены resource concurrency limiter, media result workflow, module flags/menus и golden toolchain integration tests.
- Diva_Ai развёрнут на Raspberry Pi как отдельный `diva-ai.service`: versioned release, закрытый external `.env`, local Telegram Bot API и persistent `/srv/apps/diva-ai/var`. `getMe` подтвердил `@idivaibot`; старый DIVA service не изменялся.
- Failure-path tests подтверждают cleanup при oversize, partial body, persistence failure, отмене и expiry.
- Новые async file dependencies проверены во временном virtualenv Raspberry Pi; доступно 10,182,361,088 bytes, выше watermark 5 GiB.
- Phase 4 завершена: 439 тестов, 97.79% общей coverage, contract/integration suites и полный quality gate проходят.
- Phase 5 завершена: 600 тестов, 96.98% общей coverage, 100% core/application coverage и полный quality gate проходят.
- Telegram callbacks запускают typed video/audio actions; URL downloads доступны через `/vdownload` и `/adownload`.
- Progress FFmpeg/yt-dlp сохраняется в operation events и безопасно throttled при Telegram message edits.
- Реальный local-link E2E обнаружил и исправил exit code 101 от конфликтующего `yt-dlp --max-downloads 1`; playlist/size/output limits сохранены.
- Phase 6 завершена локально: SQLite durable queue, leases/heartbeat, recovery/backoff, admission, cancellation и delivery ledger подключены к Telegram media flow.
- Restart/crash matrix покрыта unit/integration/E2E; application и core сохраняют 100% line/branch coverage.
- Принят ADR-0006: Redis не добавляется на single-host Raspberry Pi до измеренного bottleneck или перехода к нескольким host.
- Интеграционный retry-тест подтвердил: временный сбой delivery сохраняет operation в `DELIVERING`, повтор использует готовый Artifact и не запускает media processing второй раз; неопределённая отправка требует reconciliation и не ретраится автоматически.
- Phase 6 PR #11 прошёл CI/CodeQL и развёрнут на Raspberry Pi; claim p95 на 100 jobs составил 5.379 ms.
- Начат Phase 7: transcript domain, provider contracts, normalization, SQLite cache/repository и пять экспортных форматов реализованы и покрыты тестами.
- DOCX/PDF exporters прошли обязательный render/visual QA; исправлен скрытый border стандартного Word Title style.
- Завершена локальная реализация Phase 7: subtitle-first provider, persistent transcripts и durable exports TXT/DOCX/PDF/SRT/VTT; live evaluation ожидает API key.
- Начата Phase 8: четыре summary style, hierarchical merge, chapters, bounded retrieval, grounded Q&A и durable Telegram commands.
- Принят ADR-0008; добавлен versioned RU/EN/mixed retrieval dataset с precision=1.0/recall=1.0 и prompt-injection case.
- Phase 9 завершена: отдельный bounded Pillow image module, семь durable actions, golden/property tests и явные orientation/alpha/animation/ICC policies.
- Phase 10 завершена: bounded PDF/office toolchain, multi-file durable commands, structural tests и повторный DOCX render/visual QA.
- Phase 11 завершена: integer credit ledger, quotas/plans, Telegram Stars boundary, priority queue, atomic settlement и restart reconciliation.
- Phase 12 реализована локально: OCR, document/image AI, versioned routing и operation usage; live semantic evaluation ожидает API key.
- Phase 13 реализована локально: OpenTelemetry, SLO artifacts, health, verified daily backup,
  rollback deployment и capacity suite.
- Phase 13 завершена: PR #12/#13 зелёные; target capacity gate, verified backup/restore,
  migration, health и Telegram smoke прошли; release `902d613` работает на Raspberry Pi без
  рестартов, старый DIVA service не изменён.

### 2026-09-25

- Telegram UX переведён на button-first сценарий: обычная ссылка вызывает выбор видео/MP3,
  постоянная клавиатура объясняет основные действия, а неизвестный текст получает понятную
  подсказку вместо молчания.
- Добавлена публикация команд в нативное меню Telegram и безопасное уведомление пользователя о
  финальной ошибке durable-задачи.
- Исправлен intake файлов через локальный Telegram Bot API: абсолютный container path безопасно
  отображается в отдельный read-only host root, без HTTP URL с токеном.
- Детали неожиданных исключений Telegram больше не попадают в production-журнал; старый проект
  DIVA и его сервисы не изменяются.
- Диагностирована production-ошибка YouTube: прямой российский IP получал anti-bot challenge,
  а тот же URL успешно анализируется через selective media proxy. В Diva_Ai добавлен отдельный
  `MEDIA_PROXY_URL`, не меняющий маршрутизацию остального сервера.
- Кнопочный URL-flow расширен выбором видео 480p/720p/1080p и MP3 128/192/320 kbps; параметры
  качества сохраняются в durable job и применяются `yt-dlp` вместе с retries, fragment retries и
  проверенными format fallback из старого DIVA. Старый проект остаётся read-only.
- Выбор качества сделан обязательным и для `/vdownload URL`/`/adownload URL`; первая MP3-кнопка
  явно сообщает, что следующим шагом будет выбор 128/192/320 kbps.
- Production-разбор последних сбоев выявил unsupported HTML audio page и нестабильный Cloudflare
  moderation response. Добавлены embedded-audio fallback, явный Deno + `yt-dlp-ejs`, повтор FLUX,
  живой durable progress UI; полный gate: 1,200 тестов, 90.05% coverage, Ruff и strict mypy.
- Результаты загрузки больше не получают безымянные `video.mp4`/`audio.mp3`: `yt-dlp` сохраняет
  безопасное оригинальное название и идентификатор материала, а fallback MP3-страниц использует
  `og:title` или HTML title. MP4 отправляется через Telegram как потоковое видео с плеером и
  автоматически создаваемым превью, MP3/M4A — как аудиотрек с названием. Полный gate: 1,207
  тестов, 90.07% coverage, Ruff, strict mypy и package build.
- Исправлен AI-анализ материалов из URL-flow: после субтитров/транскрипта появляются кнопки
  сводки, глав и вопроса, после комментариев — прямая кнопка анализа. Отклонение structured
  запроса одним внешним provider больше не блокирует весь сценарий: versioned router продолжает
  обработку через следующий настроенный маршрут.
- Добавлен OpenRouter text route с `deepseek/deepseek-v4.1-flash` в качестве первого маршрута;
  Gemini, Groq, Cloudflare и OpenAI сохраняются как автоматические fallback. OpenRouter credentials
  и selective proxy задаются только через внешнее окружение и не хранятся в Git. Document AI
  prompt v2 содержит явные инструкции для анализа, сравнения и извлечения, совместимые со strict
  structured output DeepSeek.
- Переработан UX смыслового анализа: комментарии получили отдельные кнопки анализа общественного
  мнения, сводки всей дискуссии, популярных комментариев и собственного вопроса. Вопросы по
  комментариям и субтитрам работают как 30-минутные контекстные сессии с явным завершением,
  ссылки и команды не перехватываются как вопросы. Ответы, сводки и результаты «Понять документ»
  теперь отправляются читаемым текстом в чат; внутренние UUID и JSON пользователю не показываются.
  Контекст комментариев равномерно ограничен 18 000 символами перед обращением к AI.
- Исправлено определение SRT-субтитров с Unicode-пробелами (включая NBSP): такие дорожки больше не
  ошибочно классифицируются как бинарный `application/octet-stream` и проходят subtitles-first flow.

### 2026-09-26

- Исправлена устойчивость SQLite durable workers: временный `SQLITE_BUSY`/`SQLITE_LOCKED` теперь
  классифицируется как retryable contention, не завершает весь Telegram-процесс, а recovery
  просроченных lease выполняется периодически без рестарта сервиса.
- Structured prompts передают DeepSeek точную JSON Schema также в system instructions; допустимые
  citation ID ограничены enum схемы, а посторонние значения безопасно отбрасываются. Summary
  отделяет читаемый текст от внутренних citations. Для OpenRouter DeepSeek установлен low reasoning
  effort без возврата reasoning trace и timeout 90 секунд с последующим provider fallback.
- Загрузка комментариев получила пять попыток с exponential backoff вместо трёх; точный production
  YouTube URL повторно проверен через selective media proxy и успешно возвращает комментарии.
- Полный quality gate после исправлений: 1 239 тестов, 90.13% coverage, Ruff, strict mypy и
  package build прошли.
- Telegram video delivery теперь перед отправкой читает FFprobe metadata и явно передаёт
  `width`, `height` и `duration` в `sendVideo`; это сохраняет исходное соотношение сторон во
  встроенном плеере Telegram. При недоступном probe остаётся безопасный прежний fallback.
- MIME-детектор текстовых результатов допускает Unicode format characters (включая emoji
  `ZERO WIDTH JOINER`), поэтому корректные UTF-8 комментарии YouTube больше не отклоняются как
  бинарные; нулевые байты и управляющие символы по-прежнему не считаются текстом. Регрессия
  закрыта тестами; полный quality gate: 1 242 теста, 90.12% coverage, Ruff, strict mypy и build.
- Для групп с несколькими privacy-enabled ботами добавлена команда `/link`: она отображается в
  меню команд Diva и включает selective `ForceReply`, поэтому пользователь выбирает команду,
  затем вставляет только ссылку без ручного ввода `@idivaibot`. Однострочный вариант
  `/link@idivaibot <URL>` по-прежнему сразу открывает меню действий. Полный quality gate:
  1 244 теста, 90.12% coverage, Ruff, strict mypy и build.
- Добавлен прямой разговор с Diva. В личном чате обычный текст сразу направляется в AI; в группе
  reply на любое сообщение именно `@idivaibot` начинает разговор без команды и username. `/diva`
  из меню остаётся альтернативой и включает selective `ForceReply`, после чего достаточно отвечать Diva. Также
  поддерживаются `/diva вопрос`, `/newchat`, `/endchat` и адресация `@username`, если Telegram
  доставил mention update. Контекст раздельный для каждого пользователя/чата, ограничен 20
  сообщениями и 16 000 символов, живёт 30 минут и не смешивается с режимами комментариев или
  транскрипта. Разговорный provider router использует Groq первым, затем Cloudflare, Gemini и
  OpenRouter DeepSeek; анализ материалов сохраняет DeepSeek первым. Решение: ADR-0014. Полный
  quality gate: 1 283 теста, 90.20% coverage, Ruff, strict mypy и package build. Для Groq GPT-OSS
  включён low reasoning effort; пустой ответ считается provider failure и запускает fallback.
- Скачанные видео и аудио теперь получают короткую подпись с оригинальным названием прямо под
  Telegram-плеером. Служебный идентификатор источника в квадратных скобках скрывается из подписи,
  но полное безопасное имя самого файла сохраняется. Полный quality gate: 1 284 теста, 90.21%
  coverage, Ruff, strict mypy и package build.
- Публичные комментарии платформ автоматически переводятся на русский отдельным bounded
  structured AI-проходом. Заголовок автора, число лайков, URL, emoji и порядок комментариев не
  изменяются; результат называется `comments-ru.txt`. При отказе всех AI-маршрутов сохраняется
  доступность исходного `comments.txt`, а Telegram-текст честно сообщает, был ли выполнен перевод.
  Задача использует очередь и лимит `external_ai`, а последующий анализ, сводка и ответы также
  принудительно формируются на русском. Полный gate: 1 323 теста, 90.14% coverage, Ruff, strict
  mypy и package build.

### 2026-09-28

- Исправлен отказ автозапуска после перезагрузки Raspberry Pi: operational disk reserve больше не
  используется как блокирующий `ExecStartPre`, поэтому Telegram-бот запускается даже при снижении
  свободного места ниже рабочего порога, а тяжёлые операции по-прежнему защищены capacity checks.
  Systemd теперь перезапускает процесс после любого неожиданного выхода с паузой 30 секунд.
- Release-скрипт синхронизирует version-controlled systemd unit и после успешного health/smoke
  сохраняет только текущий и предыдущий релизы. Это предотвращает повторное заполнение диска
  старыми виртуальными окружениями и сохраняет одну версию для быстрого rollback. Полный quality
  gate: 1 284 теста, 90.21% coverage, Ruff, strict mypy и package build.

### 2026-09-29

- Выполнен threat-model и defense-in-depth аудит Diva_Ai. Telegram long polling не открывает
  публичный порт; добавлены per-user/global token buckets, предел 32 concurrent updates, максимум
  две незавершённые durable-операции пользователя и admission на четыре прямых AI-запроса с одним
  активным запросом на пару пользователь/чат. Решение зафиксировано в ADR-0015 и `SECURITY.md`.
- URL intake ограничен публичными HTTP(S) адресами и портами 80/443; тестовые private hosts
  требуют явного allowlist. DOCX/ZIP до передачи внешнему parser проверяется на traversal,
  symlink, encryption, число entries и суммарный распакованный размер.
- Systemd sandbox усилен сбросом capabilities, private devices/tmp, kernel/process protections и
  пределами CPU, RAM, tasks и file descriptors. CI дополнен Bandit и `pip-audit`.
- Dependency audit не обнаружил известных уязвимостей; Bandit не обнаружил проблем production
  package; поиск известных форматов токенов по Git history не обнаружил секретов. Полный локальный
  gate: 1 316 тестов, 90.17% coverage, Ruff, strict mypy и сборка sdist/wheel.

### 2026-10-04

- Восстановлена загрузка YouTube после отказа прежнего selective media proxy. Diva_Ai повторяет
  проверенную конфигурацию DIVA: `yt-dlp` выходит напрямую, а media fragments получает системный
  `aria2c`, что устраняет таймаут страницы через неисправный VPN и HTTP 403 встроенного downloader.
  `aria2c` включается через `DIVA_MEDIA_USE_ARIA2C`, проверяется runtime health-check и покрыт
  конфигурационными/adapter/health тестами. Проблемная часовая запись прошла полный download smoke:
  69.15 MiB скачаны примерно за 75 секунд и преобразованы в MP3. Полный quality gate: 1 317 тестов,
  90.17% coverage, Ruff и strict mypy.

### 2026-10-07

- Для ссылок с явным контекстом плейлиста аудиоменю предлагает отдельную кнопку полного
  скачивания. Diva сначала определяет состав плейлиста и не допускает тихого усечения; безопасная
  граница текущего Raspberry Pi-релиза — до 10 треков и общий лимит размера операции. MP3 192
  кбит/с сохраняют исходные названия и порядок, нумеруются и доставляются одним ZIP с названием
  плейлиста. Обычные ссылки не получают лишнюю кнопку. Полный quality gate: 1 349 тестов,
  90.10% coverage, Ruff и strict mypy.

### 2026-12-12

- Для загруженных аудио- и видеофайлов добавлено компактное меню конвертации. Поддерживаются
  MP3/WAV/M4A/FLAC/OGG/OPUS и MP4/WebM/MOV/MKV; FFmpeg сохраняет исходные пропорции видео и
  оригинальное имя. Исправлено безопасное определение M4A, MOV, WebM и Ogg/Opus по содержимому.
- Добавлен диалог внедрения обложки: пользователь нажимает кнопку, отправляет JPEG/PNG/WebP, а
  durable media queue создаёт новый MP3 или MP4 с `attached_pic`. Сессия ограничена по времени,
  поддерживает отмену и не изменяет исходный файл.
- Все аудиорезультаты сначала отправляются через Telegram audio player, все видеорезультаты —
  через video player; при отказе Bot API остаётся fallback на документ. Форматные меню содержат
  возврат, операции журналируются существующим durable operation/job контуром. Полный quality
  gate: 1 396 тестов, 90.02% coverage, Ruff и strict mypy; реальные FFmpeg-smokes прошли для всех
  десяти форматов и обложек MP3/MP4.

### 2026-12-18

- Унифицирован UX готовых субтитров, транскриптов и комментариев: под результатом отображаются
  три прямых действия — анализ с AI, контекстный вопрос и конвертация. Для комментариев анализ
  использует специализированный grounded-анализ общественного мнения; вопрос сохраняет выбранный
  материал как контекст диалога.
- Добавлен durable text export без повторного скачивания исходной ссылки. Субтитры и комментарии
  конвертируются в PDF, DOCX, TXT и Markdown отдельной `documents_cpu`-очередью, поэтому экспорт не
  занимает слоты скачивания или AI. Русский текст, emoji, ссылки и исходный порядок сохраняются.
  Полный quality gate: 1 408 тестов, 90.01% coverage, Ruff и strict mypy.
- Извлечение комментариев YouTube больше не зависит от доступности медиапотоков: если player API
  отвечает anti-bot-проверкой и не отдаёт форматы, `yt-dlp` продолжает bounded-сбор публичной
  ветки комментариев через watch page/continuation API. Это исправляет ссылки, у которых сами
  комментарии публичны, но серверному IP временно запрещено воспроизведение видео.
- Structured AI сохраняет OpenRouter DeepSeek первым при наличии ключа, а среди бесплатных
  fallback-провайдеров пробует доступный Groq раньше Gemini. Поэтому сетевой запрет Gemini в
  регионе сервера не задерживает перевод и анализ комментариев перед рабочим fallback.
