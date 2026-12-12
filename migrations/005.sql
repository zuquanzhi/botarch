-- A ready registration says nothing about a running worker. Keep the last
-- claim poll separately. Give pre-upgrade queues a full observation window.
ALTER TABLE bots ADD COLUMN last_poll_at timestamptz;
ALTER TABLE items ADD COLUMN created_at timestamptz NOT NULL DEFAULT statement_timestamp();
