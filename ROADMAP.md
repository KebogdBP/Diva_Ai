# Diva_Ai — Roadmap реализации

Версия: 1.0  
Дата: 2026-09-23  
Модель: проект с нуля

## 1. Как читать Roadmap

- Roadmap определяет порядок, зависимости и критерии выхода фаз.
- Реальный прогресс отмечается только в [`DEVELOPMENT_STATUS.md`](DEVELOPMENT_STATUS.md).
- Фаза считается завершённой не по количеству написанного кода, а по её Definition of Done.
- Следующая фаза может начинаться частично, но production-функция не открывается пользователям до прохождения всех блокирующих критериев.
- Любое изменение порядка фиксируется в журнале изменений Status и, если меняется архитектура, в ADR.

## 2. Общий маршрут

```text
0. Product baseline
→ 1. Engineering foundation
→ 2. Core operation platform
→ 3. Telegram shell
→ 4. File intake and delivery
→ 5. Video/Audio MVP
→ 6. Durable execution
→ 7. Transcription and exports
→ 8. Summary, chapters and Q&A
→ 9. Images
→ 10. Documents
→ 11. Billing
→ 12. Advanced AI
→ 13. Scale and operations
```

## Phase 0 — Product baseline

### Цель

Создать единое понимание продукта до начала реализации.

### Работы

- Утвердить Overview, Vision, Architecture, Roadmap и Quality Standard.
- Описать 10–15 главных пользовательских сценариев.
- Создать capability catalog с входом, результатом и приоритетом.
- Зафиксировать начальные лимиты как гипотезы.
- Определить метрики продукта и эксплуатации.
- Создать ADR-процесс.
- Создать шаблон pull request и Definition of Done.

### Выходные артефакты

- документы в корне репозитория;
- `docs/product/user-flows.md`;
- `docs/product/capability-catalog.md`;
- первый ADR.

### Definition of Done

- Новый разработчик может объяснить продукт, модули и порядок реализации.
- Нет двух документов, претендующих на роль источника текущего статуса.
- Все термины используются одинаково.

## Phase 1 — Engineering foundation

### Цель

Сделать репозиторий воспроизводимым и защищённым автоматическими проверками до появления бизнес-кода.

### Работы

- Выбрать и зафиксировать поддерживаемую Python-версию после dependency spike.
- Создать `pyproject.toml` и `src/diva` layout.
- Подключить `uv.lock` и группы зависимостей.
- Настроить Ruff format/check.
- Настроить strict typing.
- Настроить pytest, branch coverage и Hypothesis.
- Создать команды `format`, `lint`, `typecheck`, `test`, `check`.
- Настроить GitHub Actions.
- Настроить dependency updates и code scanning.
- Добавить `.env.example`, typed config и startup validation.
- Создать минимальный пакет и smoke test импорта.

### Тесты

- импорт установленного пакета;
- валидация конфигурации;
- запуск CLI entrypoint без внешних соединений;
- проверка пустой тестовой инфраструктуры в CI.

### Definition of Done

- Чистый clone поднимается одной документированной командой.
- Lockfile воспроизводит окружение.
- Pull request нельзя merge при падении format, lint, typing или tests.
- Тесты импортируют установленный пакет, а не случайную папку из `PYTHONPATH`.

## Phase 2 — Core operation platform

### Цель

Создать нейтральное ядро, через которое будут работать все модули.

### Работы

- Реализовать IDs, Clock и Result.
- Реализовать `Operation`, статусы и разрешённые переходы.
- Реализовать `Artifact` и `Workspace` contracts.
- Создать capability registry.
- Создать typed error taxonomy.
- Создать repository ports и unit-of-work boundary.
- Подключить SQLite и миграции.
- Реализовать operations, events, sessions, jobs и artifacts repositories.
- Реализовать in-process job executor с честными ограничениями.
- Реализовать structured audit events.

### Тесты

- каждый допустимый и недопустимый переход operation;
- идемпотентное создание;
- workspace ownership и cleanup;
- repository contract suite;
- migration from empty database;
- recovery classification незавершённых operations;
- property-based тесты идентификаторов и state machine.

### Definition of Done

- Core тестируется без Telegram, сети и реальной файловой системы.
- Все ветви domain/application имеют 100% branch coverage.
- Перезапуск процесса не теряет operation metadata.
- Архитектурные тесты запрещают обратные зависимости.

## Phase 3 — Telegram shell

### Цель

Создать тонкий Telegram-интерфейс, не содержащий бизнес-логики.

### Работы

