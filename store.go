package main

import (
	"context"
	"database/sql"
	_ "embed"
	"encoding/json"
	"time"

	"github.com/lib/pq"
)

//go:embed migrations/001.sql
var initial string

//go:embed migrations/002.sql
var credentials string

//go:embed migrations/003.sql
var capacityIndex string

//go:embed migrations/004.sql
var coordination string

//go:embed migrations/005.sql
var presence string

//go:embed migrations/006.sql
var standby string

//go:embed migrations/007.sql
var blockers string

//go:embed migrations/008.sql
var safeguards string

//go:embed migrations/009.sql
var parallelWork string

//go:embed migrations/010.sql
var sharing string

//go:embed migrations/011.sql
var reviews string

//go:embed migrations/012.sql
var channels string

//go:embed migrations/013.sql
var outputReaders string

//go:embed migrations/014.sql
var connectorAccess string

func migrate(ctx context.Context, db *sql.DB) error {
	tx, e := db.BeginTx(ctx, nil)
	if e != nil {
		return e
	}
	defer tx.Rollback()
	_, e = tx.ExecContext(ctx, "SELECT pg_advisory_xact_lock(21581731)")
	if e != nil {
		return e
	}
	_, e = tx.ExecContext(ctx, "CREATE TABLE IF NOT EXISTS botarch_versions(version integer PRIMARY KEY)")
	if e != nil {
		return e
	}
	for i, statement := range []string{initial, credentials, capacityIndex, coordination, presence, standby, blockers, safeguards, parallelWork, sharing, reviews, channels, outputReaders, connectorAccess} {
		var applied bool
		e = tx.QueryRowContext(ctx, "SELECT EXISTS(SELECT FROM botarch_versions WHERE version=$1)", i+1).Scan(&applied)
		if e != nil {
			return e
		}
		if !applied {
			if _, e = tx.ExecContext(ctx, statement); e != nil {
				return e
			}
			if _, e = tx.ExecContext(ctx, "INSERT INTO botarch_versions VALUES($1)", i+1); e != nil {
				return e
			}
		}
	}
	return tx.Commit()
}

type service struct {
	db           *sql.DB
	lease        time.Duration
	admin        string
	connectorURL string
}
type Goal struct {
	Kind                string         `json:"kind"`
	Title               string         `json:"title"`
	InitialRequest      string         `json:"initial_request,omitempty"`
	Priority            int32          `json:"priority"`
	Constraints         string         `json:"constraints"`
	SuccessCriteria     string         `json:"success_criteria"`
	CoordinatorID       *int64         `json:"coordinator_id"`
	BackupCoordinatorID *int64         `json:"backup_coordinator_id"`
	AutoCapabilities    pq.StringArray `json:"auto_capabilities"`
	AutoLimit           int            `json:"auto_limit"`
	BudgetUnits         int64          `json:"budget_units"`
	WorkerIDs           pq.Int64Array  `json:"worker_ids"`
	ArtifactReaders     pq.Int64Array  `json:"artifact_readers"`
	TargetAt            *time.Time     `json:"target_at"`
	Adaptive            bool           `json:"adaptive"`
}
type Bot struct {
	Name         string         `json:"name"`
	Capabilities pq.StringArray `json:"capabilities"`
	Status       string         `json:"status"`
	CostUnits    int32          `json:"cost_units,omitempty"`
	Connector    bool           `json:"connector,omitempty"`
}
type Work struct {
	Capability  string `json:"capability"`
	Instruction string `json:"instruction"`
}
type Completion struct {
	BotID   int64           `json:"bot_id"`
	Token   string          `json:"lease_token"`
	Result  json.RawMessage `json:"result"`
	Outcome string          `json:"outcome,omitempty"`
	Handoff *handoff        `json:"handoff,omitempty"`
}

func (s service) transaction(ctx context.Context, fn func(*sql.Tx) error) error {
	tx, err := s.db.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelReadCommitted})
	if err != nil {
		return err
	}
	defer tx.Rollback()
	if err := fn(tx); err != nil {
		return err
	}
	return tx.Commit()
}

// Serialize grants and extensions per bot. Read capacity in a separate
// READ COMMITTED statement after the previous lock holder has committed.
func (s service) withBotLock(ctx context.Context, id int64, fn func(*sql.Tx) error) error {
	return s.transaction(ctx, func(tx *sql.Tx) error {
		if err := tx.QueryRowContext(ctx, "SELECT id FROM bots WHERE id=$1 FOR NO KEY UPDATE", id).Scan(&id); err != nil {
			return err
		}
		return fn(tx)
	})
}

