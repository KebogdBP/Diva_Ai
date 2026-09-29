# Diva_Ai — стандарт разработки и качества

Версия: 1.0  
Дата: 2026-09-23  
Статус: обязателен для production-кода

## 1. Цель

Этот стандарт делает качество проверяемым, а не субъективным. Он определяет:

- как писать код;
- какие тесты обязательны;
- что запускается локально и в CI;
- когда pull request можно merge;
- как предотвращать архитектурную деградацию;
- как поддерживать документацию в актуальном состоянии.

Фраза «код работает у меня» не является критерием готовности.

## 2. Базовые принципы

- Корректность важнее скорости добавления функций.
- Простая реализация предпочтительнее универсального framework без текущей потребности.
- Бизнес-логика отделяется от I/O.
- Зависимости направлены внутрь — к контрактам и доменным правилам.
- Ошибки моделируются явно.
- Внешние системы всегда считаются ненадёжными.
- Любой side effect должен быть наблюдаемым и по возможности идемпотентным.
- Каждый дефект превращается в regression test.
- Документация является частью изменения.
- Main всегда должен быть пригоден к выпуску.

## 3. Базовый Python toolchain на 2026 год

Предлагаемый стандарт для нового проекта:

- `pyproject.toml` как единый файл метаданных и конфигурации инструментов;
- `src/diva` layout;
- `uv` для окружения, dependency resolution и lockfile;
- Ruff для formatter и linter;
- mypy в strict mode для production package;
- pytest;
- pytest-cov/coverage.py с branch coverage;
- Hypothesis для правил с большим пространством входных данных;
- GitHub Actions как обязательный CI;
- Dependabot для dependency updates;
- CodeQL, если доступен для типа репозитория;
- pre-commit как удобный локальный помощник, но CI остаётся источником истины.

Python 3.14 находится в stable bugfix-ветке на дату документа, Python 3.13 также поддерживается. Production-версия выбирается после проверки всех бинарных зависимостей на целевом Linux/Raspberry Pi. До этого архитектурное решение не подменяется предположением.

## 4. Правила кода

### 4.1. Размер и ответственность

- Один модуль имеет одну ясную ответственность.
- Один use case имеет одну публичную точку входа.
- Router только преобразует вход и выход.
- Нельзя добавлять новую ветку в центральный handler, если она является отдельной capability.
- Функция с несколькими независимыми причинами изменения разделяется.
- Большие orchestration flows состоят из именованных шагов.

Число строк не является абсолютным запретом, но служит сигналом для review:

- функция больше примерно 40–60 строк;
- класс больше примерно 250–300 строк;
- файл больше примерно 500 строк;
- более трёх уровней вложенности;
- длинный `if/elif` по типам capability.

### 4.2. Типы

- Все публичные функции production-кода имеют типы аргументов и результата.
- Запрещён неограниченный `Any` без объяснения на границе внешнего SDK.
- `# type: ignore` содержит конкретный error code и комментарий причины.
- Provider payload преобразуется в typed internal DTO сразу в adapter.
- Для закрытых наборов используются Enum/Literal, для структур — dataclass или валидируемая модель.
- `Path` используется вместо строк для локальных путей внутри инфраструктуры.
- Денежные величины не используют `float`.

### 4.3. Зависимости и I/O

- Network, filesystem, clock, UUID, subprocess и provider client передаются как зависимости.
- Импорт модуля не запускает сеть, не читает обязательные секреты и не создаёт runtime directories.
- Нет изменяемых глобальных singleton-состояний пользователя.
- Blocking I/O не выполняется в event loop.
- Subprocess запускается списком аргументов, без shell interpolation.
- Каждый внешний вызов имеет timeout.
- Retry не применяется к ошибкам валидации и другим постоянным ошибкам.

### 4.4. Ошибки

- Внутренние ошибки классифицированы.
- Низкоуровневая ошибка преобразуется на границе adapter.
- Пользовательское сообщение не содержит traceback и секретные данные.
- `except Exception` допустим только на системной границе для логирования и безопасного завершения.
- Нельзя молча проглатывать исключение.
- Cleanup выполняется даже при отмене и ошибке.

### 4.5. Данные

- Все даты хранятся в UTC.
- IDs генерируются централизованно.
- Изменение схемы выполняется миграцией.
- Constraints БД дублируют критические инварианты, где это возможно.
- Репозитории не возвращают ORM/driver objects в domain.
- Пользовательский файл не идентифицируется только расширением.

## 5. Стратегия тестирования

Требование проекта: **каждая бизнес-логика имеет автоматическую проверку**.

Это означает не один тест на функцию, а проверку всех значимых вариантов поведения.

### 5.1. Unit tests

Обязательны для:

- доменных правил;
- state transitions;
- валидации;
- лимитов;
- расчётов usage и credit;
- capability selection;
- orchestration decisions;
- преобразования временных меток;
- chunking и retrieval preprocessing;
- error mapping;
- retry classification.

Unit test:

- не использует интернет;
- не запускает настоящий FFmpeg/LibreOffice;
- не обращается к платному API;
- не зависит от текущего времени;
- не зависит от порядка других тестов;
- работает быстро и детерминированно.

