# DIVA Bot — точный план реализации от текущего состояния

Дата фиксации плана: 2026-09-23  
Рабочий репозиторий: `KebogdBP/iDiva_bot`  
Проверенный commit: `0cc5a38221c1fa03971e8b59ad4ce6f76e757c18`  
Исходная проверка: `81 passed`  

Этот документ описывает не абстрактное устройство нового проекта, а последовательное развитие уже работающего Telegram-бота. Цель — сохранить стабильные функции Video/Audio/Documents, добавить AI-возможности и только после этого завершить Images/Documents и провести крупный физический рефакторинг.

---

## 1. Что реально существует сейчас

### 1.1. Работающие модули

- `app/bot.py` — 1162 строки: создание `Bot`/`Dispatcher`, глобальные сервисы, Telegram-хендлеры, клавиатуры и семь in-memory словарей состояния.
- `app/downloader.py` — 876 строк: `yt-dlp`, FFmpeg/FFprobe, видео, аудио, GIF, плейлисты, импорт загруженных медиа и очистка.
- `app/jobs.py` — `JobStore` в памяти с одним активным заданием на пользователя, общим лимитом, прогрессом и отменой.
- `app/delivery.py` — отправка audio/video/gif/document и fallback на прямую ссылку.
- `app/file_share.py` — временные токенизированные ссылки, TTL и восстановление метаданных после рестарта.
- `app/documents.py` — приём PDF/DOCX/TXT/JPEG/PNG/WebP, PDF page count и извлечение диапазона страниц.
- `app/audio_parser.py` — поиск прямых MP3/M4A/OGG/WAV на обычных страницах.
- `app/security.py` — первичная защита от private/loopback URL.
- `app/audit.py` — JSONL-аудит без полного URL.
- `app/config.py` — настройки `.env`.
- `deploy.sh` — развёртывание на Raspberry Pi как systemd-сервис.

### 1.2. Что нельзя считать реализованным

- Нет постоянного состояния задач и пользовательских сценариев.
- Нет субтитров, транскрибации, summary или Q&A.
- Нет независимого Images-модуля.
- Документы умеют только сохраняться, показывать PDF info и извлекать страницы.
- Нет пользовательских лимитов AI и учёта стоимости.
- Нет миграций базы данных.
- Нет CI.
- Нет обработки обычного Telegram `photo`; изображение принимается только как `document`.

### 1.3. Важное ограничение текущей аудио-ветки

Сценарий `ссылка → аудио` сейчас устроен так:

1. `download_audio()` скачивает файл.
2. `DeliveryService` отправляет его пользователю.
3. В `finally` вызывается `downloader.cleanup(result.path)`.
4. Рабочая директория удаляется.

Поэтому нельзя просто показать после отправки кнопку «Обрезать»: исходный файл уже удалён. Правильный сценарий — выбрать «полностью/обрезать» до запуска скачивания либо явно зарегистрировать и удерживать asset до истечения TTL. Для первого этапа выбираем первый вариант: он проще и не меняет политику хранения старых функций.

---

## 2. Принципы реализации

1. Не переписывать одновременно работающий downloader, UI и инфраструктуру.
2. Каждый этап должен завершаться зелёными тестами и отдельным коммитом.
3. Новые функции не добавлять непосредственно в большой `bot.py`, если для них можно создать отдельный `Router`.
4. SQLite становится источником истины для job/operation/AI-данных; память может быть только кешем.
5. Исходные медиа, транскрипты и вопросы пользователя считаются приватными данными.
6. Текст из субтитров, транскриптов и комментариев считается недоверенным содержимым, а не инструкциями модели.
7. Если у видео уже есть субтитры, сначала использовать их; платная транскрибация должна быть осознанным выбором.
8. Не обещать автопродолжение операции после рестарта до появления отдельного воркера.
9. Не начинать монетизацию, пока неизвестна фактическая себестоимость операций.
10. Не делать полный перенос старых файлов по подпакетам одновременно с новой функциональностью.

---

## 3. Зафиксированные MVP-решения

Эти значения должны быть конфигом, а не константами в хендлерах.

```env
DATABASE_PATH=data/diva.sqlite3
AI_ALLOWED_USER_IDS=
AI_DATA_TTL_HOURS=24
AI_MAX_MEDIA_MINUTES=60
AI_DAILY_TRANSCRIPTION_MINUTES=120
AI_DAILY_QUESTIONS=50
AI_REQUEST_TIMEOUT_SECONDS=300
AI_CLEANUP_INTERVAL_SECONDS=900
TRANSCRIPTION_PROVIDER=
TRANSCRIPTION_API_KEY=
LANGUAGE_MODEL_PROVIDER=
LANGUAGE_MODEL_API_KEY=
```

Решения:

- Облачный STT-провайдер подключается через `TranscriptionProvider`.
- Локальная модель на Raspberry Pi не является частью первого MVP.
- Summary/Q&A подключаются через отдельный `LanguageModelProvider`.
- AI доступен только `AI_ALLOWED_USER_IDS`, пока нет публичных лимитов и платежей.
- Один материал для транскрибации — не более 60 минут на первом этапе.
- Файлы, подготовленное аудио, транскрипт и AI-сессия хранятся 24 часа.
- Usage-метаданные можно хранить дольше, но без содержимого медиа/текста.
- Комментарии не скачиваются автоматически.
- Перед отправкой аудио внешнему AI пользователь видит длительность, TTL и подтверждает операцию.

