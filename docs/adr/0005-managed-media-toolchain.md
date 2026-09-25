# ADR-0005: управляемый media toolchain

- Статус: Accepted
- Дата: 2026-09-24

## Контекст

Video и Audio используют одни и те же внешние инструменты, но должны оставаться независимыми
бизнес-модулями. FFmpeg и yt-dlp являются длительными дочерними процессами: они могут зависнуть,
создать большой output или продолжить работу после отмены Telegram operation. Передача
пользовательских значений через shell создаёт риск command injection.

Старый read-only каталог DIVA содержит проектные документы, но не содержит упомянутый в них
`app/downloader.py`; перенос непроверенного или отсутствующего исходника невозможен.

## Решение

- Video и Audio имеют отдельные typed commands, services и capability manifests и не импортируют
  друг друга.
- Общими являются только application ports и infrastructure adapters FFprobe, FFmpeg и yt-dlp.
- Любой процесс запускается `create_subprocess_exec` со списком аргументов и `shell=False` по
  конструкции API. У каждого вызова есть timeout и bounded capture stdout/stderr.
- Процесс запускается в отдельной process group. При timeout/cancellation отправляется `SIGTERM`,
  после grace period — `SIGKILL`.
- FFmpeg пишет во временный приватный каталог; результат принимается только при code 0 и
  существующем непустом файле, затем потоково импортируется в ArtifactStore.
- yt-dlp закреплён как Python dependency `2026.8.19`, получает playlist/byte limits и не читает
  пользовательский config. Initial URL и DNS запрещают credentials и non-public addresses.
- YouTube JS challenges явно исполняются через Deno с matching `yt-dlp-ejs`; аудиостраницы без
  extractor получают bounded HTML fallback только к явным `data-audio-file`, `<audio>/<source>`
  или `og:audio` URL после повторной SSRF/DNS-проверки.
- `MediaWorkflow` владеет lifecycle operation, resource admission, result artifact, delivery и
  cleanup. Модули не создают каталоги и не управляют доставкой.
- На MVP concurrency ограничивается in-process semaphore по `ResourceClass`; durable distributed
  admission остаётся Phase 6.

## Последствия

- Command builders полностью unit-тестируемы без настоящих сайтов и процессов.
- Golden integration использует локально создаваемый малый fixture и реальные FFmpeg/FFprobe.
- E2E использует реальные FFmpeg и yt-dlp с локальным HTTP server, не обращаясь к публичной сети.
- Cooperative task cancellation действительно останавливает process tree.
- FFmpeg и yt-dlp progress нормализуется в единый value object, сохраняется как throttled operation
  events и обновляет отдельное Telegram-сообщение с дополнительным rate limit.
- Durable media worker переиспользует одно progress-сообщение на operation при retry и переводит
  его в succeeded/failed/cancelled; ошибка Telegram edit не влияет на выполнение job.
- Telegram callbacks передают короткий artifact token в typed application action; `/vdownload` и
  `/adownload` используют тот же persisted workflow и delivery boundary.
- Initial DNS guard yt-dlp не защищает от всех redirect/DNS-rebinding сценариев внутри самого
  downloader. До публичного запуска требуется системный egress policy; этот остаточный риск нельзя
  скрывать предварительной проверкой URL.
