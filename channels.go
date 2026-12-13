package main

import (
	"crypto/sha256"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"slices"

	"github.com/lib/pq"
)

type channelKey struct{}

func (s service) channelRoutes(m *http.ServeMux) {
	m.HandleFunc("POST /v1/channels", s.createChannel)
	m.HandleFunc("GET /v1/channels", s.list(`SELECT coalesce(jsonb_agg(to_jsonb(c)-'credential_hash' ORDER BY id DESC),'[]'::jsonb) FROM channels c`))
	m.HandleFunc("DELETE /v1/channels/{id}", s.revokeChannel)
	m.HandleFunc("GET /v1/feed", s.feed)
	m.HandleFunc("POST /v1/feed/{id}/events", s.feed)
}

func (s service) createChannel(w http.ResponseWriter, r *http.Request) {
	var in struct {
		Name  string        `json:"name"`
		Goals pq.Int64Array `json:"goal_ids"`
		Limit int           `json:"event_limit"`
		TTL   int           `json:"ttl_seconds"`
	}
	if !decode(r, w, &in) || !validText(in.Name, 128) || len(in.Goals) == 0 || len(in.Goals) > 32 ||
		in.Limit < 0 || in.Limit > 100 || in.TTL < 0 || in.TTL > 31536000 {
		bad(w)
		return
	}
	if in.TTL == 0 {
		in.TTL = 86400
	}
	token, digest, err := issueCredential()
	if failure(w, err) {
		return
	}
	var id int64
	ctx := r.Context()
	err = s.transaction(ctx, func(tx *sql.Tx) error {
		err := tx.QueryRowContext(ctx, `INSERT INTO channels(name,goal_ids,credential_hash,event_limit,expires_at)
			SELECT $1,$2::bigint[],$3,$4,clock_timestamp()+$5*interval '1 second'
			WHERE (SELECT count(*) FROM goals WHERE id=ANY($2) AND status<>'closed')=cardinality($2)
			RETURNING id`, in.Name, in.Goals, digest, in.Limit, in.TTL).Scan(&id)
		if errors.Is(err, sql.ErrNoRows) {
			return requestError{409, "expected distinct open goal IDs"}
		}
		if err != nil {
			return err
		}
		return audit(ctx, tx, "channel.created", id, map[string]any{
			"goal_ids": in.Goals, "event_limit": in.Limit, "ttl_seconds": in.TTL,
		})
	})
	if !failure(w, err) {
		respond(w, 201, map[string]any{"id": id, "channel_token": token})
	}
}

func (s service) revokeChannel(w http.ResponseWriter, r *http.Request) {
	id, ok := pathID(w, r)
	if !ok {
		return
	}
	ctx := r.Context()
	err := s.transaction(ctx, func(tx *sql.Tx) error {
		var revoked int64
		err := tx.QueryRowContext(ctx, `UPDATE channels SET revoked_at=clock_timestamp(),credential_hash=NULL
			WHERE id=$1 AND revoked_at IS NULL RETURNING id`, id).Scan(&revoked)
		if err != nil {
			return err
		}
		return audit(ctx, tx, "channel.revoked", id, nil)
	})
	if !failure(w, err) {
		w.WriteHeader(204)
	}
}

// Return a fixed set of status fields. The private descriptions, titles,
// messages and decisions in the owner inbox never leave this projection.
const feedSQL = `WITH inbox AS (SELECT (` + inboxSQL + `) AS payload),
	attention AS (
		SELECT (entry->>'goal_id')::bigint AS goal_id,count(*) AS notices FROM inbox,
			jsonb_each(payload) AS categories(kind,rows),jsonb_array_elements(rows) AS entry
		GROUP BY 1
	)
	SELECT coalesce(jsonb_agg(jsonb_build_object(
		'id',g.id,'status',g.status,'work_completed',g.work_completed,'unfinished',g.unfinished,
		'pending',g.pending,'notices',coalesce(a.notices,0),'pending_events',g.pending_events
	) ORDER BY g.id),'[]'::jsonb)
	FROM goal_digest g LEFT JOIN attention a ON a.goal_id=g.id WHERE g.id=ANY($2)`

func (s service) feed(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	digest, ok := ctx.Value(channelKey{}).([]byte)
	if !ok {
		w.WriteHeader(401)
		return
	}
	write := r.Method == http.MethodPost
	var gid int64
	var in goalEvent
	if write {
		if gid, ok = pathID(w, r); !ok {
			return
		}
		if !decode(r, w, &in) || !in.valid() {
			bad(w)
			return
		}
	}
	var summary json.RawMessage
	err := s.transaction(ctx, func(tx *sql.Tx) error {
		lock := " FOR SHARE"
		if write {
			lock = " FOR UPDATE"
		}
		var id int64
		var goals pq.Int64Array
		var remaining int
		err := tx.QueryRowContext(ctx, `SELECT id,goal_ids,event_limit-events_used FROM channels
			WHERE credential_hash=$1 AND expires_at>clock_timestamp()`+lock, digest).Scan(&id, &goals, &remaining)
		if errors.Is(err, sql.ErrNoRows) {
			return requestError{401, "channel unavailable"}
		}
		if err != nil {
			return err
		}
		if !write {
			return tx.QueryRowContext(ctx, feedSQL, true, goals).Scan(&summary)
		}
		if !slices.Contains(goals, gid) {
			return requestError{403, "event not authorized"}
		}
		in.Key = fmt.Sprintf("channel/%d/%x", id, sha256.Sum256([]byte(in.Key)))
		if remaining == 0 {
			// A caller that lost the last successful response can distinguish
			// an already committed event from a newly exhausted allowance.
			var duplicate bool
			if err := tx.QueryRowContext(ctx, "SELECT EXISTS(SELECT FROM goal_events WHERE goal_id=$1 AND event_key=$2)", gid, in.Key).Scan(&duplicate); err != nil {
				return err
			}
			if duplicate {
				return requestError{409, "event already recorded"}
			}
			return requestError{403, "event not authorized"}
		}
		if _, err := appendEvent(ctx, tx, gid, in); err != nil {
			return err
		}
		// Recheck the deadline after waiting for the goal lock. A conflict
		// or expired credential rolls back both the event and the allowance.
		var used int
		err = tx.QueryRowContext(ctx, `UPDATE channels SET events_used=events_used+1
			WHERE id=$1 AND expires_at>clock_timestamp() RETURNING events_used`, id).Scan(&used)
		if errors.Is(err, sql.ErrNoRows) {
			return requestError{401, "channel unavailable"}
		}
		if err != nil {
			return err
		}
		return audit(ctx, tx, "channel.event", id, map[string]any{"goal_id": gid, "events_used": used})
	})
	if !failure(w, err) {
		if write {
			w.WriteHeader(204)
		} else {
			respond(w, 200, summary)
		}
	}
}