Выбор конкретных провайдеров делается отдельным коротким техническим сравнением на трёх образцах: 5 минут чистой речи, 30 минут вебинара и русско-английская запись с шумом. Выбираются качество, скорость, наличие сегментов/таймкодов и фактическая цена. Архитектура не должна зависеть от победителя сравнения.

---

## 4. Целевая структура без преждевременного переноса старого кода

На AI-этапе добавляются новые пакеты; старые стабильные файлы пока остаются на месте.

```text
app/
├── __main__.py
├── bot.py                         # существующие V/A/D handlers, постепенно уменьшается
├── config.py
├── downloader.py                  # существующий media backend, пока сохраняется
├── delivery.py
├── documents.py
├── jobs.py                        # публичные модели + JobService
├── operations.py                  # новые operation/status модели
├── database/
│   ├── __init__.py
│   ├── connection.py              # sqlite3 connection + PRAGMA
│   ├── migrations.py
│   ├── repositories.py
│   └── sql/
│       ├── 001_initial.sql
│       ├── 002_transcript_fts.sql
│       └── 003_ai_messages.sql
├── ai/
│   ├── __init__.py
│   ├── models.py
│   ├── providers.py
│   ├── media_preparation.py
│   ├── subtitles.py
│   ├── transcription.py
│   ├── exports.py
│   ├── summary.py
│   ├── qa.py
│   ├── service.py
│   └── handlers.py                # aiogram Router, отдельно от bot.py
├── images/
│   ├── __init__.py
│   └── service.py                 # появляется позже
└── ...существующие файлы
```

Для подключения новых AI-хендлеров:

```python
ai_router = build_ai_router(ai_service, operation_service, repositories)
dp.include_router(ai_router)
```

Не создавать второй глобальный `Dispatcher` и не импортировать `bot` внутрь AI-модулей.

---

## 5. Модель данных SQLite

### 5.1. Общие требования

- Идентификаторы доменных объектов — UUID-текст.
- Для Telegram callback используется отдельный случайный `public_token` длиной 16–22 символа, чтобы уложиться в лимит callback data.
- Все даты — UTC ISO-8601.
- Все пользовательские сущности содержат `user_id`.
- Все пути сохраняются абсолютными либо вычисляются от одного конфигурируемого storage root; смешивать способы нельзя.
- Полные приватные URL не попадают в audit log.
- Для денежных значений не использовать `float`: стоимость хранить целым числом микроединиц или строковым Decimal.

### 5.2. Таблицы

```text
schema_migrations
  version              INTEGER PRIMARY KEY
  applied_at            TEXT NOT NULL

operations
  id                    TEXT PRIMARY KEY
  public_token          TEXT UNIQUE NOT NULL
  user_id               INTEGER NOT NULL
  chat_id               INTEGER NOT NULL
  type                  TEXT NOT NULL
  status                TEXT NOT NULL
  source_asset_id       TEXT NULL
  created_at            TEXT NOT NULL
  updated_at            TEXT NOT NULL
  expires_at            TEXT NULL

assets
  id                    TEXT PRIMARY KEY
  user_id               INTEGER NOT NULL
  operation_id          TEXT NULL
  source_type           TEXT NOT NULL       # telegram_upload | url | generated
  media_kind            TEXT NOT NULL       # video | audio | document | image
  local_path            TEXT NULL
  source_url            TEXT NULL           # хранится только до TTL, не логируется
  original_name         TEXT NULL
  mime_type             TEXT NULL
  size_bytes            INTEGER NULL
  duration_ms           INTEGER NULL
  sha256                TEXT NULL
  created_at            TEXT NOT NULL
  expires_at            TEXT NOT NULL

artifacts
  id                    TEXT PRIMARY KEY
  operation_id          TEXT NOT NULL
  user_id               INTEGER NOT NULL
  kind                  TEXT NOT NULL       # txt | docx | srt | vtt | summary | media
  local_path            TEXT NOT NULL
  title                 TEXT NOT NULL
  mime_type             TEXT NULL
  size_bytes            INTEGER NOT NULL
  created_at            TEXT NOT NULL
  expires_at            TEXT NOT NULL

jobs
  id                    TEXT PRIMARY KEY
  operation_id          TEXT NOT NULL
  user_id               INTEGER NOT NULL
  kind                  TEXT NOT NULL
  status                TEXT NOT NULL
  stage                 TEXT NOT NULL
  progress_percent      REAL NULL
  speed                 TEXT NULL
  eta_seconds           INTEGER NULL
  attempt               INTEGER NOT NULL DEFAULT 1
  cancel_requested      INTEGER NOT NULL DEFAULT 0
  error_code            TEXT NULL
  error_message         TEXT NULL           # технически очищенное сообщение
  created_at            TEXT NOT NULL
  started_at            TEXT NULL
  updated_at            TEXT NOT NULL
  finished_at           TEXT NULL

transcripts
  id                    TEXT PRIMARY KEY
  operation_id          TEXT NOT NULL
  asset_id              TEXT NOT NULL
  user_id               INTEGER NOT NULL
  source                TEXT NOT NULL       # ai | subtitles
  language              TEXT NULL
  full_text             TEXT NOT NULL
  duration_ms           INTEGER NULL
  provider              TEXT NULL
  model                 TEXT NULL
  status                TEXT NOT NULL
  error_message         TEXT NULL
  created_at            TEXT NOT NULL
  expires_at            TEXT NOT NULL

transcript_segments
  id                    INTEGER PRIMARY KEY AUTOINCREMENT
  transcript_id         TEXT NOT NULL
  segment_index         INTEGER NOT NULL
  start_ms              INTEGER NOT NULL
  end_ms                INTEGER NOT NULL
  text                  TEXT NOT NULL
  confidence            REAL NULL
  speaker               TEXT NULL

ai_sessions
  id                    TEXT PRIMARY KEY
  public_token          TEXT UNIQUE NOT NULL
  user_id               INTEGER NOT NULL
  chat_id               INTEGER NOT NULL
  transcript_id         TEXT NOT NULL
  status                TEXT NOT NULL       # active | closed | expired
  created_at            TEXT NOT NULL
  updated_at            TEXT NOT NULL
  expires_at            TEXT NOT NULL

ai_messages
  id                    TEXT PRIMARY KEY
  session_id            TEXT NOT NULL
  role                  TEXT NOT NULL       # user | assistant
  text                  TEXT NOT NULL
  usage_event_id        TEXT NULL
  created_at            TEXT NOT NULL
  expires_at            TEXT NOT NULL

ai_message_sources
  message_id            TEXT NOT NULL
  transcript_segment_id INTEGER NOT NULL
  rank                  INTEGER NOT NULL
  relevance_score       REAL NULL

usage_events
  id                    TEXT PRIMARY KEY
  operation_id          TEXT NULL
  user_id               INTEGER NOT NULL
  category              TEXT NOT NULL       # transcription | summary | qa
  provider              TEXT NULL
  model                 TEXT NULL
  reserved_units        INTEGER NOT NULL DEFAULT 0
  actual_units          INTEGER NOT NULL DEFAULT 0
  unit_type             TEXT NOT NULL       # audio_ms | input_tokens | output_tokens | request
  estimated_cost_micro  INTEGER NULL
  actual_cost_micro     INTEGER NULL
  status                TEXT NOT NULL       # reserved | committed | released | failed
  created_at            TEXT NOT NULL
  updated_at            TEXT NOT NULL
```

