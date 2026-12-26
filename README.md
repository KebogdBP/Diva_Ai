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
6. [`SECURITY.md`](SECURITY.md) — модель угроз, защитные границы и реакция на инциденты.

Артефакты текущей фазы:

- [`docs/product/user-flows.md`](docs/product/user-flows.md);
- [`docs/product/capability-catalog.md`](docs/product/capability-catalog.md);
- [`docs/product/metrics-and-limits.md`](docs/product/metrics-and-limits.md);
- [`docs/adr/0001-modular-monolith.md`](docs/adr/0001-modular-monolith.md).
- [`docs/adr/0002-sqlite-and-migrations.md`](docs/adr/0002-sqlite-and-migrations.md).
- [`docs/adr/0003-aiogram-telegram-adapter.md`](docs/adr/0003-aiogram-telegram-adapter.md).
- [`docs/adr/0004-streamed-artifact-platform.md`](docs/adr/0004-streamed-artifact-platform.md).
- [`docs/adr/0005-managed-media-toolchain.md`](docs/adr/0005-managed-media-toolchain.md).
- [`docs/adr/0006-sqlite-durable-execution.md`](docs/adr/0006-sqlite-durable-execution.md).
- [`docs/adr/0007-transcription-provider-and-exports.md`](docs/adr/0007-transcription-provider-and-exports.md).
- [`docs/adr/0008-grounded-knowledge-and-responses-api.md`](docs/adr/0008-grounded-knowledge-and-responses-api.md).
- [`docs/adr/0009-bounded-pillow-image-module.md`](docs/adr/0009-bounded-pillow-image-module.md).
- [`docs/adr/0010-bounded-local-document-toolchain.md`](docs/adr/0010-bounded-local-document-toolchain.md).
- [`docs/adr/0011-integer-credit-ledger-and-telegram-stars.md`](docs/adr/0011-integer-credit-ledger-and-telegram-stars.md).
- [`docs/adr/0012-versioned-advanced-ai-routing.md`](docs/adr/0012-versioned-advanced-ai-routing.md).
- [`docs/adr/0013-measured-single-host-operations.md`](docs/adr/0013-measured-single-host-operations.md).
- [`docs/adr/0014-bounded-direct-chat.md`](docs/adr/0014-bounded-direct-chat.md).
- [`docs/adr/0015-layered-admission-and-runtime-sandbox.md`](docs/adr/0015-layered-admission-and-runtime-sandbox.md).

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

Основной пользовательский сценарий работает без знания команд: пользователь отправляет ссылку,
бот предлагает кнопки «Скачать видео» и «Скачать MP3», затем предлагает выбрать видео
480p/720p/1080p или MP3 128/192/320 kbps. Если ссылка явно относится к плейлисту, аудиоменю
дополнительно предлагает скачать его целиком: Diva проверяет границы безопасного плейлиста,
сохраняет порядок и оригинальные названия треков и отправляет один ZIP с MP3. Для медиаплатформ
используется отдельный
`MEDIA_PROXY_URL`, поэтому только `yt-dlp`, а не весь сервер, выходит через разрешённый маршрут.
Загрузчик применяет bounded playlist/size limits, retries, concurrent fragments и совместимые
fallback-форматы из проверенной логики предыдущего DIVA. После загрузки video/audio-файла бот
показывает подходящие действия. Постоянная клавиатура содержит отдельную кнопку разговора с Diva,
подсказки по ссылке, файлу, статусу и помощи. В личном чате обычный текст открывает прямой AI-диалог.
В группе можно просто нажать «Ответить» на любое сообщение Diva и написать вопрос: reply безопасно
открывает прямой диалог без команды и без повторного ввода `@idivaibot`. Альтернативная точка
входа — `/diva` из меню; selective `ForceReply` позволяет дальше просто отвечать Diva. Однострочный
вариант `/diva вопрос` отвечает сразу; `/newchat` очищает контекст, `/endchat` завершает разговор.
Команды `/start`, `/help`, `/status`, `/cancel`, `/link`, `/video`, `/audio`, `/diva`, `/newchat`
и `/endchat` публикуются в меню Telegram.
Команды `/vdownload URL` и `/adownload URL` также сначала показывают соответствующее меню
качества; автоматического скачивания с неявным качеством в пользовательском интерфейсе нет.
Имя готового видео или аудио берётся из оригинального названия материала. MP4 отправляется как
видео с Telegram-плеером и превью. Для загруженного аудио доступны MP3, WAV, M4A, FLAC, OGG и
OPUS; для видео — MP4, WebM, MOV и MKV без изменения пропорций. Все результаты сначала
отправляются через соответствующий Telegram-плеер; если Bot API конкретного клиента отклоняет
контейнер, используется безопасная доставка документом. Кнопка «Добавить обложку» принимает
JPEG/PNG/WebP и встраивает изображение в метаданные нового MP3 или MP4, не изменяя оригинал.

