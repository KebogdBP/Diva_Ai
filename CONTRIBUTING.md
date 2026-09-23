# Contributing to Diva_Ai

## Local setup

```bash
uv sync --all-groups
uv run ./scripts/check.sh
```

## Change rules

- Keep business logic independent from Telegram and infrastructure SDKs.
- Add tests for success, boundaries, errors, repeats, and cleanup where applicable.
- Update `DEVELOPMENT_STATUS.md` in the same change as implementation status.
- Never commit `.env`, tokens, user files, runtime databases, or logs.
- Use focused commits and the pull request template.

Full requirements are defined in [`QUALITY_STANDARD.md`](QUALITY_STANDARD.md).
