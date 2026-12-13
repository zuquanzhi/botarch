-- A relay receives a short-lived capability for numeric summaries. It has
-- no authority over leases, approvals, policy or the private goal content.
CREATE TABLE channels (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL,
    goal_ids bigint[] NOT NULL CHECK (cardinality(goal_ids) BETWEEN 1 AND 32),
    credential_hash bytea UNIQUE,
    event_limit integer NOT NULL DEFAULT 0 CHECK (event_limit BETWEEN 0 AND 100),
    events_used integer NOT NULL DEFAULT 0 CHECK (events_used BETWEEN 0 AND event_limit),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    CHECK ((revoked_at IS NULL) = (credential_hash IS NOT NULL))
);