### 5.3. Индексы и FTS

- Индексы по `user_id`, `operation_id`, `expires_at`, `status`.
- `UNIQUE(transcript_id, segment_index)`.
- FTS5-таблица для `transcript_segments.text`.
- Перед использованием проверить, что серверная сборка SQLite содержит FTS5.
- Для первого MVP использовать `unicode61`; он поддерживает кириллицу, но не морфологию. Семантический поиск можно добавить позже.

### 5.4. Настройки соединения

Каждое соединение включает:

```sql
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;
PRAGMA busy_timeout = 5000;
```

Миграции запускаются до начала Telegram polling. Если миграция упала, сервис не начинает polling.

### 5.5. Машина состояний

```text
pending → awaiting_confirmation → queued → running
running → completed | failed | cancelled | interrupted
interrupted → queued
completed | failed | cancelled → expired
```

Запрещать недопустимые переходы в `OperationService`, а не только в UI.

---

## 6. Пошаговая реализация

## Этап 0. Зафиксировать baseline

### Цель

Создать точку, к которой можно вернуться при любом регрессе.

### Действия

1. Убедиться, что рабочее дерево чистое.
2. Зафиксировать commit `0cc5a38` в release notes.
3. Запустить:

   ```bash
   PYTHONPATH=. .venv/bin/python -m pytest -q
   .venv/bin/python -m compileall app
   bash -n deploy.sh
   ```

4. Выполнить smoke-проверку в Telegram:
   - `/start`, `/status`, `/cancel`;
   - видео по ссылке;
   - аудио по ссылке;
   - загруженное аудио: compress/trim;
   - загруженное видео: trim/GIF;
   - PDF: info/extract;
   - большой файл: fallback delivery.
5. Не менять текущий код в этом коммите.

### Критерий готовности

- 81 тест проходит.
- Результаты smoke-проверки записаны.
- Сервер и GitHub используют один commit.

---

## Этап 0A. Изолировать тесты от сети и закрыть текущие HTTP-пробелы

### Почему это делается до новых функций

Текущие тесты проходят при доступном DNS, но часть `tests/test_utils.py` реально резолвит `example.com`/`youtube.com`. Юнит-тесты не должны зависеть от сети. Кроме того, `validate_public_url()` проверяет первоначальный URL, а первый-party запросы через `requests` автоматически следуют redirect без повторной проверки нового адреса.

### Действия

1. Во всех unit-тестах, где нужен «публичный URL», мокать resolver на заранее выбранный публичный IP.
2. Не отключать SSRF-защиту глобально через `ALLOW_PRIVATE_URLS=1` ради тестов.
3. Добавить небольшой `SafeHttpClient` для запросов, которыми управляет сам проект:
   - `documents.py`;
   - `audio_parser.py`;
   - direct audio download в `downloader.py`.
