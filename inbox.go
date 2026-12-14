package main

import (
	"database/sql"
	"encoding/json"
	"errors"
	"net/http"
	"strings"
)

const botsSQL = `SELECT coalesce(jsonb_agg(jsonb_build_object(
    'id',b.id,'name',b.name,'status',b.status,'capabilities',b.capabilities,
    'authenticated',b.credential_hash IS NOT NULL,'cost_units',b.cost_units,'revoked_at',b.revoked_at,
    'last_poll_at',b.last_poll_at,'connector',b.connector,
    'recent',coalesce(b.last_poll_at>=statement_timestamp()-interval '2 minutes',false),
    'busy',EXISTS(SELECT FROM items i WHERE i.bot_id=b.id AND i.state='leased' AND i.expires_at>statement_timestamp()))
    ORDER BY b.id),'[]'::jsonb) FROM bots b`

const goalsSQL = `SELECT coalesce(jsonb_agg(to_jsonb(summary) ORDER BY priority DESC,id),'[]'::jsonb)
FROM (SELECT g.id,g.title,g.kind,g.priority,g.status,g.coordinator_id,g.backup_coordinator_id,g.auto_limit,g.auto_used,
    g.budget_units,g.worker_ids,g.artifact_readers,g.adaptive,g.target_at,coalesce((SELECT used FROM goal_spend WHERE goal_id=g.id),0) AS spent_units,
    count(i.id) FILTER(WHERE i.kind='work' AND i.state='completed') AS work_completed,
    count(i.id) FILTER(WHERE i.state='blocked') AS blocked,
    count(i.id) FILTER(WHERE i.state IN ('queued','leased')) AS unfinished,
    count(d.id) FILTER(WHERE d.status='pending') AS pending,
    max(i.id) AS latest_item_id
    FROM goals g LEFT JOIN items i ON i.goal_id=g.id LEFT JOIN decisions d ON d.item_id=i.id
    GROUP BY g.id) summary`

// Exhausted leases appear on demand, including after a service restart.
// No periodic sweeper needs permission to advance an approval.
const inboxSQL = `WITH available AS (
    SELECT g.id AS goal_id,g.title,i.id AS item_id,i.capability,
        coalesce(i.expires_at,i.created_at) AS waiting_since,
        candidates.count,candidates.active
    FROM items i JOIN goals g ON g.id=i.goal_id
    CROSS JOIN LATERAL (
        SELECT count(*) AS count,bool_or(e.hold IS NOT NULL OR
            coalesce(e.last_poll_at>=statement_timestamp()-interval '2 minutes',false)
            OR e.busy) AS active FROM eligible_workers e
        WHERE e.item_id=i.id AND (NOT $1 OR e.authenticated)
    ) candidates
    WHERE g.status='active' AND (i.state='queued' OR (i.state='leased' AND i.expires_at<=statement_timestamp()))
        AND (i.max_attempts IS NULL OR i.max_attempts>(SELECT count(*) FROM attempts WHERE item_id=i.id))
) SELECT jsonb_build_object(
    'holds',coalesce((SELECT jsonb_agg(to_jsonb(held) ORDER BY held.item_id) FROM (
        SELECT g.id AS goal_id,g.title,i.id AS item_id,i.capability,i.instruction,min(e.hold) AS reason
        FROM eligible_workers e JOIN items i ON i.id=e.item_id JOIN goals g ON g.id=i.goal_id
        WHERE NOT $1 OR e.authenticated GROUP BY g.id,i.id HAVING bool_and(e.hold IS NOT NULL)
    ) held),'[]'::jsonb),
    'decisions',coalesce((SELECT jsonb_agg(to_jsonb(d)||jsonb_build_object(
        'goal_id',g.id,'title',g.title,'goal_status',g.status,'proposal',i.result) ORDER BY d.id)
        FROM decisions d JOIN items i ON i.id=d.item_id JOIN goals g ON g.id=i.goal_id
        WHERE d.status='pending'),'[]'::jsonb),
    'stalled',coalesce((SELECT jsonb_agg(jsonb_build_object(
        'goal_id',g.id,'title',g.title,'goal_status',g.status,'item_id',i.id,'capability',i.capability,
        'instruction',i.instruction,'attempt_id',a.latest,'expires_at',i.expires_at) ORDER BY i.id)
        FROM items i JOIN goals g ON g.id=i.goal_id
        CROSS JOIN LATERAL (SELECT count(*) AS n,max(id) AS latest FROM attempts WHERE item_id=i.id) a
        WHERE i.state='leased' AND i.expires_at<=statement_timestamp() AND a.n>=i.max_attempts),'[]'::jsonb),
    'unmatched',coalesce((SELECT jsonb_agg(to_jsonb(a)-'count'-'active'-'waiting_since' ORDER BY item_id)
        FROM available a WHERE a.count=0),'[]'::jsonb),
    'waiting',coalesce((SELECT jsonb_agg(to_jsonb(a)-'count'-'active' ORDER BY item_id)
        FROM available a WHERE a.count>0 AND NOT a.active
        AND a.waiting_since<=statement_timestamp()-interval '2 minutes'),'[]'::jsonb))`

