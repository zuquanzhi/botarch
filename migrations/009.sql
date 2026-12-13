-- Serial successors use slot zero. Siblings have distinct slots on the same
-- immutable proposal. The joined turn is the only slot-zero successor.
ALTER TABLE items DROP CONSTRAINT items_source_item_id_key,
    ADD COLUMN branch_index smallint NOT NULL DEFAULT 0 CHECK (branch_index BETWEEN 0 AND 6),
    ADD UNIQUE(source_item_id, branch_index);
ALTER TABLE goals ADD COLUMN success_criteria text NOT NULL DEFAULT '';
CREATE TABLE item_reviews (
    item_id bigint PRIMARY KEY REFERENCES items,
    rating smallint NOT NULL CHECK (rating BETWEEN 1 AND 5),
    comment text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE VIEW skill_stats AS
SELECT a.bot_id,i.capability,count(*) AS attempts,
  count(*) FILTER(WHERE a.completed_at IS NOT NULL AND i.state='completed') AS successes,
  count(*) FILTER(WHERE a.completed_at IS NULL AND a.expires_at<=statement_timestamp()) AS expired,
  count(*) FILTER(WHERE a.completed_at IS NOT NULL AND i.state='blocked') AS blocked,
  round(avg(extract(epoch FROM a.completed_at-a.claimed_at)),2) AS avg_seconds,
  round(avg(r.rating),2) AS avg_rating,sum(a.cost_units) AS cost_units
FROM attempts a JOIN items i ON i.id=a.item_id
LEFT JOIN item_reviews r ON r.item_id=i.id AND a.completed_at IS NOT NULL
GROUP BY a.bot_id,i.capability;

-- Default goals keep first-claim semantics. Adaptive routing gives a better
-- recently polling worker a short head start, never a permanent reservation.
CREATE VIEW ranked_workers AS
SELECT e.*,coalesce(st.avg_rating,3)*10
    + 30.0*(coalesce(st.successes,0)+1)/(coalesce(st.attempts,0)+2)
    - least(15,coalesce(st.avg_seconds,0)/10)
    - least(15,ln(1.0+e.cost_units)) AS score
FROM eligible_workers e JOIN items i ON i.id=e.item_id
LEFT JOIN skill_stats st ON st.bot_id=e.bot_id AND st.capability=i.capability
WHERE NOT e.busy AND e.hold IS NULL;