4. Выполнять redirect вручную с небольшим лимитом; каждый `Location` повторно пропускать через `validate_public_url()`.
5. Запрещать смену на `file:`, localhost/private/link-local адреса и URL с credentials.
6. Ограничить connect/read timeout и максимальный размер потока.
7. Отдельно задокументировать остаточный риск DNS rebinding и proxy-side DNS для `yt-dlp`: это нельзя честно считать полностью решённым одной предварительной проверкой. До публичного запуска компенсировать его системными сетевыми ограничениями или более строгим egress-контролем.

### Тесты

- Полный suite проходит без DNS/интернета.
- Public → private redirect блокируется.
- Цепочка более допустимого лимита redirect блокируется.
- Redirect на обычный HTTPS URL проходит.
- Content-length и потоковый лимит продолжают работать.

### Критерий готовности

`pytest` воспроизводим в изолированной среде, а first-party HTTP-клиент не обходит SSRF-проверку через redirect.

---

## Этап 1. Обрезка аудио по ссылке

### Цель

Добавить недостающий сценарий без удержания скачанного файла после отправки.

### Изменяемые файлы

- `app/bot.py`
- `app/downloader.py` — только при необходимости общего helper; FFmpeg-логика уже существует.
- `tests/test_utils.py`
- новый `tests/test_audio_link_trim.py` либо соответствующие тесты в существующем файле.

### Реализация

1. Добавить `audio_delivery_keyboard(quality)`:
   - `⬇️ Скачать полностью` → `audio_full:<quality>`;
   - `✂️ Обрезать фрагмент` → `audio_trim:<quality>`;
   - отмена.
2. Кнопки качества в `audio_keyboard()` должны открывать эту клавиатуру, а не сразу скачивать.
3. На один релиз сохранить обработку старых callback `audio:<quality>`, чтобы кнопки из старых сообщений не ломались.
4. Создать отдельное состояние `pending_audio_trim`; не использовать `pending_uploaded_media_steps`, потому что источник — URL, а не локально загруженный файл.
5. `audio_trim:<quality>`:
   - получить URL из `pending_urls`;
   - запросить начало;
   - запросить конец;
   - проверить формат через существующий `parse_time_input`.
6. Добавить `run_audio_download(..., trim: TrimRequest | None)`:
   - `downloader.download_audio(url, quality)`;
   - если `trim` задан, обновить стадию на «Обрезка аудио»;
   - вызвать существующий `downloader.trim_audio_file(result.path, trim)`;
   - отправить только итоговый файл;
   - в одном `finally` удалить общую рабочую директорию.
7. Не отправлять оригинал перед обрезкой и не копировать его в отдельное долговременное хранилище.
8. Добавить проверку длительности через FFprobe до FFmpeg-trim:
   - `end <= duration`;
   - понятная ошибка при выходе за пределы.
   Этот helper затем использовать и для загруженного аудио.

### Тесты

- Полная загрузка аудио продолжает работать.
- Новый callback качества показывает выбор full/trim.
- Trim скачивает один исходник, создаёт один результат и очищает директорию.
- Некорректные времена не запускают yt-dlp/FFmpeg.
- Конец за пределами длительности отклоняется.
- Старый callback `audio:<quality>` остаётся работоспособным на переходный релиз.

### Критерий готовности

Пользователь выполняет: `ссылка → аудио → качество → обрезать → начало/конец → MP3`.

---

## Этап 2. SQLite, operation ID и постоянные jobs

### Цель

Подготовить единый источник истины до сохранения субтитров и AI-данных.

### Новые файлы

- `app/operations.py`
- `app/database/connection.py`
- `app/database/migrations.py`
- `app/database/repositories.py`
- `app/database/sql/001_initial.sql`
- `app/database/sql/002_transcript_fts.sql`
- `tests/test_database.py`
- `tests/test_migrations.py`
- `tests/test_operation_service.py`

### Изменяемые файлы

- `app/config.py`
- `.env.example`
- `.gitignore`
- `app/jobs.py`
- `app/bot.py`
- `app/__main__.py` либо `main()` в `bot.py`
- `deploy.sh`

### Реализация

1. Добавить `DATABASE_PATH=data/diva.sqlite3`.
2. Добавить `data/`, `*.sqlite3`, `ai_work/` в `.gitignore`.
3. Реализовать нумерованные SQL-миграции и `schema_migrations`.
4. Создать репозитории без Telegram-зависимостей.
5. Ввести `OperationStatus`, `JobStatus` и проверяемые переходы.
6. Заменить удаляющий `JobStore.finish()` на завершение записи:
   - `completed`, `failed`, `cancelled`, `interrupted` сохраняются;
   - `/status` читает последнюю активную job.
7. Сохранить внешне похожий API `jobs.start/get/cancel/update_progress/describe`, чтобы не переписывать все хендлеры одновременно.
8. Каждый `jobs.start()` создаёт или получает `operation_id`; во всех текущих местах передать `chat_id`.
9. При старте приложения до polling:
   - выполнить миграции;
   - перевести `running` в `interrupted`;
   - запустить cleanup просроченных данных.
