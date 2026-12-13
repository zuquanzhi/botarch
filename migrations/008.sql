-- Costs are fixed owner-supplied units charged when a lease is issued.
-- Existing registrations are free. Priced attempts require both limits.
CREATE TABLE workspace_policy (
    id integer PRIMARY KEY CHECK (id=1),
    stopped boolean NOT NULL DEFAULT false,
    daily_limit_units bigint NOT NULL DEFAULT 0 CHECK (daily_limit_units >= 0),
    review_capabilities text[] NOT NULL DEFAULT '{}'
);
INSERT INTO workspace_policy(id) VALUES (1);
ALTER TABLE bots
    ADD COLUMN cost_units integer NOT NULL DEFAULT 0 CHECK (cost_units>=0),
    ADD COLUMN revoked_at timestamptz;
ALTER TABLE goals
    ADD COLUMN budget_units bigint NOT NULL DEFAULT 0 CHECK (budget_units>=0),
    ADD COLUMN worker_ids bigint[] NOT NULL DEFAULT '{}',
    ADD COLUMN target_at timestamptz,
    ADD COLUMN adaptive boolean NOT NULL DEFAULT false;
ALTER TABLE items ADD COLUMN approved boolean NOT NULL DEFAULT false;
UPDATE items i SET approved=true FROM decisions d
WHERE d.item_id=i.source_item_id AND d.status='approved' AND i.kind='work';
ALTER TABLE attempts ADD COLUMN cost_units integer NOT NULL DEFAULT 0 CHECK (cost_units>=0);
CREATE INDEX attempts_paid ON attempts(claimed_at) WHERE cost_units>0;
CREATE TABLE audit_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event text NOT NULL,
    subject_id bigint,
    detail jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE VIEW goal_spend AS
    SELECT i.goal_id,sum(a.cost_units) AS used
    FROM attempts a JOIN items i ON i.id=a.item_id WHERE a.cost_units>0 GROUP BY i.goal_id;
CREATE VIEW current_policy AS
    SELECT p.*, coalesce((SELECT sum(cost_units) FROM attempts
        WHERE cost_units>0 AND claimed_at >= date_trunc('day',statement_timestamp(),'UTC')),0) AS today_units
    FROM workspace_policy p;

-- A common eligibility view keeps claim and operator diagnostics in sync.
CREATE VIEW eligible_workers AS
SELECT i.id AS item_id,b.id AS bot_id,b.cost_units,b.last_poll_at,
    b.credential_hash IS NOT NULL AS authenticated,
    EXISTS(SELECT FROM items live WHERE live.bot_id=b.id AND live.state='leased'
        AND live.expires_at>statement_timestamp()) AS busy,
    CASE
        WHEN p.stopped THEN 'stopped'
        WHEN i.kind='work' AND i.capability=ANY(p.review_capabilities) AND NOT i.approved THEN 'approval'
        WHEN b.cost_units>0 AND coalesce(spend.used,0)+b.cost_units>g.budget_units THEN 'goal_budget'
        WHEN b.cost_units>0 AND p.today_units+b.cost_units>p.daily_limit_units THEN 'daily_budget'
    END AS hold
FROM items i JOIN goals g ON g.id=i.goal_id
JOIN bots b ON b.status='ready' AND i.capability=ANY(b.capabilities)
CROSS JOIN current_policy p LEFT JOIN goal_spend spend ON spend.goal_id=g.id
WHERE g.status='active'
  AND (i.state='queued' OR (i.state='leased' AND i.expires_at<=statement_timestamp()))
  AND (i.max_attempts IS NULL OR (SELECT count(*) FROM attempts WHERE item_id=i.id)<i.max_attempts)
  AND ((i.kind='work' AND (cardinality(g.worker_ids)=0 OR b.id=ANY(g.worker_ids)))
    OR (i.kind='coordination' AND (g.coordinator_id=b.id OR (
        g.backup_coordinator_id=b.id AND (i.state='leased' OR i.created_at<=statement_timestamp()-interval '2 minutes')))));