Входные файлы потоково проверяются, сохраняются в приватный workspace и связываются с
идемпотентной operation; результат автоматически доставляется в тот же чат. При использовании
локального Telegram Bot API переменная `TELEGRAM_LOCAL_FILES_ROOT` указывает на host-каталог,
смонтированный в контейнер как `/var/lib/telegram-bot-api`: приложение читает файл локально, не
формируя URL с токеном. Запуск выполняет миграции SQLite до начала long polling, запускает durable
media workers и TTL cleanup и всегда закрывает фоновые задачи и HTTP-сессию бота при остановке.
Принятая медиаоперация остаётся в SQLite-очереди при рестарте; `/cancel` останавливает как
ожидающую, так и активную job. После окончательного сбоя бот отправляет пользователю безопасное
сообщение вместо молчания или технического traceback.

Начальные файловые лимиты настраиваются переменными из `.env.example`: 100 MiB для Telegram,
500 MiB для HTTP и минимальный резерв диска 5 GiB. Эти значения не следует увеличивать без
измерений на Raspberry Pi.

Phase 5 media engine использует системные FFmpeg/FFprobe, `aria2c` и pinned `yt-dlp`. Video и Audio можно
независимо отключить через `DIVA_VIDEO_ENABLED` и `DIVA_AUDIO_ENABLED`. Обработка публикует
нормализованный прогресс в operation events, а отдельное Telegram-сообщение показывает живую
полосу загрузки, объём, повторные попытки, обработку и завершение. YouTube явно использует Deno и
совместимый `yt-dlp-ejs` для JavaScript challenges. `aria2c` включён через
`DIVA_MEDIA_USE_ARIA2C=true`: он параллельно получает media fragments и обходит нестабильные
YouTube CDN-ответы, которые встроенный downloader иногда получает как HTTP 403. Если страница не поддерживается `yt-dlp`,
аудиозагрузка безопасно ищет явный встроенный MP3/audio URL в HTML и повторяет загрузку с Referer.
Если YouTube требует подтверждения сессии, можно указать абсолютный путь к приватному
Netscape cookie-файлу в `DIVA_YOUTUBE_COOKIES_FILE`. Файл хранится вне Git и доступен
боту на чтение и запись: `yt-dlp` сохраняет обновлённые cookies после запроса.
Cookies передаются только для YouTube-ссылок и могут со временем истечь.
После отправки ссылки Telegram предлагает видео или MP3, затем качество: 480p/720p/1080p для
видео и 128/192/320 kbps для MP3. Видео можно скачать полностью либо указать начало и конец
фрагмента в секундах, `MM:SS` или `HH:MM:SS`; обрезка выполняется FFmpeg после безопасной загрузки.

Phase 6 использует встроенную durable-очередь SQLite с atomic claim, lease/heartbeat,
exponential backoff, per-user/per-resource admission и delivery ledger. Redis сознательно отложен
до измеренной необходимости в нескольких process/host или недостаточной claim throughput.

Phase 7 добавляет subtitle-first транскрибацию, нормализованные сегменты и экспорты TXT, DOCX,
PDF, SRT и VTT. Возможность выключена по умолчанию. Для включения задаются
`DIVA_TRANSCRIPTION_ENABLED=true` и `GROQ_API_KEY` (предпочтительно) либо `OPENAI_API_KEY`; ключ
хранится только в `.env`. Длинное медиа
подготавливается FFmpeg ограниченными chunks, задача выполняется durable worker `external_ai`, а
повторный экспорт использует сохранённый transcript. Выбор провайдера и срок миграции описаны в
ADR-0007.

