# ADR-0006: durable-очередь на SQLite с lease и delivery ledger

- Статус: Accepted
- Дата: 2026-09-24

## Контекст

Медиаоперации могут выполняться дольше жизненного цикла Telegram update. In-process task из
Phase 5 теряется при рестарте процесса, не позволяет безопасно отличить живого worker от
потерянного и не защищает внешний side effect доставки от повторного выполнения.

Production сейчас работает одним процессом на одном Raspberry Pi и уже использует SQLite для
operations и artifacts. Введение Redis добавило бы отдельный сервис, сеть, резервное копирование и
новый failure mode до появления измеренного узкого места.

## Решение

- Таблица `jobs` остаётся источником состояния, а `job_leases` хранит владельца и срок аренды.
- Claim выполняется атомарно внутри `BEGIN IMMEDIATE`: учитываются `available_at`, очередь,
  per-user limit и общий limit соответствующего `ResourceClass`.
- Worker продлевает lease heartbeat-ом. Просроченный lease восстанавливается в queued state с
  exponential backoff либо переводится в terminal failed после исчерпания `max_attempts`.
- Retry разрешён только для ошибок, классифицированных как временные. Validation, ownership и
  остальные постоянные ошибки сразу завершают job.
- Отмена queued job сохраняется сразу; running task отменяется через общий controller, который
  затем атомарно закрывает job, operation и lease.
- Delivery отделена от обработки состоянием operation `DELIVERING`. Результирующий Artifact уже
  сохранён, поэтому после рестарта обработка не повторяется.
- `delivery_records` резервирует стабильный idempotency key до внешнего вызова и сохраняет его
  external ID после успеха. Неопределённый исход между отправкой и подтверждением не повторяется
  автоматически: он требует reconciliation, чтобы не создать двойную отправку.
- Наблюдаемость обеспечивают immutable events `job.*`/`delivery.*` и queue observation со stage,
  attempt, `available_at` и latency.
- Redis сейчас не внедряется. Повторный spike обязателен при нескольких хостах, устойчивом росте
  claim latency или невозможности обеспечить требуемую пропускную способность одним SQLite
  writer.

## Матрица восстановления

| Состояние | Действие после рестарта |
|---|---|
| `queued`, срок ожидания наступил | атомарный claim новым worker |
| `running`, lease ещё действителен | не забирать до истечения lease |
| `running`, lease истёк | retry с backoff или terminal failed |
| operation `delivering`, result Artifact есть | повторить только delivery boundary |
| delivery `reserved`, внешний результат неизвестен | остановить автоматический повтор, reconciliation |
| `succeeded`, `failed`, `cancelled` | не выполнять повторно |

## Последствия

- Перезапуск процесса не теряет принятую работу и не запускает медиаобработку второй раз после
  сохранения результата.
- Admission действует между всеми worker одного SQLite-файла, а не только внутри одного event loop.
- Транзакции claim короткие; FFmpeg, yt-dlp и Telegram I/O никогда не выполняются под DB lock.
- SQLite остаётся осознанным ограничением single-host архитектуры. Горизонтальное масштабирование
  потребует нового ADR и переноса queue adapter без изменения domain/application contracts.
- Telegram API не предоставляет пользовательский idempotency key для `sendDocument`; поэтому
  неопределённая доставка выбирает at-most-once поведение и явную сверку вместо рискованного
  автоматического дубля.
