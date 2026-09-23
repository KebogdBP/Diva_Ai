CREATE TABLE sessions (
    owner_user_id INTEGER NOT NULL CHECK (owner_user_id > 0),
    chat_id INTEGER NOT NULL CHECK (chat_id <> 0),
    state TEXT NOT NULL CHECK (length(state) > 0),
    data_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (owner_user_id, chat_id)
);

CREATE TABLE jobs (
    id TEXT PRIMARY KEY,
    operation_id TEXT NOT NULL REFERENCES operations(id) ON DELETE CASCADE,
    resource_class TEXT NOT NULL CHECK (
        resource_class IN (
            'interactive', 'network', 'cpu_media', 'cpu_documents', 'external_ai', 'delivery'
        )
    ),
    queue TEXT NOT NULL CHECK (length(queue) > 0),
    status TEXT NOT NULL CHECK (
        status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')
    ),
    attempt INTEGER NOT NULL CHECK (attempt >= 0),
    max_attempts INTEGER NOT NULL CHECK (max_attempts > 0 AND attempt <= max_attempts),
    payload_json TEXT NOT NULL,
    available_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    error_code TEXT,
    CHECK (updated_at >= created_at),
    CHECK (
        (status = 'failed' AND error_code IS NOT NULL AND length(error_code) > 0)
        OR (status <> 'failed' AND error_code IS NULL)
    )
);

CREATE INDEX jobs_status_available_idx ON jobs(status, available_at, id);
CREATE INDEX jobs_operation_idx ON jobs(operation_id, created_at, id);

CREATE TABLE artifacts (
    id TEXT PRIMARY KEY,
    operation_id TEXT NOT NULL REFERENCES operations(id) ON DELETE CASCADE,
    owner_user_id INTEGER NOT NULL CHECK (owner_user_id > 0),
    kind TEXT NOT NULL CHECK (kind IN ('video', 'audio', 'image', 'document', 'text', 'binary')),
    role TEXT NOT NULL CHECK (role IN ('input', 'intermediate', 'result')),
    storage_key TEXT NOT NULL UNIQUE CHECK (length(storage_key) > 0),
    filename TEXT NOT NULL CHECK (length(filename) > 0),
    mime_type TEXT NOT NULL CHECK (length(mime_type) > 0),
    size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
    checksum TEXT NOT NULL CHECK (length(checksum) = 64),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    CHECK (expires_at > created_at)
);

CREATE INDEX artifacts_operation_idx ON artifacts(operation_id, created_at, id);
CREATE INDEX artifacts_expiry_idx ON artifacts(expires_at, id);