### 5.2. Таблица тестов для каждой ветви логики

Для каждого правила проверяются:

- обычный успешный случай;
- минимальная граница;
- максимальная граница;
- значение непосредственно за границей;
- пустой вход;
- неправильный тип/формат;
- отмена;
- timeout, если применимо;
- повтор выполнения;
- сбой зависимости;
- cleanup после ошибки.

### 5.3. Property-based tests

Hypothesis используется там, где примеры не покрывают пространство входов:

- диапазоны страниц;
- разбор времени;
- безопасные имена файлов;
- callback encoding/decoding;
- state machine operations;
- chunk boundaries;
- лимиты размера;
- преобразование форматов и идентификаторов.

Property test проверяет инвариант, а не повторяет реализацию.

### 5.4. Contract tests

Один набор contract tests запускается для каждой реализации порта:

- repositories;
- ArtifactStore;
- JobQueue;
- Delivery;
- TranscriptionProvider;
- LanguageModelProvider;
- payment adapter.

Fake и production adapter обязаны соблюдать один контракт. Fake не должен быть удобнее реальной системы настолько, что скрывает реальные ограничения.

### 5.5. Integration tests

Проверяют реальные границы:

- SQLite и миграции;
- filesystem storage;
- локальный HTTP server;
- FFmpeg/FFprobe на маленьких fixtures;
- рендеринг PDF/изображений;
- сериализацию provider responses;
- Telegram API adapter через stub server.

Integration tests не обращаются к публичной сети по умолчанию.

### 5.6. Architecture tests

Автоматически запрещают:

- imports между `modules.*`;
- aiogram в core/application/domain;
- infrastructure в core;
- SQL в routers;
- циклические зависимости;
- незарегистрированную публичную capability.

### 5.7. End-to-end tests

Проверяют минимальные критические пути:

- Telegram update → operation → job → artifact → delivery;
- upload → video/audio processing → result;
- media → transcript → export;
- transcript → question → grounded answer;
- cancel;
- restart/recovery;
- payment reservation → success/failure.

E2E выполняется на контролируемых fixtures и test doubles внешних провайдеров.

### 5.8. Regression tests

Процесс исправления дефекта:

1. Создать тест, воспроизводящий ошибку.
2. Убедиться, что тест падает по ожидаемой причине.
3. Исправить минимально необходимый код.
4. Убедиться, что новый и все старые тесты проходят.
5. При необходимости добавить property/contract test для класса подобных ошибок.

### 5.9. Mutation testing

Для критической чистой логики периодически применяется mutation testing:

- state machine;
- лимиты;
- credits/payments;
- access decisions;
- callback/idempotency;
- cleanup ownership.

Если изменение оператора или условия не ломает тест, тестовый набор недостаточно чувствителен.

### 5.10. AI evaluations

Обычного unit coverage недостаточно для недетерминированных AI-функций.

Для них создаются versioned datasets и метрики:

- качество транскрипции;
- сохранность timecodes;
- retrieval recall/precision;
- groundedness ответа;
- корректный отказ при отсутствии данных;
- полнота summary;
- стоимость и latency;
- устойчивость к недоверенному тексту внутри материала.

Изменение prompt, model или provider требует regression evaluation перед выпуском.

## 6. Coverage policy

### Обязательные пороги

- `core`, domain и application: **100% branch coverage**.
- Новая или изменённая бизнес-логика в PR: **100% diff branch coverage**.
- Весь production package на ранних фазах: не ниже **90% branch coverage**.
- Перед публичным MVP: не ниже **95% branch coverage**.

Исключения:

- только технически недостижимый defensive branch;
- исключение оформляется локально;
- требуется комментарий и review;
- нельзя исключать целый файл ради прохождения порога.

Coverage показывает выполненные строки и ветви, но не качество assertions. Поэтому PR не принимается только на основании процента.

## 7. Test naming and structure

Тест должен объяснять поведение:

```text
test_trim_rejects_end_before_start
test_operation_retry_does_not_charge_twice
test_expired_artifact_is_not_delivered
```

Структура Arrange–Act–Assert применяется, когда она делает тест яснее. Один тест обычно проверяет одно поведение, но не должен дробиться до бессмысленных микротестов.

Fixtures:

- маленькие;
- именованные по назначению;
- неизменяемые;
- не содержат секретов;
- не скачиваются из интернета во время unit/integration suite;
- имеют описанное происхождение и ожидаемые свойства.

## 8. Static checks

Каждый PR проходит:

1. `ruff format --check`;
2. `ruff check`;
3. strict type checking;
4. architecture checks;
5. tests с branch coverage;
6. migration test;
7. package build/import smoke;
8. `pip-audit` для runtime dependency tree;
9. Bandit для production package;
10. CodeQL/code scanning, если доступен.

Нельзя добавлять общий ignore для устранения одного предупреждения. Исключение максимально узкое и объяснено.

## 9. CI pipeline

### На каждый pull request

