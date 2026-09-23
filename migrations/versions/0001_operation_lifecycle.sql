CREATE TABLE operations (
    id TEXT PRIMARY KEY,
    owner_user_id INTEGER NOT NULL CHECK (owner_user_id > 0),
    capability_id TEXT NOT NULL CHECK (length(capability_id) > 0),
    idempotency_key TEXT NOT NULL UNIQUE CHECK (length(idempotency_key) > 0),
    status TEXT NOT NULL CHECK (
        status IN ('pending', 'queued', 'running', 'delivering', 'succeeded', 'failed', 'cancelled')
    ),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (updated_at >= created_at)
);

CREATE INDEX operations_status_created_idx ON operations(status, created_at);

CREATE TABLE operation_events (
    id TEXT PRIMARY KEY,
    operation_id TEXT NOT NULL REFERENCES operations(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL CHECK (length(event_type) > 0),
    occurred_at TEXT NOT NULL,
    data_json TEXT NOT NULL
);

CREATE INDEX operation_events_operation_time_idx
    ON operation_events(operation_id, occurred_at, id);

