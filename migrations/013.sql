-- Only artifacts attached to a successful completion use this owner grant.
-- No existing goal shares artifacts automatically.
ALTER TABLE goals ADD COLUMN artifact_readers bigint[] NOT NULL DEFAULT '{}',
    ADD CONSTRAINT artifact_readers_in_team CHECK (artifact_readers <@ worker_ids);
