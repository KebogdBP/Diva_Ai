# Changelog

All notable changes to Diva_Ai are documented here.

## Unreleased

### Fixed

- YouTube media downloads используют проверенный в DIVA прямой маршрут и системный `aria2c`;
  неисправный selective proxy больше не блокирует страницу таймаутами, а CDN-потоки не падают
  с HTTP 403 встроенного downloader.
- Telegram-ответы больше не показывают UUID операций, внутренние capability names,
  diagnostic reference и `μ-credit`; статусы и подтверждения переписаны понятным языком Diva.
- Audio download теперь поддерживает страницы с явным встроенным MP3/audio URL, даже если сама
  страница не имеет extractor в yt-dlp; YouTube фиксированно использует Deno + `yt-dlp-ejs`.
- Cloudflare FLUX повторяет нестабильный moderation response вместо немедленного окончательного
  отказа и сохраняет multi-provider fallback для повторяющихся временных ошибок.
- `/aigenerate` без аргумента теперь не завершается скрытой validation-ошибкой: Diva просит
  описание следующим сообщением, принимает его как AI-промпт и предлагает кнопку отмены.
- AI question filter is now awaited correctly and no longer intercepts regular links before the
  download menu.

### Added

- Комментарии из YouTube и других поддерживаемых платформ по умолчанию переводятся на русский
  перед отправкой пользователю. Авторы, лайки, ссылки, emoji и структура обсуждения сохраняются;
  при недоступности всех AI-маршрутов бот безопасно отдаёт исходный файл вместо потери результата.
- Фирменный портрет Diva зарегистрирован как Telegram-стикер и сопровождает ключевые
  разговорные моменты (`/start`, помощь и приглашение описать AI-изображение).
- Живое Telegram-сообщение для durable media jobs: прогресс-бар, проценты, загруженные мегабайты,
  состояние обработки, автоматические повторы, успешное завершение и отмена.
- URL flow с четырьмя действиями: скачать видео, скачать аудио, получить субтитры/транскрипт и
  выгрузить доступные публичные комментарии; субтитры платформы используются раньше STT fallback.
- Одна понятная кнопка `📝 Сделать транскрипт` для загруженных аудиофайлов.
- Единый доброжелательный голос Diva во всех Telegram-сценариях: ответы от женского лица,
  понятные подсказки и уместные emoji в меню, статусах, результатах и сообщениях об ошибках.
- Кнопочный AI flow для OCR, анализа документов, обработки изображений и действий над готовым
  транскриптом без ручного ввода artifact/transcript ID.
- Multi-provider routing: Gemini, Groq, Cloudflare Workers AI и OpenAI для structured language
  tasks; Groq Whisper для транскрибации; Cloudflare FLUX/Replicate/OpenAI для image AI.
- Выбор качества 480p/720p/1080p, полный файл или временной фрагмент для video URL downloads и
  обязательный выбор 128/192/320 kbps для MP3.

- Product baseline: user flows, capability catalog, metrics, limits, and ADR-0001.
- Python 3.13 project foundation with typed configuration and automated checks.
- Managed FFmpeg/FFprobe/yt-dlp media toolchain with independent Video and Audio services.
- Idempotent media result workflow, resource concurrency limits, feature flags, and module menus.
- Raspberry Pi systemd deployment and optional local Telegram Bot API endpoint support.
