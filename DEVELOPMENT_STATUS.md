# Diva_Ai — Development Status

Последнее обновление: 2026-09-23  
Текущая фаза: **Phase 2 — Core operation platform**
Состояние продукта: **реализован первый чистый вертикальный срез доменного ядра**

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
| 2. Core operation platform | IN PROGRESS | 5/11 | Repository ports и persistence |
| 3. Telegram shell | NOT STARTED | 0/9 | Core contracts |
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
- [ ] Создать repository ports и unit-of-work boundary.
- [ ] Подключить SQLite и миграции.
- [ ] Реализовать operations, events, sessions, jobs и artifacts repositories.
- [ ] Реализовать in-process job executor с явными ограничениями.
- [ ] Реализовать structured audit events.
- [ ] Выполнить restart/recovery и полный repository contract suite для Definition of Done фазы.

Evidence проверки первого среза: 143 теста, 100% line/branch coverage пакета `diva.core`, architecture tests, Ruff и strict mypy.

## 6. Ближайший milestone

**Milestone M2 — Persisted operation lifecycle**

Результат:

- operation и связанные события сохраняются через нейтральные repository ports;
- SQLite поднимается миграциями из пустой базы;
- повторное создание по idempotency key не создаёт дубликат;
- после рестарта metadata операции сохраняется и незавершённое состояние классифицируется;
- fake и SQLite adapters проходят один repository contract suite.

Следующие действия:

1. Описать минимальные repository и unit-of-work ports в application layer.
2. Зафиксировать SQLite-решение и migration policy в ADR-0002.
3. Реализовать schema migrations и SQLite operation/event repositories.
4. Добавить общий contract suite и restart/recovery integration tests.
5. Включить branch protection для `main` после GitHub Pro либо осознанного перевода репозитория в public.

## 7. Активные решения

| Решение | Состояние | Где зафиксировать |
|---|---|---|
| Модульный монолит | принято | `docs/adr/0001-modular-monolith.md` |
| Telegram как основной интерфейс | принято | Project Vision |
| Video/Audio перед Documents/Images | принято | Roadmap |
| AI provider abstraction | принято | Architecture |
| SQLite на старте | принято концептуально | отдельный ADR перед реализацией |
| Production Python | Python 3.13 | `.python-version`, целевой Raspberry Pi 3.13.5 |
| Durable queue technology | отложено до измерения | Phase 6 ADR |
| Конкретные AI-провайдеры | не выбраны | Phase 7 evaluation |

## 8. Риски текущей фазы

| Риск | Как снимаем |
|---|---|
| Слишком широкий MVP | capability catalog с приоритетами Must/Should/Later |
| Архитектура сложнее потребности | создаём только используемые abstractions и файлы |
| Документация устаревает | Status и docs входят в Definition of Done PR |
| Выбор несовместимого Python/dependency stack | отдельный dependency spike на целевой среде |
| Требование «всё покрыто» превращается в формальные тесты | branch + behavior + mutation/evaluation, а не только процент строк |
| Контракты ядра начинают отражать детали SQLite | сначала application ports и общий contract suite, затем adapter |
| Повторный запрос создаёт дубликат operation | уникальный idempotency key и одинаковые contract tests для fake/SQLite |

## 9. Журнал обновлений

### 2026-09-23

- Утверждены шесть базовых документов нового Diva_Ai.
- Завершён Phase 0: добавлены user flows, capability catalog, метрики/лимиты и ADR-0001.
- Начат Phase 1: выбран Python 3.13, создан `src`-package, lockfile и полный локальный check.
- Evidence локальной проверки: Ruff, strict mypy, 15 pytest tests, 98.68% coverage, wheel и sdist build.
- Создан PR #1; CI и CodeQL зелёные. Branch protection недоступен для текущего приватного репозитория без GitHub Pro.
- PR #1 объединён в `main`; начат Phase 2 в отдельной ветке `codex/core-operation-platform`.
- Реализованы IDs/Clock/Result, operation state machine, Artifact/Workspace, capability registry и typed errors.
- Добавлены exhaustive, boundary, negative, property-based и architecture tests; `diva.core` имеет 100% line/branch coverage.