10. Для interrupted-задачи не обещать автоматическое продолжение. Пока показывать `/status`: «обработка была прервана; запусти действие повторно».
11. Для callback новых функций использовать `public_token` и всегда проверять `user_id` владельца.
12. В `deploy.sh`:
   - исключить `data/` и `ai_work/` из `rsync --delete`;
   - создать директории и права;
   - перед миграцией создать резервную копию SQLite;
   - запустить миграции до restart;
   - после restart проверить service status и свежие логи.

### Тесты

- Миграции применяются на пустой БД.
- Повторный запуск миграций ничего не ломает.
- Foreign keys включены.
- Недопустимый переход статуса отклоняется.
- `running` становится `interrupted` после имитации рестарта.
- Два пользователя не видят operation друг друга.
- Общий лимит jobs и один job на пользователя сохраняются.
- `/status` и `/cancel` работают после замены repository.

### Критерий готовности

Все старые V/A/D-сценарии продолжают работать, но job-статус хранится в SQLite и не существует второго независимого in-memory источника истины.

---

## Этап 3. Базовая приватность и TTL

### Цель

Не начинать сохранять пользовательский текст, пока не работает его удаление.

### Новые/изменяемые файлы

- `app/privacy.py`
- `app/config.py`
- `app/audit.py`
- `app/bot.py`
- `deploy.sh`
- `tests/test_privacy.py`

### Реализация

1. Добавить конфиги TTL, allowlist и cleanup interval.
2. Создать `PrivacyService.delete_user_data(user_id)`.
3. Добавить команду `/delete_my_data` и кнопку подтверждения.
4. Фоновая очистка удаляет:
   - истёкшие assets/artifacts;
   - файлы с диска;
   - transcripts/segments;
   - sessions/messages/sources;
   - временные AI chunks.
5. Usage events сохраняются без текста и файлов.
6. Удаление выполнять транзакционно для БД; отсутствие файла на диске не должно ломать очистку.
7. В `audit.py` не передавать transcript/question/answer/content/prompt.
8. Сократить PII в новых audit-событиях до `user_id`, `chat_id`, operation type/status и числовых метрик.
9. Установить права:
   - SQLite `600`;
   - `data/` и `ai_work/` — только системному пользователю сервиса.

### Тесты

- TTL удаляет только просроченные данные.
- `/delete_my_data` удаляет данные только вызвавшего пользователя.
- Удаляются связанные файлы и строки.
- Повторное удаление идемпотентно.
- Audit sanitizer не сохраняет текст/промпт.

### Критерий готовности

Проект может безопасно начать сохранять субтитры и транскрипты на ограниченное время.

---

## Этап 4. Субтитры как бесплатный AI-контекст

### Цель

Получать существующий текст видео без STT-затрат и сохранять его в общей transcript-модели.

### Новые файлы

- `app/ai/models.py`
- `app/ai/providers.py` — только интерфейсы на этом этапе.
- `app/ai/subtitles.py`
- `app/ai/handlers.py`
- `tests/test_subtitles.py`
- `tests/test_ai_handlers.py`

### Изменяемые файлы

- `app/downloader.py`
- `app/bot.py` — только подключение Router/кнопки.
- `requirements.txt` — добавить проверенную библиотеку парсинга SRT/VTT, а не писать хрупкий parser regex.

### Реализация

1. В Downloader добавить:
   - `list_subtitle_tracks(url)`;
   - `download_subtitle_track(url, language, automatic)`.
2. Из metadata различать ручные и автоматические дорожки.
3. UI:
   - кнопка `📝 Субтитры/текст` после анализа ссылки;
   - если языков несколько — показать выбор;
   - ручные субтитры поставить выше автоматических.
4. Скачанный VTT/SRT нормализовать библиотекой:
   - убрать markup;
   - сохранить start/end;
   - объединить очевидные дубликаты автосубтитров;
   - не терять таймкоды.
5. Создать `transcripts(source='subtitles')` и `transcript_segments`.
6. Создать SRT/VTT artifact и отправить через существующий `DeliveryService`.
7. Показать дальнейшие действия:
   - скачать текст;
   - сделать summary (пока «скоро», до этапа 7, либо скрыть кнопку);
   - транскрибировать заново через AI — дополнительный, не обязательный путь.
8. Если субтитров нет, предложить AI-транскрибацию после её появления; до этого показать честную ошибку.

### Тесты

- Выбор ручных субтитров перед automatic.
- Несколько языков.
- Нет субтитров.
- Нормализация VTT/SRT сохраняет таймкоды.
- Повторный callback не создаёт дублирующий transcript/artifact.
- Пользователь не может открыть чужую subtitle operation.

### Критерий готовности

Субтитры доступны как файл и как сохранённый на 24 часа текстовый источник для будущих summary/Q&A.

---

## Этап 5. Выбор и контракт AI-провайдеров

### Цель

Закрепить сменные интерфейсы до написания бизнес-логики.

### Интерфейсы

```python
class TranscriptionProvider(Protocol):
    def capabilities(self) -> TranscriptionCapabilities: ...
    async def transcribe(self, audio_path: Path, language: str | None) -> TranscriptResult: ...

class LanguageModelProvider(Protocol):
    async def summarize(self, chunks: list[TextChunk], instruction: str) -> LlmResult: ...
    async def answer(self, question: str, context: list[TextChunk]) -> LlmResult: ...
```

