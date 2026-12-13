package main

import (
	"context"
	"database/sql"
	"errors"
	"net/http"

	"github.com/lib/pq"
)

var exchangeWorkers = map[string]bool{
	"GET /v1/me/messages": true, "POST /v1/me/messages/{id}/ack": true,
	"POST /v1/items/{id}/mail": true, "POST /v1/items/{id}/artifacts": true,
	"POST /v1/items/{id}/knowledge": true,
}

func collaborationWorker(pattern string) bool { return exchangeWorkers[pattern] }
func (s service) collaborationRoutes(m *http.ServeMux) {
	m.HandleFunc("POST /v1/items/{id}/mail", s.postMail(true))
	m.HandleFunc("POST /v1/goals/{id}/thread", s.postMail(false))
	m.HandleFunc("GET /v1/goals/{id}/thread", s.thread)
	m.HandleFunc("GET /v1/me/messages", s.myMail)
	m.HandleFunc("POST /v1/me/messages/{id}/ack", s.ackMail)
	m.HandleFunc("POST /v1/items/{id}/artifacts", s.createNote(true))
	m.HandleFunc("POST /v1/items/{id}/knowledge", s.readNote)
	m.HandleFunc("POST /v1/goals/{id}/knowledge", s.createNote(false))
	m.HandleFunc("GET /v1/goals/{id}/knowledge", s.listNotes)
	m.HandleFunc("GET /v1/knowledge/{id}/versions", s.versions)
	m.HandleFunc("PATCH /v1/knowledge/{id}", s.editNote)
}

// Only the message IDs attached to this attempt are acknowledged when it
// finishes. A crash, an expired lease or a later arrival leaves mail unread.
const deliverySQL = `WITH mail AS MATERIALIZED (
 SELECT m.id FROM recipients r JOIN messages m ON m.id=r.message_id
 WHERE r.bot_id=$2 AND m.goal_id=$1 AND r.acknowledged_at IS NULL AND m.expires_at>clock_timestamp()
 ORDER BY m.id LIMIT 16
), delivered AS (
 INSERT INTO delivered_messages(attempt_id,message_id)
 SELECT ($3::jsonb->>'attempt_id')::bigint,id FROM mail
), visible AS MATERIALIZED (
 SELECT id,title,source,source_item_id,source_bot_id,goal_id,kind,version,content,updated_at FROM current_knowledge
 WHERE NOT revoked AND $2=ANY(visible_to) AND (goal_id=$1 OR $1=ANY(shared_goals))
) SELECT $3::jsonb || jsonb_strip_nulls(jsonb_build_object(
 'messages',(SELECT jsonb_agg(to_jsonb(m)-'client_id' ORDER BY m.id) FROM messages m JOIN mail ON mail.id=m.id),
 'memory',(SELECT jsonb_agg(to_jsonb(entry)) FROM (
    SELECT * FROM visible WHERE kind='memory' ORDER BY updated_at DESC,id DESC LIMIT 8) entry),
 'artifacts',(SELECT jsonb_agg(to_jsonb(entry)-'content') FROM (
    SELECT * FROM visible WHERE kind='artifact' ORDER BY updated_at DESC,id DESC LIMIT 8) entry)
 ))`

func ackDelivered(ctx context.Context, tx *sql.Tx, itemID, botID int64) error {
	_, err := tx.ExecContext(ctx, `UPDATE recipients r SET acknowledged_at=clock_timestamp()
    FROM delivered_messages d WHERE d.message_id=r.message_id AND r.bot_id=$2 AND r.acknowledged_at IS NULL
    AND d.attempt_id=(SELECT max(id) FROM attempts WHERE item_id=$1)`, itemID, botID)
	return err
}

type workerLease struct {
	BotID int64  `json:"bot_id"`
	Token string `json:"lease_token"`
}

func (l workerLease) valid(s service, w http.ResponseWriter, r *http.Request) bool {
	if l.BotID <= 0 || l.Token == "" {
		bad(w)
		return false
	}
	return s.owns(w, r, l.BotID)
}
func (l workerLease) goal(ctx context.Context, tx *sql.Tx, item int64) (int64, error) {
	var gid int64
	err := tx.QueryRowContext(ctx, `WITH live AS MATERIALIZED(
    SELECT goal_id,expires_at FROM items WHERE id=$1 AND bot_id=$2 AND state='leased' AND token::text=$3 FOR UPDATE
 ) SELECT goal_id FROM live WHERE expires_at>clock_timestamp()`, item, l.BotID, l.Token).Scan(&gid)
	if errors.Is(err, sql.ErrNoRows) {
		return 0, requestError{409, "claim is no longer valid"}
	}
	return gid, err
}

type letter struct {
	workerLease
	mailDraft
}

type mailDraft struct {
	Kind      string        `json:"kind"`
	Body      string        `json:"body"`
	To        pq.Int64Array `json:"to"`
	Broadcast bool          `json:"broadcast"`
	Reply     *int64        `json:"reply_to"`
	ClientID  string        `json:"client_id"`
	TTL       int           `json:"ttl_seconds"`
}

func (in mailDraft) valid() bool {
	return validText(in.Body, 2048) && validText(in.ClientID, 128) && len(in.To) <= 32 &&
		in.Broadcast != (len(in.To) > 0) && in.TTL >= 0 && in.TTL <= 604800 &&
		(in.Kind == "note" || in.Kind == "help" || in.Kind == "reply") && (in.Kind == "reply") == (in.Reply != nil)
}

