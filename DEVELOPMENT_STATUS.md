# Diva_Ai — Development Status

Последнее обновление: 2026-09-23  
Текущая фаза: **Phase 3 завершена; следующая — Phase 4 File intake, storage and delivery**
Состояние продукта: **готова запускаемая Telegram shell поверх persistent operation platform**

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
| 4. File intake/delivery | NOT STARTED | 0/10 | Artifact/workspace contracts |
| 5. Video/Audio MVP | NOT STARTED | 0/12 | File platform |
| 6. Durable execution | NOT STARTED | 0/8 | MVP measurements |
| 7. Transcription/exports | NOT STARTED | 0/10 | Media MVP + provider evaluation |
| 8. Summary/Q&A | NOT STARTED | 0/9 | Stable transcripts |
| 9. Images | NOT STARTED | 0/7 | Stable platform |
| 10. Documents | NOT STARTED | 0/8 | Images contracts + platform |
| 11. Billing | NOT STARTED | 0/8 | Measured usage/cost |
| 12. Advanced AI | NOT STARTED | 0/6 | Billing + evaluations |
| 13. Scale/operations | NOT STARTED | 0/8 | Measured bottleneck |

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

## 7. Ближайший milestone

**Milestone M4 — File intake, storage and delivery**

Результат:

- единый безопасный путь приёма Telegram и HTTP-файлов;
- workspace и artifact store централизуют файловое состояние;
- delivery поддерживает Telegram и fallback на временную ссылку;
- TTL cleanup не оставляет потерянных рабочих каталогов.

Следующие действия:

1. Создать storage, workspace и delivery ports с contract tests.
2. Реализовать streaming intake с MIME/magic, size, timeout и redirect limits.
3. Реализовать filesystem artifact store, checksum, TTL и cleanup service.
4. Подключить Telegram upload/delivery adapters и локальный HTTP integration test.
5. Включить branch protection для `main` после GitHub Pro либо осознанного перевода репозитория в public.

## 8. Активные решения

| Решение | Состояние | Где зафиксировать |
|---|---|---|
| Модульный монолит | принято | `docs/adr/0001-modular-monolith.md` |
| Telegram как основной интерфейс | принято | Project Vision |
| Video/Audio перед Documents/Images | принято | Roadmap |
| AI provider abstraction | принято | Architecture |
| SQLite на старте | принято | `docs/adr/0002-sqlite-and-migrations.md` |
| Telegram framework | aiogram 3.31.0 | `docs/adr/0003-aiogram-telegram-adapter.md` |
| Production Python | Python 3.13 | `.python-version`, целевой Raspberry Pi 3.13.5 |
| Durable queue technology | отложено до измерения | Phase 6 ADR |
| Конкретные AI-провайдеры | не выбраны | Phase 7 evaluation |

## 9. Риски текущей фазы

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

## 10. Журнал обновлений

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
