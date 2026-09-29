# Diva_Ai — целевая архитектура

Версия: 1.1
Дата: 2026-09-24

## 1. Архитектурный стиль

Diva_Ai начинается как **модульный монолит с портами и адаптерами**:

- один репозиторий;
- один согласованный набор доменных контрактов;
- функционально независимые модули;
- отдельные процессы для тяжёлых jobs при необходимости;
- инфраструктура подключается к внутренним портам;
- сетевое разделение модулей откладывается до появления измеренной причины.

Такой подход сохраняет простоту разработки, но не превращает `bot.py` или `services.py` в новый монолит.

## 2. Целевое дерево репозитория

```text
diva-ai/
├── README.md
├── PROJECT_VISION.md
├── ARCHITECTURE.md
├── ROADMAP.md
├── DEVELOPMENT_STATUS.md
├── QUALITY_STANDARD.md
├── CHANGELOG.md
├── CONTRIBUTING.md
├── pyproject.toml
├── uv.lock
├── .python-version
├── .env.example
├── .gitignore
├── Dockerfile
├── compose.yaml
│
├── .github/
│   ├── workflows/
│   │   ├── ci.yml
│   │   ├── codeql.yml
│   │   └── release.yml
│   ├── dependabot.yml
│   └── pull_request_template.md
│
├── docs/
│   ├── adr/
│   │   ├── README.md
│   │   └── 0001-modular-monolith.md
│   ├── operations/
│   │   ├── deployment.md
│   │   ├── backup-restore.md
│   │   └── incident-response.md
│   └── product/
│       ├── user-flows.md
│       └── capability-catalog.md
│
├── migrations/
│   └── versions/
│
├── src/
│   └── diva/
│       ├── __init__.py
│       ├── __main__.py
│       ├── bootstrap.py
│       │
│       ├── core/
│       │   ├── artifacts.py
│       │   ├── capabilities.py
│       │   ├── delivery.py
│       │   ├── errors.py
│       │   ├── identifiers.py
│       │   ├── jobs.py
│       │   ├── operations.py
│       │   ├── result.py
│       │   └── time.py
│       │
│       ├── application/
│       │   ├── durable_jobs.py
│       │   ├── durable_media.py
│       │   ├── durable_worker.py
│       │   ├── delivery_ledger.py
│       │   ├── operation_runner.py
│       │   ├── workflow_registry.py
│       │   ├── session_service.py
│       │   ├── usage_service.py
│       │   └── ports/
│       │       ├── artifact_store.py
│       │       ├── delivery.py
│       │       ├── job_queue.py
│       │       ├── repositories.py
│       │       └── transactions.py
│       │
│       ├── modules/
│       │   ├── video/
│       │   │   ├── domain.py
│       │   │   ├── commands.py
│       │   │   ├── service.py
│       │   │   ├── capabilities.py
│       │   │   └── router.py
│       │   ├── audio/
│       │   ├── documents/
│       │   └── images/
│       │
│       ├── intelligence/
│       │   ├── contracts.py
│       │   ├── transcription.py
│       │   ├── summarization.py
│       │   ├── retrieval.py
│       │   ├── question_answering.py
│       │   └── exports.py
│       │
│       ├── billing/
│       │   ├── domain.py
│       │   ├── entitlements.py
│       │   ├── credits.py
│       │   └── stars.py
│       │
│       ├── interfaces/
│       │   ├── telegram/
│       │   │   ├── app.py
│       │   │   ├── common_router.py
│       │   │   ├── middleware.py
│       │   │   ├── presenters.py
│       │   │   └── callback_codec.py
│       │   └── worker/
│       │       ├── app.py
│       │       └── handlers.py
│       │
│       └── infrastructure/
│           ├── config.py
│           ├── database/
│           ├── delivery/
│           ├── jobs/
│           ├── storage/
│           ├── telemetry/
│           └── integrations/
│               ├── ffmpeg.py
│               ├── ytdlp.py
│               ├── libreoffice.py
│               ├── image_processing.py
│               ├── transcription_provider.py
│               └── language_model_provider.py
│
├── tests/
│   ├── unit/
│   │   ├── core/
│   │   ├── application/
│   │   └── modules/
│   ├── contract/
│   ├── integration/
│   ├── architecture/
│   ├── e2e/
│   ├── fixtures/
│   └── conftest.py
│
├── scripts/
│   ├── check.sh
│   ├── migrate.sh
│   └── smoke.sh
│
└── var/                         # ignored; runtime data only
    ├── workspaces/
    ├── artifacts/
    └── logs/
```

Папки создаются по мере появления реального кода. Пустые архитектурные заготовки не добавляются ради дерева.

## 3. Ответственность слоёв

### `core`

- стабильные общие типы;
- идентификаторы;
- состояния операций;
- Artifact и Result;
- общие ошибки;
- никакой зависимости от Telegram, БД, сети и FFmpeg.

`core` должен оставаться маленьким. Любая сущность, нужная только одному модулю, остаётся в модуле.

### `application`

- координация use cases;
- транзакционные границы;
- запуск operation lifecycle;
- взаимодействие через ports;
- workflows, соединяющие несколько модулей;
- никаких конкретных SDK.