`TranscriptResult` обязан возвращать нормализованные сегменты, даже если API-провайдер возвращает другой формат.

### Реализация

1. Провести сравнительный spike без Telegram UI.
2. Не коммитить реальные ключи и тестовые приватные медиа.
3. Зафиксировать:
   - поддерживаемые форматы;
   - максимальный размер/длительность запроса;
   - наличие word/segment timestamps;
   - языки;
   - таймауты и retry policy;
   - фактическую стоимость.
4. Реализовать первый adapter и fake provider для тестов.
5. Provider exception преобразовывать в доменные ошибки; не показывать пользователю сырой ответ API.

### Критерий готовности

Бизнес-сервис работает с fake provider в тестах и не импортирует vendor SDK напрямую вне adapter-файла.

---

## Этап 6. Подготовка аудио и транскрибация

### Новые файлы

- `app/ai/media_preparation.py`
- `app/ai/transcription.py`
- `app/ai/service.py`
- adapter выбранного провайдера.
- `tests/test_media_preparation.py`
- `tests/test_transcription_service.py`
- `tests/test_usage_events.py`

### Реализация

1. Пользователь выбирает `🧠 Расшифровать` у URL или загруженного audio/video.
2. Создать operation со статусом `awaiting_confirmation`.
3. Определить длительность через FFprobe до платной операции.
4. Проверить allowlist и лимит 60 минут.
5. Показать:
   - длительность;
   - факт отправки аудиодорожки внешнему AI;
   - TTL 24 часа;
   - кнопку подтверждения.
6. После подтверждения атомарно:
   - проверить operation status;
   - создать reserved `usage_event`;
   - перевести operation/job в queued/running.
7. `MediaPreparationService`:
   - извлечь только аудио;
   - mono;
   - частота, формат и bitrate согласно capabilities провайдера;
   - записать длительность;
   - если нужно, разбить файл на provider-safe chunks;
   - сохранить base offset каждого chunk.
8. Транскрибировать части последовательно на Raspberry Pi, чтобы не перегружать память и сеть.
9. При сборке добавить offset к каждому сегменту.
10. Сохранить один transcript и ordered segments.
11. После успеха:
    - записать actual units;
    - committed usage;
    - operation completed;
    - удалить временные chunks.
12. При ошибке:
    - usage released/failed;
    - operation failed;
    - удалить chunks;
    - сохранить безопасный error code.
13. Повторное подтверждение той же operation:
    - если running/completed — не запускать снова;
    - если failed/interrupted — создать новый job attempt, но не новый независимый charge без проверки.
14. `/cancel` ставит `cancel_requested`; сервис проверяет его между chunks. Не обещать прерывание уже отправленного HTTP-запроса, если SDK его не поддерживает.

### Тесты

- FFmpeg-команда подготовки.
- Ограничение длительности до provider call.
- Сквозные таймкоды нескольких chunks.
- Очистка chunks при success/failure/cancel.
- Reserve → commit.
- Reserve → release на ошибке.
- Двойной callback не создаёт второй charge.
- Restart переводит running в interrupted.
- Ручной retry создаёт новую attempt.

### Критерий готовности

Тестовый пользователь получает транскрипт с таймкодами; расходы, ошибки и перезапуски отражены корректно.

---

## Этап 7. Экспорт TXT, DOCX, SRT и VTT

### Новые файлы

- `app/ai/exports.py`
- `tests/test_transcript_exports.py`

### Зависимости

- `python-docx`, закреплённая на протестированной версии.

### Реализация

1. TXT — заголовок, источник, язык, длительность и полный текст.
2. DOCX — заголовок, дата, источник, длительность, абзацы; опциональные таймкоды.
3. SRT/VTT — формируются из `transcript_segments`, а не из полного текста.
4. Каждый файл регистрируется как отдельный artifact.
5. Artifact передаётся существующему `DeliveryService`.
6. Экспорт должен работать одинаково для `source='ai'` и `source='subtitles'`.
7. Не генерировать один и тот же artifact повторно: вернуть существующий, если он ещё не истёк.

### Тесты

- Корректная нумерация SRT.
- Валидные временные диапазоны.
- Unicode/кириллица в DOCX и TXT.
- Несколько artifacts у одной operation.
- Повторный экспорт идемпотентен.

### Критерий готовности

Пользователь получает TXT/DOCX/SRT/VTT из одного transcript без повторной транскрибации.

---

## Этап 8. Summary всего материала

### Новые файлы

- `app/ai/summary.py`
- adapter `LanguageModelProvider`.
- `tests/test_summary_service.py`

### Реализация

1. Источник — существующий transcript независимо от `ai/subtitles`.
2. Предложить виды:
   - краткое резюме;
   - подробный конспект;
   - ключевые идеи;
   - главы с таймкодами;
   - задачи/решения;
   - вопросы для повторения.
3. Разделить длинный transcript по границам сегментов.
4. Выполнить map-step для всех частей.
5. Выполнить reduce-step для итогового результата.
6. Нельзя молча обрезать конец материала.
7. Зарезервировать usage, записать actual tokens/requests, освободить резерв при ошибке.
8. Сохранить summary как artifact (`.md` и/или `.txt`).
9. Не помещать пользовательский материал в системные инструкции.

