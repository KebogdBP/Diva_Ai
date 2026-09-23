# ADR-0003: aiogram как Telegram transport adapter

- Статус: Accepted
- Дата: 2026-09-23

## Контекст

Phase 3 требует асинхронную Telegram-оболочку с routers, middleware, dependency injection и
контролируемым lifecycle. Целевая среда — Python 3.13 на Raspberry Pi ARM64. Telegram SDK не
должен проникать в `core` и `application`.

## Решение

Использовать `aiogram 3.31.0` как единственный Telegram transport adapter и фиксировать точную
версию в `uv.lock`.

- `aiogram` используется только в `interfaces/telegram`, CLI и composition root;
- handlers остаются тонкими и вызывают application service через typed protocol;
- blocking SQLite use cases выносятся из event loop через `asyncio.to_thread`;
- lifecycle long polling владеет `Bot` HTTP session и гарантированно закрывает её;
- update context, безопасное преобразование ошибок и correlation ID реализуются middleware.

Dependency spike подтвердил импорт `aiogram 3.31.0` с Python 3.13.15 локально и Python 3.13.5
на целевом Raspberry Pi. Проверка на сервере выполнялась во временном virtualenv и не изменяла
системное окружение или старый проект DIVA.

Официальные источники: [PyPI](https://pypi.org/project/aiogram/) и
[документация aiogram](https://docs.aiogram.dev/).

## Последствия

- Telegram-типы не являются application/domain contracts.
- Handler tests могут использовать fake application services без сети.
- Обновление `aiogram` выполняется отдельным dependency PR с локальной и ARM64-проверкой.
- Framework-specific polling остаётся заменяемым внешним адаптером.
