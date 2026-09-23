# Diva_Ai

Diva_Ai — новый независимый проект Telegram-платформы для обработки и понимания документов, изображений, видео и аудио.

Проект разрабатывается с нуля. Старый проект DIVA используется только как read-only источник проверенной логики загрузки видео и аудио и не изменяется.

## Карта документации

Документы читаются в таком порядке:

1. [`PROJECT_VISION.md`](PROJECT_VISION.md) — продуктовая цель и архитектурные границы.
2. [`ARCHITECTURE.md`](ARCHITECTURE.md) — целевая структура, контракты и правила зависимостей.
3. [`ROADMAP.md`](ROADMAP.md) — последовательность реализации по фазам.
4. [`DEVELOPMENT_STATUS.md`](DEVELOPMENT_STATUS.md) — единственный источник текущего состояния.
5. [`QUALITY_STANDARD.md`](QUALITY_STANDARD.md) — обязательный стандарт разработки и CI.

Артефакты текущей фазы:

- [`docs/product/user-flows.md`](docs/product/user-flows.md);
- [`docs/product/capability-catalog.md`](docs/product/capability-catalog.md);
- [`docs/product/metrics-and-limits.md`](docs/product/metrics-and-limits.md);
- [`docs/adr/0001-modular-monolith.md`](docs/adr/0001-modular-monolith.md).
- [`docs/adr/0002-sqlite-and-migrations.md`](docs/adr/0002-sqlite-and-migrations.md).
- [`docs/adr/0003-aiogram-telegram-adapter.md`](docs/adr/0003-aiogram-telegram-adapter.md).
- [`docs/adr/0004-streamed-artifact-platform.md`](docs/adr/0004-streamed-artifact-platform.md).

## Границы проекта

- Diva_Ai имеет отдельный репозиторий, локальную рабочую папку и серверный каталог.
- Код, данные и контейнеры старого DIVA не изменяются.
- Проверенная логика переносится как адаптированная реализация с собственными тестами.
- Секреты хранятся только во внешнем окружении и никогда не попадают в Git.

## Быстрый старт

Требования: Python 3.13 и [uv](https://docs.astral.sh/uv/).

```bash
uv sync --all-groups
uv run ./scripts/check.sh
uv run python -m diva --check-config
```

Локальный Telegram-процесс запускается с секретами из `.env`, который исключён из Git:

```bash
set -a
. ./.env
set +a
uv run diva --run-telegram
```

Команды текущей оболочки: `/start`, `/help`, `/status`, `/cancel`. Боту также можно отправить
document, video или audio: файл будет потоково проверен, сохранён в приватный workspace и связан
с идемпотентной operation. Запуск выполняет миграции SQLite до начала long polling, запускает TTL
cleanup и всегда закрывает фоновые задачи и HTTP-сессию бота при остановке.

Начальные файловые лимиты настраиваются переменными из `.env.example`: 100 MiB для Telegram,
500 MiB для HTTP и минимальный резерв диска 5 GiB. Эти значения не следует увеличивать без
измерений на Raspberry Pi.

Актуальный прогресс находится в [`DEVELOPMENT_STATUS.md`](DEVELOPMENT_STATUS.md).
