CREATE TABLE job_leases (
    job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    worker_id TEXT NOT NULL CHECK (length(worker_id) > 0),
    heartbeat_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    CHECK (expires_at > heartbeat_at)
);

CREATE INDEX job_leases_expiry_idx ON job_leases(expires_at, job_id);

CREATE TABLE delivery_records (
    idempotency_key TEXT PRIMARY KEY CHECK (length(idempotency_key) > 0),
    operation_id TEXT NOT NULL REFERENCES operations(id) ON DELETE CASCADE,
    target TEXT NOT NULL CHECK (length(target) > 0),
    status TEXT NOT NULL CHECK (status IN ('reserved', 'succeeded')),
    external_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (updated_at >= created_at),
    CHECK ((status = 'succeeded') = (external_id IS NOT NULL AND length(external_id) > 0))
);

CREATE INDEX delivery_records_operation_idx
    ON delivery_records(operation_id, created_at, idempotency_key);
