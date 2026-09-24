CREATE TABLE operation_usage (
    operation_id TEXT NOT NULL REFERENCES operations(id) ON DELETE CASCADE,
    usage_key TEXT NOT NULL CHECK (length(usage_key) > 0),
    provider TEXT NOT NULL CHECK (length(provider) > 0),
    model TEXT NOT NULL CHECK (length(model) > 0),
    input_units INTEGER NOT NULL CHECK (input_units >= 0),
    output_units INTEGER NOT NULL CHECK (output_units >= 0),
    cost_microunits INTEGER NOT NULL CHECK (cost_microunits >= 0),
    recorded_at TEXT NOT NULL,
    PRIMARY KEY (operation_id, usage_key)
);

CREATE INDEX operation_usage_provider_idx
    ON operation_usage(provider, model, recorded_at, operation_id);