- Composition root и lifecycle приложения.
- `/start`, `/help`, `/status`, `/cancel`.
- Middleware: correlation, user context, error boundary.
- Session repository вместо глобальных словарей.
- Callback codec с коротким operation token.
- Router registry и feature flags.
- Общие presenters и локализуемые сообщения.
- Защита от повторного и устаревшего callback.

### Тесты

- handler tests с fake application services;
- callback round-trip и ограничения длины;
- повторный callback;
- разные чаты одного пользователя;
- восстановление session после рестарта;
- преобразование каждой публичной ошибки в пользовательский ответ.

### Definition of Done

- В router нет FFmpeg, SQL, HTTP и файловой обработки.
- Повторное событие не создаёт дубликат операции.
- Любая неизвестная ошибка получает operation ID и безопасный ответ.

## Phase 4 — File intake, storage and delivery

### Цель

Создать единый надёжный путь файла через систему.

### Работы

- Telegram upload adapter.
- Безопасный HTTP intake adapter.
- Проверка реального MIME/magic и размера.
- Streaming download с лимитом во время чтения.
- Workspace manager.
- Artifact store и checksum.
- Telegram delivery adapter.
- Fallback на временную ссылку.
- TTL и cleanup service.
- Контроль свободного диска.

### Тесты

- zero-byte, oversized, wrong MIME, partial download;
- redirects и timeout;
- обрыв доставки;
- cleanup при успехе, ошибке и отмене;
- отсутствие доступа к чужому artifact;
- contract tests storage и delivery;
- integration test с локальным HTTP server, без публичной сети.

### Definition of Done

- Ни один модуль не управляет каталогами самостоятельно.
- Каждый artifact принадлежит operation и имеет TTL.
- После любого исхода нет потерянных рабочих папок.

## Phase 5 — Video and Audio MVP

### Цель

Выпустить первый пользовательски полезный набор обработки медиа.

### Video capabilities

- `video.inspect`;
- `video.download`;
- `video.convert`;
- `video.trim`;
- `video.gif`.

### Audio capabilities

- `audio.inspect`;
- `audio.download`;
- `audio.extract_from_video`;
- `audio.convert`;
- `audio.compress`;
- `audio.trim`.

### Работы

- Отдельные Video и Audio services.
- Общие FFmpeg/FFprobe и yt-dlp adapters.
- Явные команды и результаты.
- Resource classes и concurrency limits.
- Cooperative cancellation, а затем остановка дочернего процесса.
- Progress normalization.
- Модульные menus и routers.
- Capability flags.

### Тесты

- все quality/bitrate/time boundaries;
- построение команд без shell interpolation;
- отмена subprocess;
- пустой или повреждённый output;
- playlist limits;
- provider/adapter contract tests;
- golden media fixtures малого размера;
- E2E smoke: upload/link → process → delivery.

### Definition of Done

- Video и Audio не импортируют друг друга.
- Один модуль можно отключить без остановки второго.
- Нет обращения к реальным сайтам в unit tests.
- Известны время и ресурсы каждой capability на тестовых образцах.

## Phase 6 — Durable execution and recovery

### Цель

Сделать длительные операции предсказуемыми при сбоях и рестартах.

### Работы

- Durable job contract.
- Atomic job claim и heartbeat.
- Retry classification и exponential backoff.
- Dead-letter/failed state.
- Recovery service.
- Per-user и per-resource concurrency.
- Idempotent delivery record.
- Redis/worker spike; внедрение только если принято ADR.

### Тесты

- crash before/after side effect;
- lost worker heartbeat;
- duplicate claim;
- retryable/non-retryable error;
- cancel queued/running job;
- повторная доставка;
- рестарт на каждом состоянии.

### Definition of Done

- Для каждого незавершённого статуса определено действие после рестарта.
- Повтор не создаёт двойной результат или списание.
- Очередь наблюдаема по stage, attempt и latency.

## Phase 7 — Transcription and exports

### Цель

Превратить видео/аудио в переиспользуемый текстовый Artifact.

### Работы

- SubtitleSource contract и приоритет готовых субтитров.
- Подготовка аудиодорожки.
- TranscriptionProvider contract.
- Нормализованные transcript segments.
- Язык, speakers при доступности, timecodes.
- Экспорт TXT, DOCX, PDF, SRT, VTT.
- Кэширование по input checksum + параметрам модели.
- Учёт минут, модели, стоимости и качества.
- Сравнение провайдеров на фиксированном evaluation set.

### Тесты

