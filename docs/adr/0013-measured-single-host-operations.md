# ADR-0013: Measured single-host scale and operations

- Status: accepted
- Date: 2026-09-24

## Context

Phase 13 lists PostgreSQL, Redis and object storage as possible scale mechanisms, but the product is
currently one process on one Raspberry Pi. Adding distributed infrastructure without a measured
bottleneck would increase failure modes, memory use and recovery work.

## Decision

1. Keep SQLite, its atomic lease queue and local ArtifactStore while the documented capacity gate
   passes and deployment stays single-host.
2. Keep separate in-process worker pools for media CPU, documents CPU, network and external AI.
3. Instrument job queue wait, execution duration, count and outcome through OpenTelemetry OTLP/HTTP.
4. Define alert rules from user-visible scenarios and ship collector/dashboard artifacts separately;
   telemetry remains disabled until the collector is installed.
5. Require a verified SQLite backup before migration, a daily restore drill, local readiness,
   Telegram `getMe`, atomic release switching and automatic application rollback.
6. Reconsider PostgreSQL, Redis and object storage only at the explicit thresholds in the operations
   runbook or when moving to multiple hosts.

## Consequences

The production topology remains understandable and recoverable on constrained hardware. Scaling
decisions now have reproducible evidence. A database migration after an application rollback remains
forward-only; the pre-release snapshot supports a deliberate data rollback when required.