func (s service) list(query string, args ...any) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		var result json.RawMessage
		if !failure(w, s.db.QueryRowContext(r.Context(), query, args...).Scan(&result)) {
			respond(w, 200, result)
		}
	}
}

func (s service) decide(w http.ResponseWriter, r *http.Request) {
	id, ok := pathID(w, r)
	if !ok {
		return
	}
	var d struct {
		Action  string `json:"action"`
		Message string `json:"message"`
	}
	if !decode(r, w, &d) || (d.Action != "approve" && d.Action != "reject" && d.Action != "answer") ||
		(d.Action != "approve" && !validText(d.Message, 4096)) || len(d.Message) > 4096 || strings.ContainsRune(d.Message, 0) {
		bad(w)
		return
	}
	if !failure(w, s.resolve(r.Context(), id, d.Action, d.Message)) {
		w.WriteHeader(204)
	}
}

func (s service) recoverItem(w http.ResponseWriter, r *http.Request) {
	id, ok := pathID(w, r)
	if !ok {
		return
	}
	var in struct {
		AttemptID int64  `json:"attempt_id"`
		Action    string `json:"action"`
		Message   string `json:"message"`
	}
	if !decode(r, w, &in) || in.AttemptID <= 0 || (in.Action != "retry" && in.Action != "skip") || !validText(in.Message, 4096) {
		bad(w)
		return
	}
	ctx := r.Context()
	err := s.transaction(ctx, func(tx *sql.Tx) error {
		var goalID int64
		if err := tx.QueryRowContext(ctx, "SELECT goal_id FROM items WHERE id=$1", id).Scan(&goalID); err != nil {
			return err
		}
		g, err := lockGoal(ctx, tx, goalID)
		if err != nil {
			return err
		}
		if g.Status != "active" {
			return requestError{409, "active goal required"}
		}
		var current int64
		err = tx.QueryRowContext(ctx, `SELECT id FROM items WHERE id=$1 AND state='leased' AND expires_at<=clock_timestamp()
            AND max_attempts<=(SELECT count(*) FROM attempts WHERE item_id=$1)
            AND $2=(SELECT max(id) FROM attempts WHERE item_id=$1) FOR UPDATE`, id, in.AttemptID).Scan(&current)
		if errors.Is(err, sql.ErrNoRows) {
			return requestError{409, "expected the latest exhausted attempt"}
		}
		if err != nil {
			return err
		}
		_, err = tx.ExecContext(ctx, "INSERT INTO recoveries(attempt_id,action,message) VALUES($1,$2,$3)", in.AttemptID, in.Action, in.Message)
		if err != nil {
			return err
		}
		if in.Action == "retry" {
			_, err = tx.ExecContext(ctx, "UPDATE items SET max_attempts=max_attempts+1 WHERE id=$1", id)
			return err
		}
		if _, err = tx.ExecContext(ctx, `UPDATE items SET state='cancelled',token=NULL,expires_at=NULL WHERE id=$1`, id); err != nil {
			return err
		}
		if !g.Coordinator.Valid {
			return nil
		}
		return afterWork(ctx, tx, goalID, id, in.Message, "User skipped an exhausted item")
	})
	if !failure(w, err) {
		w.WriteHeader(204)
	}
}

// A progress message neither renews a lease nor completes an item.
func (s service) updateItem(w http.ResponseWriter, r *http.Request) {
	id, ok := pathID(w, r)
	if !ok {
		return
	}
	var in struct {
		BotID   int64  `json:"bot_id"`
		Token   string `json:"lease_token"`
		Message string `json:"message"`
	}
	if !decode(r, w, &in) || in.BotID <= 0 || in.Token == "" || !validText(in.Message, 2048) {
		bad(w)
		return
	}
	if !s.owns(w, r, in.BotID) {
		return
	}
	var updateID int64
	err := s.db.QueryRowContext(r.Context(), `WITH live AS MATERIALIZED (
        SELECT expires_at FROM items WHERE id=$1 AND bot_id=$2 AND token::text=$3 AND state='leased' FOR UPDATE
    ) INSERT INTO item_updates(attempt_id,message)
        SELECT a.id,$4 FROM attempts a JOIN live l ON l.expires_at=a.expires_at
        WHERE a.item_id=$1 AND a.bot_id=$2 AND l.expires_at>clock_timestamp() RETURNING id`,
		id, in.BotID, in.Token, in.Message).Scan(&updateID)
	if errors.Is(err, sql.ErrNoRows) {
		w.WriteHeader(409)
		return
	}
	if !failure(w, err) {
		respond(w, 201, map[string]int64{"id": updateID})
	}
}
