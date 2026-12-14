package main

import (
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/json"
	"errors"
	"log"
	"mime"
	"net/http"
	"regexp"
	"strings"
	"time"
)

// Only this mux can be placed behind a connector's authenticated HTTPS
// endpoint. It cannot route to the workspace, owner API or raw worker API.
func (s service) connectorRoutes() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /v1/connector/status", s.connectorStatus)
	mux.HandleFunc("POST /v1/connector/claim", s.connectorClaim)
	mux.HandleFunc("POST /v1/connector/complete", s.connectorFinish(false))
	mux.HandleFunc("POST /v1/connector/block", s.connectorFinish(true))
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "no-store")
		w.Header().Set("X-Content-Type-Options", "nosniff")
		token, ok := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
		if !ok || token == "" || len(r.Header.Values("Authorization")) != 1 || s.admin == "" || s.connectorURL == "" {
			w.WriteHeader(401)
			return
		}
		if r.URL.RawQuery != "" || r.Header.Get("Origin") != "" {
			bad(w)
			return
		}
		if r.Method == http.MethodPost {
			media, _, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
			if err != nil || media != "application/json" {
				w.WriteHeader(415)
				return
			}
		}
		hash := sha256.Sum256([]byte(token))
		var id int64
		err := s.db.QueryRowContext(r.Context(), `SELECT id FROM bots
			WHERE connector AND credential_hash=$1 AND status='ready'`, hash[:]).Scan(&id)
		if errors.Is(err, sql.ErrNoRows) {
			w.WriteHeader(401)
			return
		}
		if !failure(w, err) {
			mux.ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), workerKey{}, id)))
		}
	})
}

// A scheduled read can check availability without opening a lease, reading
// an instruction, changing last_poll_at or consuming a budget.
func (s service) connectorStatus(w http.ResponseWriter, r *http.Request) {
	var status json.RawMessage
	err := s.db.QueryRowContext(r.Context(), `SELECT jsonb_build_object(
		'id',id,'name',name,'capabilities',capabilities,'cost_units',cost_units,
		'available',EXISTS(SELECT FROM ranked_workers e WHERE e.bot_id=b.id),
		'busy',EXISTS(SELECT FROM items i WHERE i.bot_id=b.id AND state='leased' AND expires_at>statement_timestamp()))
		FROM bots b WHERE id=$1 AND status='ready' AND connector`, r.Context().Value(workerKey{})).Scan(&status)
	if !failure(w, err) {
		respond(w, 200, status)
	}
}

