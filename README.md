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

Актуальный прогресс находится в [`DEVELOPMENT_STATUS.md`](DEVELOPMENT_STATUS.md).