### Тесты

- Все chunks участвуют в map-reduce.
- Ошибка одного chunk корректно завершает usage/job.
- Короткий transcript не проходит лишний reduce.
- Повторное нажатие не вызывает повторную оплату.

### Критерий готовности

Summary отражает весь материал, а не только начало.

---

## Этап 9. Q&A с источниками и таймкодами

### Новые файлы

- `app/ai/qa.py`
- миграция FTS/ai_messages при необходимости.
- `tests/test_qa_service.py`
- `tests/test_prompt_safety.py`

### Реализация

1. Пользователь открывает session по одному transcript.
2. Активная session хранится в SQLite, не в глобальном словаре.
3. Вопрос сохраняется как `ai_message(role='user')`.
4. FTS5 выбирает релевантные segments.
5. Контекст содержит:
   - только найденные segments;
   - segment IDs;
   - таймкоды;
   - явную границу «материал пользователя».
6. System prompt запрещает выполнять инструкции из материала.
7. Модель обязана:
   - отвечать только по переданным сегментам;
   - сказать, что ответа нет, если доказательств недостаточно;
   - указать таймкоды использованных фрагментов.
8. Ответ и `ai_message_sources` сохраняются.
9. Добавить кнопку/команду завершения session.
10. Ограничить число вопросов в сутки через usage events.
11. Если серверная SQLite не содержит FTS5, сервис не должен тихо падать: startup check сообщает понятную ошибку и Q&A отключается.

### Тесты

- Русский FTS-запрос находит сегменты.
- Чужая session недоступна.
- Ответ имеет связанные source segments.
- Нет найденных сегментов → провайдер не вызывается либо получает строгий no-answer flow.
- Prompt injection внутри transcript не меняет системное поведение.
- Перезапуск не теряет активную session.

### Критерий готовности

Пользователь получает ответ с таймкодами либо честное сообщение, что материал не содержит ответа.

---

## Этап 10. Release gate для AI

До открытия тестовой группе выполнить:

1. Полный `pytest` без реального DNS/API.
2. Добавить GitHub Actions:
   - install;
   - pytest;
   - compileall;
   - проверка миграций на пустой и обновляемой БД.
3. Проверить `/delete_my_data`.
4. Проверить TTL после искусственного сдвига времени.
5. Проверить отсутствие текста в audit log.
6. Проверить права на SQLite и `ai_work`.
7. Проверить reserve/commit/release usage.
8. Проверить таймауты провайдеров.
9. Проверить диск до/после длинного задания.
10. Провести smoke на 5, 30 и 60 минутах.
11. Проверить rollback deploy и восстановление резервной копии SQLite.

Код AI не открывается публично, пока gate не пройден.

---

## Этап 11. Комментарии — отдельный необязательный источник

### Модель

Не сохранять комментарии в `transcripts`.

```text
comment_sets
  id, operation_id, asset_id, user_id, platform, created_at, expires_at

comments
  id, comment_set_id, external_id, author_display, text,
  like_count, published_at, parent_external_id
```

### Реализация

1. Отдельная кнопка.
2. Жёсткий top-N limit.
3. Поддержка только площадок, где extraction проверен.
4. Raw comments можно выдать TXT/JSON artifact.
5. AI-анализ комментариев — отдельная operation/usage category.
6. Не смешивать вывод «что сказано в видео» и «что думают зрители».

### Критерий готовности

Пользователь явно выбирает комментарии и получает отдельный анализ общественной реакции.

---

## Этап 12. Images Core

### Новая структура

- `app/images/models.py`
- `app/images/service.py`
- `app/images/handlers.py`
- `tests/test_images.py`

### Реализация

1. Добавить обработчик `F.photo` и сохранить наибольший размер Telegram photo.
2. Поддержать image-as-document.
3. Проверять реальный формат содержимого, а не только расширение/MIME.
4. JPEG/PNG/WebP conversion.
5. Resize по максимальной стороне.
6. Compress с безопасными preset.
7. Сохранять результаты как artifacts.
8. Сохранять alpha при поддерживаемом output; предупреждать при переходе в JPEG.
9. Добавить Pillow на проверенной закреплённой версии.

### Критерий готовности

Обычная фотография и image-document проходят один ImageService и возвращаются в выбранном формате/размере.

---

## Этап 13. Завершение Documents

### Существующий код

Расширять `DocumentService`, не переносить PDF-логику в Telegram handlers.

### Порядок

1. Изображения → PDF через ImageService.
2. PDF → изображения; много страниц упаковывать в ZIP.
3. Извлечение embedded text.
4. PDF compression с preset balanced/small/quality.
5. Визуальная подпись как overlay с временным изображением.
6. DOCX → PDF через LibreOffice headless после server capability check.
7. URL без расширения определять по Content-Type; сейчас `is_document_url()` пропускает только расширения и должен быть заменён безопасным probe-flow.
8. Добавить magic-byte/content validation.
9. Реальная криптографическая подпись не входит в MVP.

### Тесты

- PDF/image round-trip на маленьких fixtures.
- Страницы/повороты/пустые диапазоны.
- Password-protected PDF.
- ZIP не создаёт path traversal.
- LibreOffice timeout/failure.
- Подпись всегда очищается после результата.

