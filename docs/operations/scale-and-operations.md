# Scale and operations

## SLO and user scenarios

The first production topology is one Raspberry Pi and one bot process. The initial operational SLOs
are tied to observable user scenarios, not provider promises:

| Scenario | Indicator | Objective | Window |
|---|---|---:|---:|
| Accepted command starts processing | `diva.job.queue_wait` p95 | below 30 s | rolling 15 min |
| Started job reaches a terminal worker result | `diva.job.duration` by queue | capacity-specific dashboard | rolling 15 min |
| Job execution is successful | failed / all `diva.job.executions` | below 5% | rolling 15 min |
| Deployed bot is usable | local health + Telegram `getMe` | both pass | every release |
| Production database is recoverable | verified backup restore drill | passes | daily |

Payload, filenames, Telegram IDs and file contents are forbidden telemetry attributes. The adapter
exports only job ID, queue, resource class and outcome. Set `DIVA_OTEL_ENABLED=true` and
`OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318` only when a collector is installed. Disabled is
the safe default.

## Capacity gate

Run `uv run python scripts/capacity_check.py --jobs 1000`. The benchmark uses a fresh on-disk
database and performs the real enqueue, atomic claim and terminal-settle transactions. Each p95 must
stay below 50 ms. Run it locally, on the target Raspberry Pi before a release, and as a longer soak
after storage or queue changes.

Escalation thresholds:

- adopt PostgreSQL only after SQLite enqueue/settle p95 exceeds 50 ms under representative load, or
  when metadata writers move to multiple hosts;
- adopt Redis only after atomic claim p95 exceeds 50 ms or workers move to multiple hosts;
- adopt object storage only when artifacts must be shared between hosts or local disk crosses 80%
  sustained utilization;
- retain the existing separate `media_cpu`, `documents_cpu`, `network` (two workers) and
  `external_ai` pools while resource saturation stays within the configured limits.

## Backup and recovery

`diva-ai-backup.timer` runs daily and invokes `diva --backup-now`; `DIVA_BACKUP_DIR` selects the
operator-controlled destination. SQLite's
online backup API creates a consistent snapshot; a sidecar manifest records SHA-256, byte size,
schema version and time. The same invocation immediately copies the snapshot into an isolated
temporary directory and runs `PRAGMA integrity_check` there. Operators can repeat it with
`diva --verify-backups`.

Backups contain user metadata and are mode `0600`. Retention and off-host encrypted replication are
deployment policy; neither is silently destructive in application code.

## Release, canary and rollback

Build and test a candidate in `/srv/apps/diva-ai/releases/<commit>`, then run
`sudo deploy/release.sh /srv/apps/diva-ai/releases/<commit>`. The script validates configuration,
backs up the database, applies additive migrations, switches `current` atomically, restarts the unit,
then checks systemd, local readiness and Telegram `getMe`. An error restores the previous symlink and
restarts it. Database restore is deliberately manual because replacing production data is destructive;
the pre-migration verified backup is the recovery source.
