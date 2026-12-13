CREATE TABLE goal_schedules (
 goal_id bigint PRIMARY KEY REFERENCES goals,
 next_at timestamptz NOT NULL,
 every_seconds integer NOT NULL CHECK(every_seconds=0 OR every_seconds BETWEEN 60 AND 31536000),
 remaining integer NOT NULL CHECK(remaining BETWEEN 0 AND 100),
 instruction text NOT NULL,
 CHECK (remaining<=1 OR every_seconds>0)
);
CREATE TABLE goal_events (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 goal_id bigint NOT NULL REFERENCES goals,
 event_key text NOT NULL,
 message text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 turn_id bigint UNIQUE REFERENCES items,
 UNIQUE(goal_id,event_key)
);
CREATE INDEX pending_events ON goal_events(goal_id,id) WHERE turn_id IS NULL;
CREATE INDEX due_goals ON goal_schedules(next_at) WHERE remaining>0;
CREATE INDEX items_latest ON items(goal_id,id DESC);

CREATE VIEW goal_digest AS
 SELECT g.id,g.title,g.kind,g.priority,g.status,g.coordinator_id,g.success_criteria,g.target_at,
    g.auto_used,g.auto_limit,g.budget_units,coalesce(spend.used,0) AS spent_units,
    summary.work_completed,summary.unfinished,summary.today,summary.week,
    (SELECT count(*) FROM decisions d JOIN items i ON i.id=d.item_id WHERE i.goal_id=g.id AND d.status='pending') AS pending,
    (SELECT count(*) FROM goal_events e WHERE e.goal_id=g.id AND e.turn_id IS NULL) AS pending_events,
    (SELECT next_at FROM goal_schedules s WHERE s.goal_id=g.id AND s.remaining>0) AS next_review,
    recent.id AS last_item_id,recent.state AS last_state,recent.capability AS last_capability,
    recent.instruction AS latest_instruction,
    CASE WHEN recent.kind='coordination' AND recent.result->>'action'='report' THEN recent.id END AS open_report_id,
    (SELECT i.result->>'message' FROM items i WHERE i.goal_id=g.id AND i.kind='coordination'
        AND i.result->>'action'='report' ORDER BY id DESC LIMIT 1) AS report,
    (SELECT i.result->'plan' FROM items i WHERE i.goal_id=g.id AND i.kind='coordination'
        AND i.result ? 'plan' ORDER BY id DESC LIMIT 1) AS plan
 FROM goals g LEFT JOIN goal_spend spend ON spend.goal_id=g.id
 LEFT JOIN LATERAL (SELECT * FROM items WHERE goal_id=g.id ORDER BY id DESC LIMIT 1) recent ON true
 CROSS JOIN LATERAL (
    SELECT count(*) FILTER(WHERE i.kind='work' AND i.state='completed') AS work_completed,
        count(*) FILTER(WHERE i.state IN ('queued','leased')) AS unfinished,
        count(*) FILTER(WHERE i.kind='work' AND i.state='completed' AND a.completed_at>=statement_timestamp()-interval '24 hours') AS today,
        count(*) FILTER(WHERE i.kind='work' AND i.state='completed' AND a.completed_at>=statement_timestamp()-interval '7 days') AS week
    FROM items i LEFT JOIN attempts a ON a.item_id=i.id AND a.completed_at IS NOT NULL WHERE i.goal_id=g.id
 ) summary;