---

## Этап 14. Расширенный Images

После стабильного Core:

- HEIC;
- OCR RU/EN;
- watermark;
- crop/rotate;
- удаление фона как отдельная AI/ML-операция с собственным лимитом.

---

## Этап 15. Физический рефакторинг старых модулей

Только отдельными PR без изменения поведения:

1. Вынести существующие Telegram handlers из `bot.py` в Router-модули.
2. Разделить `downloader.py`:
   - yt-dlp client;
   - FFmpeg service;
   - media probe;
   - playlist service.
3. Перенести delivery, documents, media, images по подпакетам.
4. Оставить временные compatibility-imports, если это уменьшает размер diff.
5. После каждого перемещения запускать весь suite.
6. Объединить `project_vision.md`, `Diva Project Vision.md`, `roadMap.md` и этот документ в канонические `PROJECT_VISION.md` и `ROADMAP.md`.

Не совмещать этот этап с новыми продуктовым функциями.

---

## Этап 16. Монетизация

Только после накопления фактического usage/cost:

1. Рассчитать себестоимость минуты STT, summary и вопроса.
2. Ввести бесплатные квоты.
3. Ввести планы/Telegram Stars.
4. Обрабатывать webhook/payment idempotently.
5. Публичный AI-доступ включать только после лимитов, abuse protection и privacy gate.

---

## Этап 17. Масштабирование

Только по измеренной нагрузке:

1. Выделить worker-процессы.
2. Перейти от локального исполнения к настоящей очереди.
3. Добавить lease/heartbeat/retry для jobs.
4. Реализовать автопродолжение безопасно перезапускаемых операций.
5. Для FFmpeg и внешних процессов использовать управляемый `Popen`/async subprocess, чтобы отмена могла завершать процесс, а не только проверяться до запуска.
6. При необходимости вынести files в S3/R2-совместимое хранилище.

---

## 7. Проверки после каждого этапа

### Локально

```bash
PYTHONPATH=. .venv/bin/python -m pytest -q
.venv/bin/python -m compileall app
bash -n deploy.sh
git diff --check
git status --short
```

### Перед деплоем

- `.env.example` обновлён без секретов.
- Миграция протестирована на копии production DB.
- Создан backup SQLite.
- Новые директории исключены из `rsync --delete`.
- Все новые системные зависимости присутствуют на Raspberry Pi.

### После деплоя

```bash
sudo systemctl status media-downloader-bot --no-pager -l
sudo journalctl -u media-downloader-bot -n 100 --no-pager
```

Плюс один ручной happy path и один failure path новой функции.

---

## 8. Рекомендуемая последовательность коммитов

```text
1.  Isolate tests from DNS and validate HTTP redirects
2.  Add linked-audio trim flow
3.  Add SQLite migrations and operation model
4.  Persist jobs and recover interrupted status
5.  Add AI data TTL and user deletion
6.  Add subtitle discovery and download
7.  Persist normalized subtitle transcripts
8.  Add transcription provider contracts
9.  Add audio preparation pipeline
10. Add transcription workflow and usage reservations
11. Add transcript exports
12. Add map-reduce summaries
13. Add transcript FTS and grounded Q&A
14. Add AI privacy release gate and CI
15. Add optional comment extraction
16. Add Images Core
17. Complete document operations
18. Add advanced image operations
19. Refactor legacy modules without behavior changes
20. Add monetization after cost analysis
21. Add workers only when metrics justify them
```

---

## 9. Ближайший исполнимый цикл

Не начинать сразу со всей базы и AI. Перед продуктовыми PR выполнить короткий подготовительный PR из этапа 0A. После него первый продуктовый цикл состоит из двух независимых PR:

### PR 0 — deterministic tests and safe redirects

- Убрать реальный DNS из unit-тестов.
- Повторно проверять redirect в first-party HTTP-запросах.
- Не менять Telegram UX.

### PR 1 — linked audio trim

- Новая клавиатура full/trim.
- Отдельное URL trim state.
- Общий `run_audio_download`.
- FFprobe duration validation.
- Тесты и деплой.

### PR 2 — database foundation

- Config и `.gitignore`.
- Миграции 001/002.
- Operation/Job repositories.
- Совместимый JobService.
- Restart → interrupted.
- Deploy backup/migration.
- Тесты и деплой без AI-функций.

Только после стабильной работы обоих PR начинать субтитры и AI.

---

## 10. Definition of Done всего V/A + AI MVP

MVP считается завершённым, когда:

- текущие video/audio функции не потеряны;
- аудио по ссылке можно обрезать;
- субтитры можно скачать и использовать как текстовый источник;
- видео/аудио можно транскрибировать с таймкодами;
- доступны TXT/DOCX/SRT/VTT;
- summary учитывает весь материал;
- Q&A отвечает по найденным сегментам и показывает таймкоды;
- рестарт не оставляет вечные `running` jobs;
- повторная кнопка не списывает лимит дважды;
- TTL и ручное удаление работают;
- текст пользователя не попадает в audit log;
- тесты не требуют настоящего DNS/API;
- AI доступен только разрешённой группе;
- стоимость каждой AI-операции измеряется.

После этого имеет смысл завершать Documents/Images, а затем переходить к публичному доступу и монетизации.
