# Architecture Decision Records

ADR фиксирует значимое решение, его контекст, варианты, последствия и статус. Принятое решение не переписывается задним числом: изменение оформляется новым ADR, который заменяет предыдущий.

Имена: `NNNN-short-title.md`. Статусы: `Proposed`, `Accepted`, `Superseded`, `Rejected`.

## Принятые решения

- [ADR-0001: модульный монолит с портами и адаптерами](0001-modular-monolith.md)
- [ADR-0002: SQLite с версионируемыми SQL-миграциями](0002-sqlite-and-migrations.md)
- [ADR-0003: aiogram как Telegram transport adapter](0003-aiogram-telegram-adapter.md)
- [ADR-0004: потоковый файловый контур и локальный ArtifactStore](0004-streamed-artifact-platform.md)
- [ADR-0005: управляемый media toolchain](0005-managed-media-toolchain.md)
- [ADR-0006: durable-очередь на SQLite с lease и delivery ledger](0006-sqlite-durable-execution.md)
- [ADR-0007: subtitle-first транскрибация и timestamp-capable provider](0007-transcription-provider-and-exports.md)
- [ADR-0008: grounded knowledge through the Responses API](0008-grounded-knowledge-and-responses-api.md)
- [ADR-0009: bounded Pillow image module](0009-bounded-pillow-image-module.md)
- [ADR-0010: bounded local document toolchain](0010-bounded-local-document-toolchain.md)
- [ADR-0011: integer credit ledger and Telegram Stars](0011-integer-credit-ledger-and-telegram-stars.md)
- [ADR-0012: versioned advanced AI routing](0012-versioned-advanced-ai-routing.md)
- [ADR-0013: measured single-host scale and operations](0013-measured-single-host-operations.md)
- [ADR-0014: bounded direct chat with free-first routing](0014-bounded-direct-chat.md)
- [ADR-0015: многоуровневый admission control и sandbox процесса](0015-layered-admission-and-runtime-sandbox.md)
