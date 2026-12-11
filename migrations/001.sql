CREATE TABLE goals (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 kind text NOT NULL CHECK (kind IN ('work','life')),
 title text NOT NULL, priority integer NOT NULL,
 status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','paused'))
);
CREATE TABLE bots (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 name text NOT NULL, capabilities text[] NOT NULL,
 status text NOT NULL CHECK (status IN ('ready','offline'))
);
CREATE TABLE items (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, goal_id bigint NOT NULL REFERENCES goals,
 capability text NOT NULL, instruction text NOT NULL,
 state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','leased','completed')),
 bot_id bigint REFERENCES bots, token uuid, expires_at timestamptz, result jsonb
);
CREATE INDEX items_goal ON items(goal_id);
CREATE TABLE attempts (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, item_id bigint NOT NULL REFERENCES items,
 bot_id bigint NOT NULL REFERENCES bots, claimed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 expires_at timestamptz NOT NULL, completed_at timestamptz
);
CREATE INDEX attempts_item ON attempts(item_id);