### `modules`

- бизнес-правила конкретного типа файлов;
- проверка параметров операции;
- команды и результаты;
- capability manifest;
- Telegram-router как тонкий внешний слой модуля.

### `intelligence`

- общие AI-сценарии над текстовыми и временными сегментами;
- контракты транскрибации и языковой модели;
- подготовка контекста;
- grounded Q&A;
- экспорт транскриптов.

Этот слой не скачивает видео и не отправляет сообщения в Telegram.

### `infrastructure`

- SQLite/PostgreSQL;
- файловая система;
- SQLite durable queue; Redis adapter только после отдельного решения;
- Telegram delivery;
- FFmpeg, yt-dlp, LibreOffice;
- внешние AI SDK;
- логирование, metrics и traces.

### `interfaces`

- получение внешнего запроса;
- синтаксическая валидация;
- преобразование в command;
- вызов use case;
- преобразование результата в ответ.

## 4. Правила импортов

Разрешено:

```text
interfaces      → application, core
modules         → application ports, core, собственный код
intelligence    → application ports, core
infrastructure  → application ports, core
application     → core
core            → стандартная библиотека
bootstrap       → все необходимые компоненты для composition root
```

Запрещено:

```text
modules.video       → modules.audio
modules.documents   → modules.images
core                → infrastructure
application         → aiogram / sqlite / redis / provider SDK
domain/service      → Telegram Message / CallbackQuery
router              → прямой SQL / subprocess / requests
```

Межмодульный сценарий реализуется в `application/workflows`, используя публичные команды или порты модулей.

## 5. Capability registry

Каждая публичная операция регистрируется декларативно:

```text
id                  video.trim
module              video
input_kinds         [video]
output_kinds        [video]
resource_class      cpu_heavy
queue               media_cpu
timeout             20m
retry_policy        none
enabled             true
entitlement         video.basic
usage_unit          processing_second
```

Registry используется для:

- построения меню;
- feature flags;
- лимитов;
- выбора очереди;
- тарифов;
- аудита;
- документации capability catalog.

Добавление capability не должно требовать изменения центрального `if/elif`.

## 6. Контракт Artifact

Минимальные поля:

```text
id
operation_id
owner_user_id
kind
role                input | intermediate | result
storage_key
filename
mime_type
size_bytes
checksum
created_at
expires_at
metadata
```

Правила:

- наружу не передаётся произвольный локальный путь;
- доступ к содержимому идёт через `ArtifactStore`;
- checksum позволяет проверять целостность и безопасно переиспользовать результат;
- удаление выполняется по ownership и lifecycle;
- итоговый Artifact неизменяем: новая обработка создаёт новый объект.

## 7. Operation runner

`OperationRunner` централизует сквозные действия:

1. Загружает operation.
2. Проверяет допустимость перехода статуса.
3. Проверяет entitlement и quota.
4. Резервирует usage/credit.
5. Открывает workspace.
6. Запускает capability handler.
7. Сохраняет artifacts и usage.
8. Передаёт результат Delivery.
9. Подтверждает или освобождает резерв.
10. Закрывает workspace.

Модуль реализует только собственную обработку и не дублирует этот цикл.

## 8. Согласованность и идемпотентность

- Входной Telegram update получает idempotency key.
- Создание operation использует уникальное ограничение по этому ключу.
- Job claim выполняется атомарно.
- Повторное завершение уже завершённой операции ничего не меняет.
- Платёж и credit reservation имеют отдельные idempotency keys.
- Delivery хранит факт успешной отправки.
- Побочные эффекты происходят после сохранения намерения выполнить их.

Для первого монолита достаточно транзакций БД и явных состояний. При появлении распределённых workers рассматривается transactional outbox отдельным ADR.

## 9. Очереди и resource classes

Минимальные классы:

- `interactive` — быстрые ответы;
- `network` — загрузка файлов;
- `cpu_media` — FFmpeg;
- `cpu_documents` — PDF/LibreOffice/OCR;
- `external_ai` — платные API;
- `delivery` — отправка результата.

У каждого класса свои concurrency, timeout, retry и priority. Глобального единственного лимита недостаточно.

Для production media используется SQLite durable queue: atomic claim под `BEGIN IMMEDIATE`,
lease/heartbeat, `available_at`, bounded retry и recovery просроченных jobs. Per-user и
per-resource admission вычисляется в той же транзакции claim. Внешняя работа никогда не держит
DB lock. In-process executor остаётся только для коротких недолговечных задач.

Redis не является обязательной частью начальной topology. Переход рассматривается отдельным ADR
после появления нескольких host/process либо измеренного bottleneck SQLite; application contracts
не должны зависеть от выбранного queue adapter. Подробности: ADR-0006.

## 10. Работа с AI

Провайдеры разделяются:

- `SubtitleSource`;
- `TranscriptionProvider`;
- `LanguageModelProvider`;
- `ChatModelProvider` для обычного диалога без требования structured JSON;
- `EmbeddingProvider` при необходимости retrieval;
- `ImageModelProvider` на позднем этапе.

