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
	for i, statement := range []string{initial, credentials, capacityIndex} {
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
	db    *sql.DB
	lease time.Duration
	admin string
}
type Goal struct {
	Kind     string `json:"kind"`
	Title    string `json:"title"`
	Priority int32  `json:"priority"`
}
type Bot struct {
	Name         string         `json:"name"`
	Capabilities pq.StringArray `json:"capabilities"`
	Status       string         `json:"status"`
}
type Work struct {
	Capability  string `json:"capability"`
	Instruction string `json:"instruction"`
}
type Completion struct {
	BotID  int64           `json:"bot_id"`
	Token  string          `json:"lease_token"`
	Result json.RawMessage `json:"result"`
}

// Serialize grants and extensions per bot. The lease check must run in a
// separate READ COMMITTED statement after the lock, so it sees the previous
// holder's commit even when this transaction started before that commit.
func (s service) withBotLock(ctx context.Context, id int64, fn func(*sql.Tx) error) error {
	tx, err := s.db.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelReadCommitted})
	if err != nil {
		return err
	}
	defer tx.Rollback()
	if err := tx.QueryRowContext(ctx, "SELECT id FROM bots WHERE id=$1 FOR NO KEY UPDATE", id).Scan(&id); err != nil {
		return err
	}
	if err := fn(tx); err != nil {
		return err
	}
	return tx.Commit()
}

const claimSQL = `WITH candidate AS (
 SELECT i.id FROM items i JOIN goals g ON g.id=i.goal_id JOIN bots b ON b.id=$1
 WHERE b.status='ready' AND g.status='active' AND i.capability=ANY(b.capabilities)
 AND NOT EXISTS (SELECT FROM items WHERE bot_id=$1 AND state='leased' AND expires_at>statement_timestamp())
 AND (i.state='queued' OR (i.state='leased' AND i.expires_at<=clock_timestamp()))
 ORDER BY g.priority DESC,i.id FOR UPDATE OF i SKIP LOCKED LIMIT 1
), claimed AS (
 UPDATE items i SET state='leased',bot_id=$1,token=gen_random_uuid(),
 expires_at=clock_timestamp()+$2::bigint*interval '1 millisecond'
 FROM candidate c WHERE i.id=c.id RETURNING i.*
), logged AS (
 INSERT INTO attempts(item_id,bot_id,expires_at) SELECT id,bot_id,expires_at FROM claimed
) SELECT jsonb_build_object('id',id,'goal_id',goal_id,'capability',capability,'instruction',instruction,
 'lease_token',token,'expires_at',expires_at) FROM claimed`
const completeSQL = `WITH done AS (
 UPDATE items SET state='completed',result=$4::jsonb,token=NULL
 WHERE id=$1 AND bot_id=$2 AND token::text=$3 AND state='leased' AND expires_at>clock_timestamp()
 RETURNING id,bot_id,expires_at
) UPDATE attempts a SET completed_at=clock_timestamp() FROM done
 WHERE a.item_id=done.id AND a.bot_id=done.bot_id AND a.expires_at=done.expires_at RETURNING a.item_id`
const progressSQL = `SELECT to_jsonb(g)||jsonb_build_object('total',count(i.id),
 'completed',count(i.id) FILTER(WHERE i.state='completed'),'items',coalesce(
 jsonb_agg((to_jsonb(i)-'token')||jsonb_build_object('attempts',coalesce(
 (SELECT jsonb_agg(to_jsonb(a) ORDER BY a.id) FROM attempts a WHERE a.item_id=i.id),'[]'::jsonb))
 ORDER BY i.id) FILTER(WHERE i.id IS NOT NULL),'[]'::jsonb))
 FROM goals g LEFT JOIN items i ON i.goal_id=g.id WHERE g.id=$1 GROUP BY g.id`
