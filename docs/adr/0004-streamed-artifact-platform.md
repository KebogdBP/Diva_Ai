# ADR-0004: потоковый файловый контур и локальный ArtifactStore

- Статус: Accepted
- Дата: 2026-09-24

## Контекст

Phase 4 должен принимать до 100 MiB из Telegram и до 500 MiB по HTTP на Raspberry Pi с
ограниченными RAM и диском. Входные файлы недоверенные: расширение и заявленный MIME нельзя
считать доказательством типа, URL может вести во внутреннюю сеть, а загрузка может оборваться.
Большие файлы запрещено буферизовать целиком в памяти или хранить в SQLite.

## Решение

- Ввести async-порты `ContentSource`, `ArtifactStore`, `ArtifactDelivery` и temporary links.
- Хранить контент в приватных workspace `workspaces/<user>/<operation>`, а в SQLite — только
  неизменяемые metadata `Artifact`.
- Писать поток во временный `.part`, считать SHA-256 во время записи, применять hard size limit и
  атомарно публиковать завершённый объект. Файлы создаются с mode `0600`, каталоги — `0700`.
- Определять тип по magic bytes; заявленный MIME используется только как дополнительная проверка.
- Для HTTP разрешать только абсолютные HTTP(S) URL без credentials. Каждый redirect и фактическое
  DNS-разрешение connector проверяются против private, loopback, link-local и reserved ranges.
- Проверять запас диска до загрузки. Начальный production watermark — 5 GiB.
- Удалять partial/workspace при ошибке и отмене; завершённые artifacts удаляет TTL worker.
- Для файлов крупнее Telegram-лимита использовать короткоживущую HMAC-ссылку и отдельный HTTP
  download adapter, который повторно проверяет TTL, подпись и checksum.

## Последствия

- Ни router, ни media module не управляет каталогами напрямую.
- Повтор Telegram update возвращает уже созданный artifact и не повторяет download/write.
- Filesystem остаётся заменяемым adapter за contract tests.
- Temporary-link HTTP app разворачивается только с отдельным публичным endpoint и секретом;
  секрет не сохраняется в репозитории.
- Масштабирование на несколько hosts потребует общего object storage, но application contracts
  сохранятся.

Используемый HTTP client — `aiohttp`; streaming, timeouts и redirect behavior сверяются с
[официальной документацией](https://docs.aiohttp.org/en/stable/client_quickstart.html).