Для медиа-ссылки кнопка `📝 Субтитры` сначала проверяет ручные и автоматические дорожки самой
платформы через `yt-dlp`. Ручные субтитры имеют приоритет; только при полном отсутствии дорожек
скачивается аудио и запускается STT. Кнопка `💬 Комментарии` получает до 100 доступных публичных
комментариев отдельным TXT-файлом и не смешивает их с содержанием видео. Перед отправкой Diva
по умолчанию переводит текст комментариев на русский, сохраняя авторов, лайки, ссылки и emoji.
Если все AI-провайдеры временно недоступны, бот всё равно отдаёт исходный файл. Для загруженного
аудиофайла доступна одна прямая кнопка `📝 Сделать транскрипт`. После получения субтитров,
транскрипта или комментариев бот показывает единый понятный ряд действий: `🧠 Проанализировать
с AI`, `❓ Задать вопрос` и `🔄 Конвертировать`. Вопрос открывает отдельный 30-минутный диалог
строго по выбранному материалу. Конвертация сохраняет уже полученный текст без повторной загрузки
ссылки в PDF, DOCX, TXT или Markdown; она выполняется в очереди документов и не занимает слоты
скачивания или AI. Результаты AI приходят читаемым текстом прямо в чат, без внутренних ID и
JSON-файлов.

Прямой разговор и анализ материалов используют разные приоритеты провайдеров. Для разговора
первым вызывается бесплатный Groq `openai/gpt-oss-20b`, затем бесплатная квота Cloudflare Workers
AI, Gemini и только после них OpenRouter DeepSeek. История изолирована по пользователю и чату,
ограничена 20 последними сообщениями и 16 000 символов и хранится в памяти 30 минут. Перезапуск
процесса очищает её. Анализ субтитров, документов и комментариев по-прежнему предпочитает DeepSeek
и использует отдельный grounded/structured контекст.

Phase 8 добавляет четыре стиля summary, главы с вычисленными по сегментам time ranges и
grounded Q&A. Команды `/summary <transcript_id> [short|detailed|study|meeting]`,
`/chapters <transcript_id>` и `/ask <transcript_id> <вопрос>` ставят задачи в durable-очередь и
возвращают текстовый artifact со ссылками на сегменты и таймкоды. Возможность выключена по
умолчанию; для неё нужны `DIVA_KNOWLEDGE_ENABLED=true` и ключ хотя бы одного языкового AI.
Контекст, число вызовов и стоимость ограничены, данные transcript передаются модели как
недоверенный JSON, а Q&A получает только найденные сегменты. При наличии `OPENROUTER_API_KEY`
основным текстовым маршрутом становится `deepseek/deepseek-v4.1-flash`; Gemini, Groq, Cloudflare
Workers AI и OpenAI остаются fallback-маршрутами при недоступности или отклонении запроса. После готовности
транскрипта бот показывает кнопки summary, глав и вопроса, поэтому копировать внутренний ID не
требуется. Решение и обязательная
evaluation suite описаны в ADR-0008.
На сервере с ограниченным доступом к OpenRouter только этот маршрут можно направить через
`OPENROUTER_PROXY_URL`, не меняя сетевой маршрут всего приложения.

Phase 9 добавляет независимый модуль Images и команду `/image`. После загрузки изображения доступны
анализ, resize до 1280 px, сжатие, WebP, квадратная обрезка, поворот и очистка метаданных. Pillow
работает за application port; decoded pixels, dimensions и output bytes ограничены. EXIF orientation
нормализуется, alpha сохраняется в PNG/WebP и компонуется на белом при JPEG, а animated images в
базовом модуле доступны только для inspect. Подробности — ADR-0009.

