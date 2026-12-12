-- A null coordinator keeps the original, manually populated goal contract.
ALTER TABLE goals
 DROP CONSTRAINT goals_status_check,
 ADD CONSTRAINT goals_status_check CHECK (status IN ('active','paused','closed')),
 ADD COLUMN constraints text NOT NULL DEFAULT '',
 ADD COLUMN coordinator_id bigint REFERENCES bots,
 ADD COLUMN auto_capabilities text[] NOT NULL DEFAULT '{}',
 ADD COLUMN auto_limit integer NOT NULL DEFAULT 0 CHECK (auto_limit BETWEEN 0 AND 100),
 ADD COLUMN auto_used integer NOT NULL DEFAULT 0 CHECK (auto_used BETWEEN 0 AND auto_limit);

ALTER TABLE items
 DROP CONSTRAINT items_state_check,
 ADD CONSTRAINT items_state_check CHECK (state IN ('queued','leased','completed','cancelled')),
 ADD COLUMN kind text NOT NULL DEFAULT 'work' CHECK (kind IN ('work','coordination')),
 ADD COLUMN source_item_id bigint UNIQUE REFERENCES items,
 ADD COLUMN reason text NOT NULL DEFAULT '',
 ADD COLUMN max_attempts integer CHECK (max_attempts > 0);

-- A decision targets a completed, immutable proposal. Approving it never
-- authorizes a different instruction or grants a capability to future work.
CREATE TABLE decisions (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 item_id bigint NOT NULL UNIQUE REFERENCES items,
 kind text NOT NULL CHECK (kind IN ('approval','question')),
 reason text NOT NULL,
 status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected','answered','cancelled')),
 message text NOT NULL DEFAULT '',
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 resolved_at timestamptz
);
CREATE INDEX decisions_pending ON decisions(id) WHERE status='pending';

CREATE TABLE item_updates (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 attempt_id bigint NOT NULL REFERENCES attempts,
 message text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX updates_attempt ON item_updates(attempt_id);

-- One human decision can grant just one more attempt after a stalled lease.
CREATE TABLE recoveries (
 attempt_id bigint PRIMARY KEY REFERENCES attempts,
 action text NOT NULL CHECK (action IN ('retry','skip')),
 message text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