var requestKeyPattern = regexp.MustCompile(`^[a-zA-Z0-9._:-]{1,96}$`)
var receiptPattern = regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`)

func (s service) connectorClaim(w http.ResponseWriter, r *http.Request) {
	var in struct {
		RequestID string `json:"request_id"`
	}
	if !decode(r, w, &in) || !requestKeyPattern.MatchString(in.RequestID) {
		bad(w)
		return
	}
	hash := sha256.Sum256([]byte(in.RequestID))
	assignment, err := s.acquire(r.Context(), r.Context().Value(workerKey{}).(int64), hash[:])
	if errors.Is(err, sql.ErrNoRows) {
		respond(w, 200, map[string]string{"state": "empty"})
		return
	}
	if !failure(w, err) {
		respond(w, 200, assignment)
	}
}

// A receipt is a reference to exactly one attempt, never a substitute for
// its lease token. Retrying a spent request ID must not acquire new work.
const liveConnectorAttempt = `i.state='leased' AND i.bot_id=c.bot_id AND i.token IS NOT NULL
	AND i.expires_at>clock_timestamp() AND c.finish_by>clock_timestamp()
	AND a.id=(SELECT max(id) FROM attempts WHERE item_id=i.id)`

const connectorJoin = ` FROM connector_claims c JOIN attempts a ON a.id=c.attempt_id AND a.bot_id=c.bot_id
	JOIN items i ON i.id=a.item_id `

func connectorAssignment(ctx context.Context, tx *sql.Tx, botID int64, hash []byte) (json.RawMessage, error) {
	var job []byte
	err := tx.QueryRowContext(ctx, `SELECT CASE WHEN `+liveConnectorAttempt+` THEN jsonb_build_object(
		'state','assigned','operation_id',concat('botarch-',i.goal_id,'-',i.id),'receipt',c.receipt,
		'finish_by',c.finish_by,'capability',i.capability,'instruction',i.instruction,
		'reason',i.reason,'can_block',i.source_item_id IS NOT NULL) END`+
		connectorJoin+`WHERE c.bot_id=$1 AND c.request_hash=$2`, botID, hash).Scan(&job)
	if err == nil && job == nil {
		return nil, requestError{409, "request no longer active"}
	}
	return job, err
}

// Accept only text. A remote specialist cannot submit a plan, change a
// recipient list, attach files or answer an owner decision.
func (s service) connectorFinish(blocked bool) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		var in struct {
			Receipt string `json:"receipt"`
			Text    string `json:"text"`
		}
		state, key, limit := "completed", "summary", 8192
		c := Completion{BotID: r.Context().Value(workerKey{}).(int64)}
		if blocked {
			state, key, limit, c.Outcome = "blocked", "message", 2048, "blocked"
		}
		if !decode(r, w, &in) || !receiptPattern.MatchString(in.Receipt) || !validText(in.Text, limit) {
			bad(w)
			return
		}
		c.Result, _ = json.Marshal(map[string]string{key: in.Text})
		ctx := r.Context()
		var item int64
		err := s.db.QueryRowContext(ctx, `SELECT i.id,i.token::text`+connectorJoin+
			`WHERE c.bot_id=$1 AND c.receipt=$2 AND `+liveConnectorAttempt, c.BotID, in.Receipt).Scan(&item, &c.Token)
		if err == nil {
			// The normal completion path locks the goal and rechecks the
			// exact token and deadline after acquiring the item row lock.
			err = s.complete(ctx, item, c)
		}
		if errors.Is(err, sql.ErrNoRows) {
			// Recover a lost acknowledgement without another successor.
			var exact bool
			err = s.db.QueryRowContext(ctx, `SELECT EXISTS(SELECT 1`+connectorJoin+
				`WHERE c.bot_id=$1 AND c.receipt=$2 AND a.completed_at IS NOT NULL
				AND i.state=$3 AND i.result=$4::jsonb)`, c.BotID, in.Receipt, state, string(c.Result)).Scan(&exact)
			if err == nil && !exact {
				err = requestError{409, "stale or mismatched receipt"}
			}
		}
		if !failure(w, err) {
			respond(w, 200, map[string]string{"state": state})
		}
	}
}

// Hold an acquired slot for at most five minutes while the assistant works.
// A stopped server cannot renew. Startup cannot resurrect an expired lease.
func (s service) runConnectorRenewals(ctx context.Context) {
	ticker := time.NewTicker(s.lease / 3)
	defer ticker.Stop()
	for {
		// On a quick restart a live lease may have less than one tick left.
		if err := s.renewConnectors(ctx); err != nil && ctx.Err() == nil {
			log.Printf("connector renewal failed: %T", err)
		}
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
	}
}

func (s service) renewConnectors(ctx context.Context) error {
	type lease struct {
		item, bot int64
		token     string
		until     time.Time
	}
	rows, err := s.db.QueryContext(ctx, `SELECT i.id,c.bot_id,i.token::text,c.finish_by`+connectorJoin+
		`WHERE c.finish_by>statement_timestamp() AND i.expires_at<c.finish_by AND `+liveConnectorAttempt)
	if err != nil {
		return err
	}
	defer rows.Close()
	var active []lease
	for rows.Next() {
		var l lease
		if err = rows.Scan(&l.item, &l.bot, &l.token, &l.until); err != nil {
			return err
		}
		active = append(active, l)
	}
	if err = rows.Err(); err != nil {
		return err
	}
	var lastErr error
	for _, l := range active {
		err = s.withBotLock(ctx, l.bot, func(tx *sql.Tx) error {
			var until time.Time
			return tx.QueryRowContext(ctx, renewSQL, l.item, l.bot, l.token, s.lease.Milliseconds(), l.until).Scan(&until)
		})
		if err != nil && !errors.Is(err, sql.ErrNoRows) {
			lastErr = err
		}
	}
	return lastErr
}