Phase 10 добавляет `/document` и durable-операции PDF: split, extract, remove, reverse reorder,
страницы в PNG и визуальную подпись. DOCX/TXT преобразуются в PDF; изображения — кнопкой `В PDF`.
Для нескольких файлов доступны `/pdfmerge <artifact_id> <artifact_id> ...` и
`/imagespdf <artifact_id> ...`. pypdf, Poppler, LibreOffice, ReportLab и Pillow скрыты за
`DocumentProcessor`; page/input/output limits и проверки corrupt/encrypted/empty input обязательны.
Архитектура и visual QA описаны в ADR-0010.

Phase 11 добавляет планы, entitlements, периодические quota counters и целочисленный credit ledger.
Покупка кредитов через Telegram Stars (`XTR`) доступна командами `/plans` и `/buy <offer>` только
при `DIVA_BILLING_ENABLED=true`; до утверждения коммерческих цен флаг выключен. Payment events
append-only и идемпотентны, credits резервируются на operation и атомарно commit/release вместе с
terminal transition. План задаёт приоритет durable-очереди, но не обходит resource/per-user limits.
Support diagnostics показывает только статусы и счётчики без содержимого пользовательских файлов.
Подробности — ADR-0011.

Phase 12 добавляет команды `/ocr`, `/docunderstand`, `/doccompare`, `/docextract`, `/aiupscale`,
`/aibackground`, `/aistyle` и `/aigenerate`. OCR использует bounded local pypdf/python-docx,
Poppler и Tesseract; document/image AI проходит versioned provider router с fallback только при
временной недоступности. Все группы выключены по умолчанию (`DIVA_OCR_ENABLED`,
`DIVA_ADVANCED_DOCUMENT_AI_ENABLED`, `DIVA_ADVANCED_IMAGE_AI_ENABLED`), а внешние группы требуют
языковой provider (Gemini/Groq/Cloudflare/OpenAI) или image provider
(Cloudflare FLUX/Replicate/OpenAI).
При выключенном billing тестовый режим не требует Pro entitlement. После загрузки подходящего
изображения или документа AI-действия доступны кнопками; `/aigenerate <описание>` создаёт новое
изображение сразу, а `/aigenerate` без текста запускает понятный диалог и просит описание следующим
сообщением; ожидание можно отменить кнопкой. Генерация сначала использует Cloudflare FLUX, а
Replicate/OpenAI остаются маршрутами
для image edits и fallback. Фактические integer usage/cost rows сохраняются по operation и видны
через `/status`.
Evaluation budgets и thresholds описаны в
[`docs/product/advanced-ai-evaluation.md`](docs/product/advanced-ai-evaluation.md) и ADR-0012.

Актуальный прогресс находится в [`DEVELOPMENT_STATUS.md`](DEVELOPMENT_STATUS.md).

### Ответ пользователю от имени Diva AI

Если загрузка не удалась, бот отправляет владельцу уведомление
«🚨 Не удалось скачать материал» со ссылкой и ID чата. В личном чате с Diva AI
ответьте **именно на это уведомление** командой
`/reply Я разобралась с ошибкой. Пришлите ссылку ещё раз 💜`.
Бот доставит текст пользователю от своего имени и подтвердит отправку владельцу.
Команда доступна только аккаунту из `DIVA_TELEGRAM_SUPPORT_CHAT_ID` и только
в ответ на уведомление, которое отправил сам бот. Если пользователь заблокировал
бота, владелец получит сообщение о невозможности доставки.

При ошибке TikTok `status code 10231` бот один раз повторяет загрузку напрямую,
без настроенного медиапрокси. Для других ошибок и сайтов маршрут не меняется.

## Raspberry Pi deployment

Production process запускается отдельным systemd unit
[`deploy/systemd/diva-ai.service`](deploy/systemd/diva-ai.service). Release-код хранится в
`/srv/apps/diva-ai/releases/<git-commit>`, активная версия выбирается symlink `current`, runtime
данные остаются в `/srv/apps/diva-ai/var`, а секреты — в недоступном для Git
`/srv/apps/diva-ai/shared/.env` с mode `0600`.

Health, verified backup/restore, capacity thresholds, OpenTelemetry, SLO и rollback описаны в
[`docs/operations/scale-and-operations.md`](docs/operations/scale-and-operations.md). Безопасный
release выполняется [`deploy/release.sh`](deploy/release.sh); ежедневная проверка восстановления —
`diva-ai-backup.timer`.
