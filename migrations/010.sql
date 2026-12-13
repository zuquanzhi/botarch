CREATE TABLE messages (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 goal_id bigint NOT NULL REFERENCES goals,
 item_id bigint REFERENCES items,
 from_bot bigint REFERENCES bots,
 reply_to bigint REFERENCES messages,
 kind text NOT NULL CHECK(kind IN ('note','help','reply')),
 body text NOT NULL,
 client_id text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 expires_at timestamptz NOT NULL
);
CREATE UNIQUE INDEX messages_dedupe ON messages(goal_id,coalesce(from_bot,0),client_id);
CREATE TABLE recipients (
 message_id bigint NOT NULL REFERENCES messages,
 bot_id bigint NOT NULL REFERENCES bots,
 acknowledged_at timestamptz,
 PRIMARY KEY(message_id,bot_id)
);
CREATE INDEX unread_messages ON recipients(bot_id,message_id) WHERE acknowledged_at IS NULL;
CREATE TABLE delivered_messages(
 attempt_id bigint REFERENCES attempts,
 message_id bigint REFERENCES messages,
 PRIMARY KEY(attempt_id,message_id)
);
CREATE VIEW goal_members AS
 SELECT id AS goal_id,coordinator_id AS bot_id FROM goals WHERE coordinator_id IS NOT NULL
 UNION SELECT id,backup_coordinator_id FROM goals WHERE backup_coordinator_id IS NOT NULL
 UNION SELECT id,unnest(worker_ids) FROM goals
 UNION SELECT i.goal_id,a.bot_id FROM attempts a JOIN items i ON i.id=a.item_id;

CREATE TABLE knowledge (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 goal_id bigint NOT NULL REFERENCES goals,
 source_item_id bigint REFERENCES items,
 source_bot_id bigint REFERENCES bots,
 source text NOT NULL,
 title text NOT NULL,
 kind text NOT NULL CHECK(kind IN ('memory','artifact')),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE knowledge_versions (
 knowledge_id bigint NOT NULL REFERENCES knowledge,
 version integer NOT NULL,
 content text NOT NULL,
 visible_to bigint[] NOT NULL DEFAULT '{}',
 shared_goals bigint[] NOT NULL DEFAULT '{}',
 revoked boolean NOT NULL DEFAULT false,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(knowledge_id,version)
);
CREATE VIEW current_knowledge AS SELECT k.*,v.version,v.content,v.visible_to,v.shared_goals,v.revoked,
 v.created_at AS updated_at FROM knowledge k
 CROSS JOIN LATERAL (SELECT * FROM knowledge_versions v WHERE v.knowledge_id=k.id ORDER BY version DESC LIMIT 1) v;