func (s service) insertMail(ctx context.Context, tx *sql.Tx, goalID int64, source any, sender int64, in mailDraft) (int64, error) {
	if !in.valid() {
		return 0, requestError{400, "invalid message"}
	}
	if in.TTL == 0 {
		in.TTL = 86400
	}
	var mid int64
	var from any
	if sender != 0 {
		from = sender
	}
	if in.Reply != nil {
		// Reply only to a visible conversation in this goal.
		var visible bool
		if err := tx.QueryRowContext(ctx, `SELECT EXISTS(SELECT FROM messages m WHERE id=$1 AND goal_id=$2
           AND expires_at>clock_timestamp() AND ($3::bigint IS NULL OR from_bot=$3 OR
             EXISTS(SELECT FROM recipients WHERE message_id=m.id AND bot_id=$3)))`, *in.Reply, goalID, from).Scan(&visible); err != nil {
			return 0, err
		}
		if !visible {
			return 0, requestError{409, "message unavailable"}
		}
	}
	var recipients pq.Int64Array
	if err := tx.QueryRowContext(ctx, `SELECT coalesce(array_agg(m.bot_id),'{}')
        FROM goal_members m JOIN bots b ON b.id=m.bot_id
        WHERE m.goal_id=$1 AND m.bot_id<>$2 AND ($3 OR m.bot_id=ANY($4))
        AND b.status='ready' AND (NOT $5 OR b.credential_hash IS NOT NULL)`,
		goalID, sender, in.Broadcast, in.To, s.admin != "").Scan(&recipients); err != nil {
		return 0, err
	}
	if len(recipients) == 0 || (!in.Broadcast && len(recipients) != len(in.To)) {
		return 0, requestError{409, "expected participating recipient identities"}
	}
	err := tx.QueryRowContext(ctx, `INSERT INTO messages(goal_id,item_id,from_bot,kind,body,client_id,reply_to,expires_at)
        VALUES($1,$2,$3,$4,$5,$6,$7,clock_timestamp()+$8*interval '1 second')
        ON CONFLICT DO NOTHING RETURNING id`, goalID, source, from, in.Kind, in.Body, in.ClientID, in.Reply, in.TTL).Scan(&mid)
	if errors.Is(err, sql.ErrNoRows) {
		return 0, requestError{409, "message already sent"}
	}
	if err != nil {
		return 0, err
	}
	_, err = tx.ExecContext(ctx, "INSERT INTO recipients(message_id,bot_id) SELECT $1,unnest($2::bigint[])", mid, recipients)
	return mid, err
}

func (s service) postMail(worker bool) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		id, ok := pathID(w, r)
		if !ok {
			return
		}
		var in letter
		if !decode(r, w, &in) || !in.mailDraft.valid() || (!worker && (in.BotID != 0 || in.Token != "")) {
			bad(w)
			return
		}
		if worker && !in.workerLease.valid(s, w, r) {
			return
		}
		ctx := r.Context()
		var mid int64
		err := s.transaction(ctx, func(tx *sql.Tx) error {
			goalID := id
			var source any
			if worker {
				var err error
				goalID, err = in.goal(ctx, tx, id)
				if err != nil {
					return err
				}
				source = id
			}
			var allowed bool
			if err := tx.QueryRowContext(ctx, "SELECT status<>'closed' FROM goals WHERE id=$1", goalID).Scan(&allowed); err != nil {
				return err
			}
			if !allowed {
				return requestError{409, "goal is closed"}
			}
			var err error
			mid, err = s.insertMail(ctx, tx, goalID, source, in.BotID, in.mailDraft)
			return err
		})
		if !failure(w, err) {
			respond(w, 201, map[string]int64{"id": mid})
		}
	}
}

func (s service) thread(w http.ResponseWriter, r *http.Request) {
	id, ok := pathID(w, r)
	if !ok {
		return
	}
	s.list(`SELECT coalesce(jsonb_agg(to_jsonb(l) ORDER BY id),'[]'::jsonb) FROM (
    SELECT m.*,(SELECT jsonb_agg(jsonb_build_object('bot_id',bot_id,'acknowledged_at',acknowledged_at) ORDER BY bot_id)
      FROM recipients WHERE message_id=m.id) AS recipients
    FROM messages m WHERE m.goal_id=$1 ORDER BY m.id DESC LIMIT 100) l`, id)(w, r)
}
func (s service) myMail(w http.ResponseWriter, r *http.Request) {
	id, ok := r.Context().Value(workerKey{}).(int64)
	if !ok {
		w.WriteHeader(401)
		return
	}
	s.list(`SELECT coalesce(jsonb_agg(to_jsonb(l)-'client_id' ORDER BY id),'[]'::jsonb) FROM (
    SELECT m.* FROM recipients rc JOIN messages m ON m.id=rc.message_id JOIN goals g ON g.id=m.goal_id
    WHERE rc.bot_id=$1 AND rc.acknowledged_at IS NULL AND m.expires_at>clock_timestamp()
    AND g.status<>'closed' ORDER BY m.id LIMIT 100) l`, id)(w, r)
}
func (s service) ackMail(w http.ResponseWriter, r *http.Request) {
	mid, ok := pathID(w, r)
	if !ok {
		return
	}
	id, ok := r.Context().Value(workerKey{}).(int64)
	if !ok {
		w.WriteHeader(401)
		return
	}
	res, err := s.db.ExecContext(r.Context(), `UPDATE recipients SET acknowledged_at=coalesce(acknowledged_at,clock_timestamp())
 WHERE bot_id=$1 AND message_id=$2 AND EXISTS(SELECT FROM messages WHERE id=$2 AND expires_at>clock_timestamp())`, id, mid)
	if failure(w, err) {
		return
	}
	if n, _ := res.RowsAffected(); n == 0 {
		w.WriteHeader(404)
		return
	}
	w.WriteHeader(204)
}
