# DIVA — Development Status

Последнее обновление: 2026-09-23  
Текущая фаза: **Phase 0 — Product baseline**  
Состояние продукта: **код приложения ещё не создан**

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
| 0. Product baseline | IN PROGRESS | 6/10 | Утвердить user flows и capability catalog |
| 1. Engineering foundation | NOT STARTED | 0/12 | Завершить Phase 0 |
| 2. Core operation platform | NOT STARTED | 0/11 | Foundation |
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

- [x] Создано понятное продуктовое описание. Evidence: `AI_Diva_overview.md`.
- [x] Создано глубокое проектное видение. Evidence: `PROJECT_VISION.md`.
- [x] Зафиксирована целевая архитектура и дерево проекта. Evidence: `ARCHITECTURE.md`.
- [x] Создан фазный план с Definition of Done. Evidence: `ROADMAP.md`.
- [x] Создан обязательный стандарт качества. Evidence: `QUALITY_STANDARD.md`.
- [x] Создан индекс документации. Evidence: `README.md`.
- [ ] Описать основные пользовательские flows.
- [ ] Создать capability catalog с приоритетами MVP.
- [ ] Создать ADR-0001 о модульном монолите.
- [ ] Утвердить начальные продуктовые метрики и лимиты-гипотезы.

## 4. Phase 1 checklist

- [ ] Выбрать production Python после dependency spike.
- [ ] Создать `pyproject.toml`.
- [ ] Создать `src/diva` package.
- [ ] Подключить `uv.lock`.
- [ ] Настроить Ruff.
- [ ] Настроить strict typing.
- [ ] Настроить pytest и importlib mode.
- [ ] Настроить line/branch coverage gates.
- [ ] Настроить property-based tests.
- [ ] Создать локальную команду полной проверки.
- [ ] Настроить GitHub Actions и branch protection.
- [ ] Настроить dependency/code scanning.

## 5. Ближайший milestone

**Milestone M0 — Documentation baseline**

Результат:

- любой новый разработчик понимает продукт и архитектуру;
- известен первый MVP;
- определены правила готовности и качества;
- можно начинать технический bootstrap без архитектурных догадок.

Следующие действия:

1. Создать `docs/product/user-flows.md`.
2. Создать `docs/product/capability-catalog.md`.
3. Создать `docs/adr/0001-modular-monolith.md`.
4. Провести dependency spike Python 3.14/3.13 на целевой Linux/Raspberry Pi среде.
5. После фиксации ADR начать Phase 1.

## 6. Активные решения

| Решение | Состояние | Где зафиксировать |
|---|---|---|
| Модульный монолит | принято концептуально | ADR-0001 требуется |
| Telegram как основной интерфейс | принято | Project Vision |
| Video/Audio перед Documents/Images | принято | Roadmap |
| AI provider abstraction | принято | Architecture |
| SQLite на старте | принято концептуально | отдельный ADR перед реализацией |
| Production Python | не выбрано окончательно | dependency spike + ADR |
| Durable queue technology | отложено до измерения | Phase 6 ADR |
| Конкретные AI-провайдеры | не выбраны | Phase 7 evaluation |

## 7. Риски текущей фазы

| Риск | Как снимаем |
|---|---|
| Слишком широкий MVP | capability catalog с приоритетами Must/Should/Later |
| Архитектура сложнее потребности | создаём только используемые abstractions и файлы |
| Документация устаревает | Status и docs входят в Definition of Done PR |
| Выбор несовместимого Python/dependency stack | отдельный dependency spike на целевой среде |
| Требование «всё покрыто» превращается в формальные тесты | branch + behavior + mutation/evaluation, а не только процент строк |

## 8. Журнал обновлений

### 2026-09-23

- Зафиксирован Overview.
- Созданы Project Vision, Architecture, Roadmap, Development Status и Quality Standard.
- Текущая точка установлена на Phase 0.

