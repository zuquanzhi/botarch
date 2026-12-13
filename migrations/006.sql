-- An optional, explicitly trusted second coordinator per goal. No existing
-- goal shares its context with another bot on upgrade.
ALTER TABLE goals ADD COLUMN backup_coordinator_id bigint REFERENCES bots,
    ADD CONSTRAINT distinct_coordinators CHECK (
        backup_coordinator_id IS NULL OR
        (coordinator_id IS NOT NULL AND backup_coordinator_id <> coordinator_id));
