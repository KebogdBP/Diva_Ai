CREATE TABLE transcripts (
    id TEXT PRIMARY KEY,
    operation_id TEXT NOT NULL REFERENCES operations(id) ON DELETE CASCADE,
    input_artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE RESTRICT,
    owner_user_id INTEGER NOT NULL CHECK (owner_user_id > 0),
    input_checksum TEXT NOT NULL CHECK (length(input_checksum) = 64),
    cache_key TEXT NOT NULL UNIQUE CHECK (length(cache_key) = 64),
    source TEXT NOT NULL CHECK (source IN ('subtitles', 'provider')),
    language TEXT NOT NULL CHECK (length(language) > 0),
    provider TEXT NOT NULL CHECK (length(provider) > 0),
    model TEXT NOT NULL CHECK (length(model) > 0),
    duration_ms INTEGER NOT NULL CHECK (duration_ms >= 0),
    billed_duration_ms INTEGER NOT NULL CHECK (billed_duration_ms >= 0),
    cost_microunits INTEGER NOT NULL CHECK (cost_microunits >= 0),
    created_at TEXT NOT NULL
);

CREATE INDEX transcripts_owner_created_idx
    ON transcripts(owner_user_id, created_at, id);
CREATE INDEX transcripts_input_idx
    ON transcripts(input_artifact_id, created_at, id);

CREATE TABLE transcript_segments (
    id TEXT PRIMARY KEY,
    transcript_id TEXT NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
    segment_index INTEGER NOT NULL CHECK (segment_index >= 0),
    start_ms INTEGER NOT NULL CHECK (start_ms >= 0),
    end_ms INTEGER NOT NULL CHECK (end_ms > start_ms),
    text TEXT NOT NULL CHECK (length(text) > 0),
    speaker TEXT,
    confidence REAL,
    UNIQUE (transcript_id, segment_index),
    CHECK (speaker IS NULL OR length(speaker) > 0),
    CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1))
);

CREATE INDEX transcript_segments_timeline_idx
    ON transcript_segments(transcript_id, segment_index);