Правила:

- provider DTO преобразуется во внутреннюю модель на границе адаптера;
- модель/версия и usage сохраняются;
- timeout и retry определяются политикой операции;
- транскрипт является первичным переиспользуемым Artifact;
- summary и Q&A не запускают повторную транскрибацию;
- Q&A получает только выбранные сегменты и возвращает ссылки на segment ids;
- ответ без подтверждающих сегментов считается неподтверждённым;
- тесты не обращаются к платному API, кроме отдельного ручного smoke-набора.
- прямой Telegram-диалог использует собственный provider-neutral контракт и не притворяется
  document analysis: обычный текстовый ответ не оборачивается в JSON;
- разговорный маршрут предпочитает бесплатные квоты Groq и Cloudflare, затем Gemini, а платный
  OpenRouter DeepSeek остаётся последним fallback; порядок анализа материалов не меняется;
- conversation mode един для прямого чата, комментариев и транскрипта, поэтому разные контексты
  не перехватывают сообщения друг у друга;
- прямой контекст изолирован ключом `(user_id, chat_id)`, ограничен 20 сообщениями/16 000 символов,
  имеет TTL 30 минут и очищается при рестарте текущей in-memory реализации.

## 11. Конфигурация

- Конфигурация загружается один раз в `bootstrap`.
- Внутренние сервисы получают узкие typed settings, а не весь глобальный объект.
- Production не читает `.env` после запуска.
- Секреты не имеют значений по умолчанию.
- Конфигурация валидируется до запуска polling/worker.
- Feature flags и runtime limits имеют явный источник истины.

## 12. База данных

Начальная БД — SQLite с repository interfaces.

Обязательные группы таблиц:

- users;
- conversation_sessions;
- operations и operation_events;
- jobs и attempts;
- artifacts;
- transcripts и segments;
- usage_records;
- plans, entitlements и quota counters;
- payments и credit reservations;
- schema migrations.

Требования:

- UTC;
- миграции только вперёд с проверенным rollback/restore-планом;
- constraints защищают допустимые состояния;
- денежные значения — integer minor units;
- индексы добавляются по измеренным запросам;
- каждый repository имеет contract tests;
- migration test разворачивает пустую БД до текущей версии.

## 13. Ошибки

Публичная классификация:

- `ValidationError`;
- `UnsupportedInputError`;
- `LimitExceededError`;
- `CapabilityDisabledError`;
- `OperationCancelledError`;
- `ExternalServiceUnavailableError`;
- `OperationTimeoutError`;
- `DeliveryError`;
- `InternalError`.

Адаптер преобразует конкретное исключение SDK в одну из внутренних ошибок. Presenter преобразует внутреннюю ошибку в понятное сообщение пользователю. Traceback остаётся только в техническом логе.

## 14. Наблюдаемость

Все события содержат:

- `operation_id`;
- `job_id`;
- `module`;
- `capability`;
- `stage`;
- `status`;
- `duration_ms`;
- `attempt`.

Не допускается включать в обычные логи:

- токены;
- содержимое документов и транскриптов;
- полный приватный URL;
- произвольные provider payloads.

## 15. Deployment topology

### Начало

```text
Linux host
├── Telegram bot process
│   └── embedded durable workers
├── SQLite
├── workspace/artifact storage
└── optional local Telegram Bot API
```

### Рост

```text
Telegram bot
    ↓
PostgreSQL + Redis
    ↓
Video/Audio workers
Documents/Images workers
AI workers
Delivery workers
```

Переход выполняется только после метрик, показывающих конкретное ограничение.

## 16. Архитектурные проверки

CI должен автоматически проверять:

- запрещённые импорты между модулями;
- отсутствие aiogram в domain/application;
- отсутствие инфраструктурных импортов в core;
- отсутствие циклических импортов;
- регистрацию каждой публичной capability;
- соответствие миграций текущим моделям;
- contract tests всех адаптеров.

## 17. Правило создания нового модуля

Новый модуль принимается, если существуют:

- capability manifest;
- typed command/result;
- application service;
- router без бизнес-логики;
- лимиты и resource class;
- ошибки и пользовательские сообщения;
- unit-тесты всех правил;
- contract/integration tests адаптеров;
- audit/usage события;
- feature flag;
- обновлённые Vision/Roadmap/Status при необходимости.

## 18. Security boundaries

- Telegram long polling не создаёт публичный listener Diva_Ai; все входящие updates проходят
  bounded concurrency, global/per-user flood control и синтаксическую валидацию.
- Durable admission ограничивает backlog одного пользователя до значения конфигурации до записи
  новой operation/job. Duplicate idempotency key всегда возвращает существующую работу.
- Недоверенный URL, файл или archive проверяется до дорогой обработки; ownership проверяется до
  чтения Artifact/Transcript и до постановки связанной задачи.
- Проверка готовности и deployment smoke остаются строгими, а runtime запускается в non-root
  systemd sandbox с минимальными filesystem, capability и resource permissions.
- Подробная модель угроз, остаточные риски и incident response находятся в `SECURITY.md`.