- docs links/format;
- dependency lock validation;
- format;
- lint;
- typing;
- unit + property + architecture tests;
- branch/diff coverage;
- integration tests;
- migration test;
- build/import smoke;
- dependency audit и Bandit.

### На main

- всё перечисленное выше;
- E2E smoke;
- build immutable artifact/image;
- сохранить test/coverage reports.

### По расписанию

- полный CodeQL;
- dependency updates;
- расширенный E2E;
- mutation tests критической логики;
- AI evaluation suite;
- backup restore check после появления production data.

### Перед deployment

- все required checks зелёные;
- миграция проверена на копии схемы;
- конфигурация валидна;
- создан rollback plan;
- feature flags имеют безопасные значения;
- после deployment выполняется smoke test.

## 10. Pull request policy

Каждый PR содержит:

- что изменилось;
- зачем;
- какие риски;
- какие тесты добавлены;
- как проверить вручную;
- миграции и rollback, если есть;
- изменения конфигурации;
- обновление документации и Status;
- screenshots/log excerpts только когда они действительно помогают review.

PR должен быть небольшим и посвящён одной цели. Рефакторинг и изменение поведения по возможности разделяются.

Merge запрещён, если:

- required check красный;
- новая логика не покрыта;
- есть необъяснённый type/lint ignore;
- архитектурная граница нарушена;
- миграция не протестирована;
- docs/status устарели;
- нет безопасного поведения при ошибке внешней системы.

## 11. Definition of Done для задачи

- [ ] Acceptance criteria выполнены.
- [ ] Production-код типизирован.
- [ ] Все ветви новой бизнес-логики протестированы.
- [ ] Есть negative и boundary cases.
- [ ] Добавлен regression test для исправляемого дефекта.
- [ ] Проверены timeout, cancellation, retry и idempotency, где применимо.
- [ ] Проверен cleanup.
- [ ] Добавлены audit/usage events.
- [ ] Нет новых запрещённых зависимостей.
- [ ] Локальная полная проверка проходит.
- [ ] CI проходит.
- [ ] Документация обновлена.
- [ ] `DEVELOPMENT_STATUS.md` обновлён.
- [ ] Feature можно безопасно выключить.

## 12. Review checklist

### Поведение

- Все ли требования отражены в тестах?
- Что произойдёт на границах?
- Что произойдёт при повторе?
- Что произойдёт после рестарта?

### Архитектура

- Находится ли логика в правильном слое?
- Не создана ли новая скрытая связь модулей?
- Можно ли протестировать правило без I/O?
- Не протёк ли тип внешнего SDK внутрь проекта?

### Надёжность

- Есть ли timeout?
- Какие ошибки retryable?
- Можно ли отменить операцию?
- Удаляются ли временные данные?
- Идемпотентны ли side effects?

### Наблюдаемость

- Можно ли найти проблему по operation ID?
- Записаны ли stage, duration и outcome?
- Не попало ли пользовательское содержимое или секрет в лог?

### Стоимость

- Измеряется ли usage?
- Не повторяется ли дорогая операция?
- Есть ли quota до запуска?

## 13. Документация как код

- Ссылки между документами должны работать.
- Примеры команд обязаны соответствовать автоматизированным scripts/CI.
- Capability catalog обновляется при добавлении операции.
- Новое архитектурное решение получает ADR.
- Roadmap меняется при изменении порядка или scope.
- Status меняется при каждом переходе этапа.
- README остаётся короткой картой, а не копией Vision.

## 14. Практики, которых избегаем

- Большой центральный `bot.py` со всей логикой.
- Абстракция без двух реальных случаев использования, кроме заранее определённых портов внешних систем.
- Mock каждого внутреннего метода вместо проверки публичного поведения.
- Unit tests с реальным DNS или интернетом.
- Snapshot test без содержательных assertions.
- Sleep в тестах вместо управляемого clock/event.
- Глобальные mutable dictionaries состояния.
- Catch-all исключения без классификации.
- Автоматический retry любой ошибки.
- Миграции, изменяемые после применения.
- Ручной deployment непроверенного commit.
- Процент coverage как единственный показатель качества.

## 15. Актуальные первичные источники

- Python version status: <https://devguide.python.org/versions/>
- Python Packaging — `pyproject.toml`: <https://packaging.python.org/en/latest/guides/writing-pyproject-toml/>
- uv locking and syncing: <https://docs.astral.sh/uv/concepts/projects/sync/>
- Ruff configuration: <https://docs.astral.sh/ruff/configuration/>
- mypy strict mode: <https://mypy.readthedocs.io/en/stable/command_line.html#cmdoption-mypy-strict>
- pytest good integration practices: <https://docs.pytest.org/en/stable/explanation/goodpractices.html>
- Hypothesis: <https://hypothesis.readthedocs.io/en/latest/>
- GitHub Actions for Python: <https://docs.github.com/en/actions/tutorials/build-and-test-code/python>
- Dependabot version updates: <https://docs.github.com/en/code-security/concepts/supply-chain-security/dependabot-version-updates>
- CodeQL code scanning: <https://docs.github.com/en/code-security/concepts/code-scanning/codeql/codeql-code-scanning>