- provider contract и fake provider;
- subtitle fallback;
- segment normalization;
- timecode conversion;
- длинный материал и chunk boundaries;
- повторное использование transcript;
- ошибка одного chunk;
- snapshot/golden tests экспортов.

### Definition of Done

- Повторный экспорт не запускает транскрибацию.
- У каждого текста есть связь с исходным artifact и сегментами.
- Стоимость операции измеряется до открытия массового доступа.

## Phase 8 — Summary, chapters and grounded Q&A

### Цель

Дать пользователю возможность быстро понять материал и задавать вопросы по нему.

### Работы

- Summary templates: short, detailed, study, meeting.
- Hierarchical summarization длинных материалов.
- Chapter generation с time ranges.
- Retrieval index по transcript segments.
- Q&A с обязательными segment references.
- Контроль размера контекста и стоимости.
- Evaluation dataset на русском, английском и смешанной речи.
- Проверка ответа на отсутствие информации.

### Тесты

- deterministic preprocessing unit tests;
- provider schema validation;
- retrieval precision на размеченных вопросах;
- answer groundedness;
- корректный отказ при отсутствии ответа;
- prompt-injection resistance для содержимого transcript;
- regression evaluation для prompt/model changes;
- budget limit tests.

### Definition of Done

- Ответ содержит подтверждающие сегменты или явно говорит об отсутствии данных.
- Смена prompt/model проходит фиксированную evaluation suite.
- Q&A не получает весь длинный транскрипт без необходимости.

## Phase 9 — Images

### Цель

Добавить самостоятельный базовый модуль изображений.

### Capabilities

- inspect;
- resize;
- compress;
- convert;
- crop/rotate;
- strip metadata.

### Definition of Done

- Ограничения защищают память и размер результата.
- Orientation, transparency, animation и color profile имеют определённое поведение.
- Images не зависит от Documents.
- Golden image fixtures и property tests проходят.

## Phase 10 — Documents

### Цель

Добавить надёжные операции с PDF и офисными файлами.

### Capabilities

- merge/split/extract/remove/reorder PDF;
- PDF → images;
- images → PDF workflow;
- DOCX/TXT → PDF;
- visual signature;
- позднее OCR, summary и Q&A.

### Definition of Done

- Обработаны encrypted/corrupt/empty/large документы.
- Межмодульный workflow использует контракты, не импорт Images.
- LibreOffice/OCR работают в ограниченном subprocess с timeout.
- Структура выходных документов проверяется автоматически и визуальными fixtures там, где это необходимо.

## Phase 11 — Billing and plans

### Цель

Ввести контролируемый платный доступ после измерения себестоимости.

### Работы

- plans и entitlements;
- quota counters;
- Telegram Stars adapter;
- credit reservation/commit/release;
- payment event history;
- reconciliation;
- приоритет очереди;
- support diagnostics без доступа к содержимому.

### Definition of Done

- Все payment callbacks идемпотентны.
- Нет `float` в денежных расчётах.
- Ошибка операции корректно освобождает резерв.
- Есть reconciliation и тесты повторной доставки события.

## Phase 12 — Advanced AI

### Цель

Расширить Intelligence на Documents и Images после появления лимитов и оплаты.

### Направления

- OCR и понимание документов;
- сравнение документов;
- структурированное извлечение;
- image upscale/background/style/generation;
- versioned provider routing и fallback.

### Definition of Done

- Каждая capability имеет evaluation set, бюджет и quality threshold.
- Provider можно отключить или заменить feature flag.
- Фактическая себестоимость видна по operation.

## Phase 13 — Scale and operations

### Цель

Масштабировать только подтверждённые узкие места.

### Работы

- PostgreSQL migration;
- Redis queues;
- отдельные worker pools;
- object storage при необходимости;
- OpenTelemetry traces/metrics;
- dashboards и alerts;
- backup/restore drills;
- canary/rollback;
- load и soak tests;
- capacity planning.

### Definition of Done

- Есть измеримая причина каждого инфраструктурного усложнения.
- Backup регулярно проверяется восстановлением.
- Deployment имеет health checks, rollback и smoke test.
- SLO определены по реальным пользовательским сценариям.

## 3. Правило завершения любой capability

Capability считается готовой, когда:

- описан пользовательский сценарий;
- есть typed input/output;
- определены ошибки, лимиты и timeout;
- написаны unit tests всех ветвей;
- добавлены contract/integration tests;
- есть audit и usage events;
- реализована отмена или объяснено, почему она невозможна;
- обеспечен cleanup;
- обновлены docs и Status;
- все CI checks зелёные;
- выполнен manual acceptance test на staging;
- есть способ безопасно выключить функцию.

