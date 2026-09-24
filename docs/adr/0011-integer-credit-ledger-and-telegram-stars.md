# ADR-0011: integer credit ledger and Telegram Stars boundary

- Status: Accepted
- Date: 2026-09-24

## Context

Phase 11 introduces paid access only after operation costs can be measured. Payment callbacks may be
delivered repeatedly, a process may restart between operation completion and settlement, and queue
priority must never bypass concurrency limits. Money and credits need exact arithmetic and support
staff must diagnose payment state without reading user content.

Telegram requires digital goods sold inside bots to use Telegram Stars (`XTR`). A Stars invoice uses
an empty provider token and one price component. The bot must validate and answer each pre-checkout
query before accepting the successful-payment update. Sources:
[Telegram Stars payments](https://core.telegram.org/bots/payments-stars) and
[Bot API payments](https://core.telegram.org/bots/api#payments).

## Decision

1. Stars, credits, quotas and balances are integers at every boundary. Domain constructors reject
   booleans, floats, zero and negative values where they are not meaningful.
2. `billing_accounts`, `credit_reservations`, append-only `payment_events` and `quota_counters` live
   in migration 0005. A provider event ID and Telegram charge ID are each unique.
3. A callback derives granted credits from the server-owned offer catalog. It verifies user-bound
   invoice payload, `XTR` currency and the exact integer Stars amount; callback data never chooses
   the credit grant.
4. Credit reserve, commit and release update the account and reservation in one `BEGIN IMMEDIATE`
   transaction. Terminal durable-job transitions settle an existing reservation in that same unit
   of work. Reconciliation repairs reservations left by an interrupted older process.
5. A plan controls entitlements, quota limits and queue priority. Claim ordering is priority first,
   then availability and ID, while existing per-user and per-resource limits remain authoritative.
6. Support diagnostics exposes plan, integer balances, counts by reservation status, payment count
   and quota usage. It never returns prompts, transcript text, filenames or artifact contents.
7. `/plans`, `/buy` and `/paysupport` form the Telegram boundary. Billing invoices are behind
   `DIVA_BILLING_ENABLED=false` until the owner explicitly approves production offers and prices.

## Consequences

- Repeated payment delivery is a successful no-op; reused IDs with different fields are rejected.
- Failed or cancelled operations release reserved credits; successful operations commit them.
- SQLite is sufficient for the single-host deployment because account mutations are short and
  serialized. A multi-host move requires a ledger implementation with equivalent atomic semantics.
- Telegram refunds and plan subscription renewals are separate future product decisions; neither is
  inferred from a one-time credit purchase.
