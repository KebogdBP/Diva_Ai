# Diva_Ai — capability catalog

Версия: 1.0  
Дата: 2026-09-23

Приоритеты: **Must** — первый полезный MVP; **Should** — следующий выпуск; **Later** — после стабилизации и измерений.

| Capability | Вход | Результат | Приоритет | Resource class | Timeout | Retry |
|---|---|---|---|---|---:|---|
| `system.help` | команда | сообщение | Must | interactive | 5 s | none |
| `operation.status` | operation token | статус | Must | interactive | 5 s | none |
| `operation.cancel` | operation token | подтверждение | Must | interactive | 5 s | none |
| `video.inspect` | video artifact | metadata | Must | cpu_media | 30 s | none |
| `video.download` | HTTP(S) URL | video artifact | Must | network | 20 min | transient, 2 |
| `video.convert` | video + target format | video artifact | Must | cpu_media | 20 min | none |
| `video.trim` | video + time range | video artifact | Must | cpu_media | 20 min | none |
| `video.gif` | video + short range | image artifact | Must | cpu_media | 10 min | none |
| `audio.inspect` | audio artifact | metadata | Must | cpu_media | 30 s | none |
| `audio.download` | HTTP(S) URL | audio artifact | Must | network | 20 min | transient, 2 |
| `audio.extract_from_video` | video artifact | audio artifact | Must | cpu_media | 20 min | none |
| `audio.convert` | audio + target format | audio artifact | Must | cpu_media | 15 min | none |
| `audio.compress` | audio + bitrate | audio artifact | Must | cpu_media | 15 min | none |
| `audio.trim` | audio + time range | audio artifact | Must | cpu_media | 15 min | none |
| `transcript.create` | video/audio artifact | transcript artifact | Should | external_ai | 60 min | transient, 2 |
| `transcript.export` | transcript + format | file artifact | Should | cpu_documents | 5 min | none |
| `summary.create` | transcript + template | text artifact | Should | external_ai | 10 min | transient, 2 |
| `chapters.create` | transcript | chapter list | Should | external_ai | 10 min | transient, 2 |
| `question.answer` | transcript + question | grounded answer | Should | external_ai | 2 min | transient, 1 |
| `image.resize` | image + dimensions | image artifact | Later | cpu_documents | 5 min | none |
| `image.convert` | image + format | image artifact | Later | cpu_documents | 5 min | none |
| `document.pdf.merge` | PDF artifacts | PDF artifact | Later | cpu_documents | 10 min | none |
| `document.pdf.split` | PDF + page ranges | PDF artifacts | Later | cpu_documents | 10 min | none |

## Правила каталога

- Каждая публичная capability имеет стабильный ID и feature flag.
- Входы и результаты передаются через typed commands и Artifact IDs.
- Timeout ограничивает полный runtime capability; subprocess получает меньший внутренний timeout.
- Retry применяется только к классифицированным временным сетевым ошибкам.
- Любое добавление или изменение capability обновляет этот каталог, тесты и `DEVELOPMENT_STATUS.md`.
