-- A connector can take specialist work only after explicit inclusion by
-- the owner. Ordinary bots retain their existing scheduling semantics.
ALTER TABLE bots ADD COLUMN connector boolean NOT NULL DEFAULT false,
    ADD CONSTRAINT connector_specialist CHECK (NOT connector OR NOT ('coordinate'=ANY(capabilities)));

-- A retry can recover the same live receipt after a restart. Receipts are
-- separate from both the internal lease and the public attempt history.
CREATE TABLE connector_claims (
    attempt_id bigint PRIMARY KEY REFERENCES attempts,
    bot_id bigint NOT NULL REFERENCES bots,
    request_hash bytea NOT NULL,
    receipt uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
    finish_by timestamptz NOT NULL,
    UNIQUE(bot_id, request_hash)
);
CREATE INDEX connector_deadlines ON connector_claims(finish_by);

-- Keep the scheduler, inbox and adaptive ranking on one eligibility rule.
CREATE OR REPLACE VIEW eligible_workers AS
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
  AND ((i.kind='work' AND (b.id=ANY(g.worker_ids) OR (NOT b.connector AND cardinality(g.worker_ids)=0)))
    OR (i.kind='coordination' AND (g.coordinator_id=b.id OR (
        g.backup_coordinator_id=b.id AND (i.state='leased' OR i.created_at<=statement_timestamp()-interval '2 minutes')))));