// ranked_workers filters the statement snapshot. Keep state and expiry on
// the actual locked rows too: PostgreSQL rechecks these predicates when a
// concurrent transaction commits a new lease or pauses the goal mid-query.
const claimSQL = `WITH candidate AS (
 SELECT i.id,e.cost_units FROM items i JOIN goals g ON g.id=i.goal_id
 JOIN ranked_workers e ON e.item_id=i.id AND e.bot_id=$1
 WHERE g.status='active'
   AND (i.state='queued' OR (i.state='leased' AND i.expires_at<=statement_timestamp()))
   AND (NOT g.adaptive OR i.kind='coordination'
    OR coalesce(i.expires_at,i.created_at)<=statement_timestamp()-interval '15 seconds'
    OR NOT EXISTS(SELECT FROM ranked_workers faster WHERE faster.item_id=i.id
        AND faster.authenticated AND faster.score>e.score
        AND faster.last_poll_at>statement_timestamp()-interval '30 seconds'))
 ORDER BY g.priority::numeric+CASE WHEN g.adaptive THEN
    floor(extract(epoch FROM statement_timestamp()-i.created_at)/3600)
    + CASE WHEN g.target_at<=statement_timestamp() THEN 20
        WHEN g.target_at<=statement_timestamp()+interval '1 day' THEN 10 ELSE 0 END
    ELSE 0 END DESC,g.target_at NULLS LAST,i.id
 FOR SHARE OF g SKIP LOCKED FOR UPDATE OF i SKIP LOCKED LIMIT 1
), claimed AS (
 UPDATE items i SET state='leased',bot_id=$1,token=gen_random_uuid(),
 expires_at=clock_timestamp()+$2::bigint*interval '1 millisecond'
 FROM candidate c WHERE i.id=c.id RETURNING i.*,c.cost_units
), logged AS (
 INSERT INTO attempts(item_id,bot_id,expires_at,cost_units) SELECT id,bot_id,expires_at,cost_units FROM claimed RETURNING id
) SELECT c.goal_id,c.kind,jsonb_build_object('id',c.id,'goal_id',c.goal_id,'capability',c.capability,
 'instruction',c.instruction,'kind',c.kind,'source_item_id',c.source_item_id,'reason',c.reason,'branch_index',c.branch_index,
 'attempt_id',a.id,'lease_token',c.token,'expires_at',c.expires_at) FROM claimed c CROSS JOIN logged a`

// Recheck the deadline after acquiring the row lock. Otherwise a statement
// that waited on a locked item could accept a now-expired completion.
const completeSQL = `WITH current AS MATERIALIZED (
 SELECT id,expires_at FROM items WHERE id=$1 AND bot_id=$2 AND token::text=$3 AND state='leased' FOR UPDATE
), done AS (
 UPDATE items i SET state=$5,result=$4::jsonb,token=NULL
 FROM current c WHERE i.id=c.id AND c.expires_at>clock_timestamp()
 RETURNING i.id,i.bot_id,i.expires_at,i.kind
) UPDATE attempts a SET completed_at=clock_timestamp() FROM done
 WHERE a.item_id=done.id AND a.bot_id=done.bot_id AND a.expires_at=done.expires_at RETURNING done.kind`

const progressSQL = `SELECT to_jsonb(g)||jsonb_build_object('total',count(i.id),
 'spent_units',coalesce((SELECT used FROM goal_spend WHERE goal_id=g.id),0),
 'completed',count(i.id) FILTER(WHERE i.state='completed'),
 'blocked',count(i.id) FILTER(WHERE i.state='blocked'),
 'work_completed',count(i.id) FILTER(WHERE i.state='completed' AND i.kind='work'),
 'decisions',coalesce((SELECT jsonb_agg(to_jsonb(d) ORDER BY d.id)
 FROM decisions d JOIN items di ON di.id=d.item_id WHERE di.goal_id=g.id),'[]'::jsonb),
 'items',coalesce(
 jsonb_agg((to_jsonb(i)-'token')||jsonb_build_object('review',(SELECT to_jsonb(r) FROM item_reviews r WHERE r.item_id=i.id),'attempts',coalesce(
 (SELECT jsonb_agg(to_jsonb(a)||jsonb_build_object('updates',coalesce(
 (SELECT jsonb_agg(to_jsonb(u) ORDER BY u.id) FROM item_updates u WHERE u.attempt_id=a.id),'[]'::jsonb),
 'recovery',to_jsonb(r)) ORDER BY a.id)
 FROM attempts a LEFT JOIN recoveries r ON r.attempt_id=a.id WHERE a.item_id=i.id),'[]'::jsonb))
 ORDER BY i.id) FILTER(WHERE i.id IS NOT NULL),'[]'::jsonb))
 FROM goals g LEFT JOIN items i ON i.goal_id=g.id WHERE g.id=$1 GROUP BY g.id`
