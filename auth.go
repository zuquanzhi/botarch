package main

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"database/sql"
	"encoding/base64"
	"errors"
	"net/http"
	"slices"
	"strings"
	"time"
)

type workerKey struct{}

func (s service) authorize(m *http.ServeMux) http.Handler {
	if s.admin == "" {
		return m
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "no-store")
		token, ok := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
		if !ok || token == "" {
			w.WriteHeader(401)
			return
		}
		_, pattern := m.Handler(r)
		feed := pattern == "GET /v1/feed" || pattern == "POST /v1/feed/{id}/events"
		worker := collaborationWorker(pattern) || pattern == "GET /v1/me" || pattern == "POST /v1/bots/{id}/claims" || pattern == "POST /v1/items/{id}/completion" ||
			pattern == "POST /v1/items/{id}/renewal" || pattern == "POST /v1/items/{id}/updates"
		digest := sha256.Sum256([]byte(token))
		admin := sha256.Sum256([]byte(s.admin))
		if subtle.ConstantTimeCompare(digest[:], admin[:]) == 1 {
			if worker || feed {
				w.WriteHeader(403)
				return
			}
			m.ServeHTTP(w, r)
			return
		}
		if feed {
			// The feed handler checks this digest, scope and expiry within
			// the same transaction as the read or bounded event submission.
			m.ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), channelKey{}, digest[:])))
			return
		}
		var id int64
		e := s.db.QueryRowContext(r.Context(), "SELECT id FROM bots WHERE credential_hash=$1 AND status='ready' AND NOT connector", digest[:]).Scan(&id)
		if errors.Is(e, sql.ErrNoRows) {
			w.WriteHeader(401)
			return
		}
		if failure(w, e) {
			return
		}
		if !worker {
			w.WriteHeader(403)
			return
		}
		m.ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), workerKey{}, id)))
	})
}

// Allow a worker to check its own registration without acquiring a lease
// or exposing other bots, goals or credentials.
func (s service) me(w http.ResponseWriter, r *http.Request) {
	id, ok := r.Context().Value(workerKey{}).(int64)
	if !ok {
		w.WriteHeader(http.StatusUnauthorized)
		return
	}
	var bot Bot
	err := s.db.QueryRowContext(r.Context(), "SELECT name,capabilities,status,cost_units FROM bots WHERE id=$1", id).
		Scan(&bot.Name, &bot.Capabilities, &bot.Status, &bot.CostUnits)
	if !failure(w, err) {
		respond(w, http.StatusOK, struct {
			ID int64 `json:"id"`
			Bot
		}{id, bot})
	}
}

func (s service) owns(w http.ResponseWriter, r *http.Request, id int64) bool {
	if s.admin != "" && r.Context().Value(workerKey{}) != id {
		w.WriteHeader(403)
		return false
	}
	return true
}
func issueCredential() (string, []byte, error) {
	var secret [32]byte
	if _, err := rand.Read(secret[:]); err != nil {
		return "", nil, err
	}
	token := base64.RawURLEncoding.EncodeToString(secret[:])
	h := sha256.Sum256([]byte(token))
	return token, h[:], nil
}

func (s service) register(w http.ResponseWriter, r *http.Request, b Bot) {
	if b.Connector {
		if s.admin == "" || s.connectorURL == "" {
			respond(w, 409, map[string]string{"error": "enable the authenticated connector listener first"})
			return
		}
		if slices.Contains(b.Capabilities, "coordinate") {
			bad(w)
			return
		}
	}
	var token string
	var digest any
	if s.admin != "" {
		var err error
		token, digest, err = issueCredential()
		if failure(w, err) {
			return
		}
	}
	var id int64
	e := s.db.QueryRowContext(r.Context(), "INSERT INTO bots(name,capabilities,status,credential_hash,cost_units,connector) VALUES($1,$2,$3,$4,$5,$6) RETURNING id", b.Name, b.Capabilities, b.Status, digest, b.CostUnits, b.Connector).Scan(&id)
	if failure(w, e) {
		return
	}
	result := map[string]any{"id": id}
	if b.Connector {
		result["connector_token"] = token
		result["connector_url"] = s.connectorURL
	} else if token != "" {
		result["bot_token"] = token
	}
	respond(w, 201, result)
}
func (s service) renew(w http.ResponseWriter, r *http.Request) {
	id, ok := pathID(w, r)
	if !ok {
		return
	}
	var c struct {
		BotID int64  `json:"bot_id"`
		Token string `json:"lease_token"`
	}
	if !decode(r, w, &c) || c.BotID <= 0 || c.Token == "" {
		bad(w)
		return
	}
	if !s.owns(w, r, c.BotID) {
		return
	}
	var until time.Time
	e := s.withBotLock(r.Context(), c.BotID, func(tx *sql.Tx) error {
		return tx.QueryRowContext(r.Context(), renewSQL, id, c.BotID, c.Token, s.lease.Milliseconds(), nil).Scan(&until)
	})
	if errors.Is(e, sql.ErrNoRows) {
		w.WriteHeader(409)
		return
	}
	if failure(w, e) {
		return
	}
	respond(w, 200, map[string]time.Time{"expires_at": until})
}

// Lock the current lease before evaluating its deadline. Keep the attempt deadline
// in sync with the item so completion updates the original attempt.
const renewSQL = `WITH current AS MATERIALIZED (
 SELECT id,expires_at FROM items WHERE id=$1 AND bot_id=$2 AND token::text=$3 AND state='leased' FOR UPDATE
), renewed AS (
 UPDATE items i SET expires_at=least(clock_timestamp()+$4::bigint*interval '1 millisecond',$5::timestamptz)
 FROM current c WHERE i.id=c.id AND c.expires_at>clock_timestamp()
 RETURNING i.id,c.expires_at AS previous,i.expires_at
) UPDATE attempts a SET expires_at=r.expires_at FROM renewed r
 WHERE a.item_id=r.id AND a.bot_id=$2 AND a.expires_at=r.previous RETURNING a.expires_at`
