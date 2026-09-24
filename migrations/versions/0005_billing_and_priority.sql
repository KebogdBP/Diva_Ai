ALTER TABLE jobs
ADD COLUMN priority INTEGER NOT NULL DEFAULT 0 CHECK (priority BETWEEN 0 AND 100);

CREATE INDEX jobs_queue_priority_idx
    ON jobs(queue, status, priority DESC, available_at, id);

CREATE TABLE billing_accounts (
    user_id INTEGER PRIMARY KEY CHECK (user_id > 0),
    plan_id TEXT NOT NULL CHECK (length(plan_id) > 0),
    credits_available INTEGER NOT NULL DEFAULT 0 CHECK (credits_available >= 0),
    credits_reserved INTEGER NOT NULL DEFAULT 0 CHECK (credits_reserved >= 0),
    credits_spent INTEGER NOT NULL DEFAULT 0 CHECK (credits_spent >= 0),
    updated_at TEXT NOT NULL
);

CREATE TABLE credit_reservations (
    id TEXT PRIMARY KEY,
    operation_id TEXT NOT NULL UNIQUE REFERENCES operations(id) ON DELETE RESTRICT,
    user_id INTEGER NOT NULL CHECK (user_id > 0),
    amount INTEGER NOT NULL CHECK (amount > 0),
    status TEXT NOT NULL CHECK (status IN ('reserved', 'committed', 'released')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (updated_at >= created_at)
);

CREATE INDEX credit_reservations_status_idx
    ON credit_reservations(status, updated_at, id);
CREATE INDEX credit_reservations_user_idx
    ON credit_reservations(user_id, created_at, id);

CREATE TABLE payment_events (
    provider_event_id TEXT PRIMARY KEY CHECK (length(provider_event_id) > 0),
    provider_charge_id TEXT NOT NULL UNIQUE CHECK (length(provider_charge_id) > 0),
    user_id INTEGER NOT NULL CHECK (user_id > 0),
    invoice_payload TEXT NOT NULL CHECK (length(invoice_payload) > 0),
    currency TEXT NOT NULL CHECK (currency = 'XTR'),
    amount_stars INTEGER NOT NULL CHECK (amount_stars > 0),
    credits_granted INTEGER NOT NULL CHECK (credits_granted > 0),
    received_at TEXT NOT NULL
);

CREATE INDEX payment_events_user_idx
    ON payment_events(user_id, received_at, provider_event_id);

CREATE TABLE quota_counters (
    user_id INTEGER NOT NULL CHECK (user_id > 0),
    quota_key TEXT NOT NULL CHECK (length(quota_key) > 0),
    period_key TEXT NOT NULL CHECK (length(period_key) > 0),
    used INTEGER NOT NULL CHECK (used >= 0),
    limit_snapshot INTEGER NOT NULL CHECK (limit_snapshot >= 0),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, quota_key, period_key),
    CHECK (used <= limit_snapshot)
);
