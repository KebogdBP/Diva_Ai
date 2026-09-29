# Безопасность Diva_Ai

Этот документ фиксирует актуальную модель угроз и обязательные защитные границы проекта.

## Поверхность атаки

Diva_Ai получает updates через Telegram long polling и не открывает публичный HTTP-порт. Основные
недоверенные входы — текст, URL, callback data, загруженные файлы, подписи/комментарии платформ и
ответы внешних AI/API. Отдельные границы доверия: Telegram Bot API, media proxy, AI-провайдеры,
локальные FFmpeg/LibreOffice/OCR процессы, SQLite и artifact storage.

Защищаемые активы: Telegram/API-токены, пользовательские файлы и тексты, баланс внешних API,
доступность Raspberry Pi, целостность SQLite и невозможность доступа одного пользователя к
артефактам другого.

## Обязательные меры

- Telegram updates имеют глобальный и per-user token bucket. Одновременно обрабатывается не более
  32 updates; платёжное подтверждение не отбрасывается flood-фильтром.
- На пользователя допускается не более двух незавершённых durable-операций. Тяжёлые resource
  classes дополнительно ограничены очередью и per-user claim limit.
- Прямой AI-чат допускает один запрос на пару пользователь/чат и не более четырёх одновременных
  provider-вызовов во всём процессе. Контекст и размер prompt/output ограничены.
- URL принимаются только по HTTP(S), без credentials, только на публичные IP и стандартные порты
  80/443. Каждый redirect встроенного HTTP-клиента заново проходит DNS/IP-проверку.
- Размеры upload/download, playlist, duration, redirects, subprocess output и время выполнения
  ограничены. Subprocess получает argv без shell и завершается всей process group по timeout.
- MIME определяется по содержимому. Имена файлов не могут содержать traversal/control characters.
  DOCX/ZIP проверяются на traversal, symlink, encryption, количество записей и суммарный
  распакованный размер до LibreOffice/python-docx.
- Artifact, operation, transcript и callback всегда проверяются по owner user ID. Повторы
  подавляются idempotency keys и уникальными ограничениями БД.
- Секреты находятся только в `.env` с правами `0600`, маскируются в `repr` и не включаются в логи.
- Production-процесс работает не от root, без Linux capabilities, с read-only системным деревом,
  приватными `/tmp` и devices, kernel protections, ограничениями CPU/RAM/tasks/file descriptors.
- CI выполняет Ruff security rules, Bandit, dependency audit, CodeQL и полный тестовый gate.

## Остаточные риски

- Telegram или внешний provider может быть недоступен из-за внешнего DDoS. Локальный бот при этом
  сохраняет bounded retry/restart, но не может гарантировать доступность чужой платформы.
- `yt-dlp` самостоятельно обрабатывает внутренние media redirects после первоначальной DNS/IP
  проверки. Риск ограничен отдельным media proxy, non-root systemd sandbox, лимитами времени,
  размера, CPU и памяти. Полная egress allowlist потребует отдельного сетевого sandbox/proxy policy.
- На Raspberry Pi работают другие проекты и публичные порты. Их firewall/WAF и обновления не входят
  в границу Diva_Ai и должны аудироваться отдельно, чтобы не нарушить чужие сервисы.
- Ни один аудит не гарантирует отсутствия неизвестных уязвимостей. Зависимости и threat model
  пересматриваются после новых возможностей и security advisories.

## Реакция на инцидент

1. Остановить `diva-ai.service`, не удаляя SQLite и artifacts.
2. Сохранить journal и резервную копию БД без публикации секретов/пользовательского контента.
3. Отозвать и перевыпустить затронутые Telegram/AI/API tokens.
4. Проверить Git history и production `.env`; секреты никогда не помещать в issue или commit.
5. Исправить причину, добавить регрессионный тест, пройти security/quality gate и выполнить
   release с health-check, Telegram smoke и возможностью rollback.
