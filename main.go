package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"strconv"
	"strings"
	"time"
)

func main() {
	mode := os.Getenv("BOTARCH_MODE")
	admin := os.Getenv("BOTARCH_ADMIN_TOKEN")
	if mode != "auth" && mode != "dev" {
		log.Fatal("set BOTARCH_MODE to auth or dev")
	}
	if mode == "auth" && len(admin) < 32 {
		log.Fatal("auth mode requires a randomly generated BOTARCH_ADMIN_TOKEN of at least 32 characters")
	}
	if mode == "dev" {
		admin = ""
	}
	addr := os.Getenv("BOTARCH_ADDR")
	if addr == "" {
		addr = "127.0.0.1:8080"
	}
	host, _, e := net.SplitHostPort(addr)
	if e != nil || !net.ParseIP(host).IsLoopback() {
		log.Fatal("BOTARCH_ADDR requires a loopback IP")
	}
	dsn := os.Getenv("DATABASE_URL")
	if dsn == "" {
		log.Fatal("DATABASE_URL required")
	}
	db, e := sql.Open("postgres", dsn)
	if e != nil {
		log.Fatal(e)
	}
	defer db.Close()
	if e = migrate(context.Background(), db); e != nil {
		log.Fatal(e)
	}
	s := service{db: db, lease: 30 * time.Second, admin: admin}
	server := http.Server{Addr: addr, Handler: s.routes(), ReadTimeout: 10 * time.Second, WriteTimeout: 15 * time.Second}
	log.Fatal(server.ListenAndServe())
}
func decode(r *http.Request, w http.ResponseWriter, v any) bool {
	d := json.NewDecoder(http.MaxBytesReader(w, r.Body, 65536))
	d.DisallowUnknownFields()
	return d.Decode(v) == nil && d.Decode(new(any)) == io.EOF
}
func respond(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	if v != nil {
		json.NewEncoder(w).Encode(v)
	}
}
func bad(w http.ResponseWriter) { respond(w, 400, map[string]string{"error": "invalid request"}) }
func (s service) routes() http.Handler {
	m := http.NewServeMux()
	m.HandleFunc("POST /v1/goals", func(w http.ResponseWriter, r *http.Request) {
		var g Goal
		if !decode(r, w, &g) || (g.Kind != "work" && g.Kind != "life") || strings.TrimSpace(g.Title) == "" {
			bad(w)
			return
		}
		s.created(w, s.db.QueryRowContext(r.Context(), "INSERT INTO goals(kind,title,priority) VALUES($1,$2,$3) RETURNING id", g.Kind, g.Title, g.Priority))
	})
	m.HandleFunc("POST /v1/bots", func(w http.ResponseWriter, r *http.Request) {
		var b Bot
		if !decode(r, w, &b) || strings.TrimSpace(b.Name) == "" || len(b.Capabilities) == 0 || (b.Status != "ready" && b.Status != "offline") {
			bad(w)
			return
		}
		for _, c := range b.Capabilities {
			if strings.TrimSpace(c) == "" {
				bad(w)
				return
			}
		}
		s.register(w, r, b)
	})
	m.HandleFunc("POST /v1/goals/{id}/items", func(w http.ResponseWriter, r *http.Request) {
		id, ok := pathID(w, r)
		if !ok {
			return
		}
		var item Work
		if !decode(r, w, &item) || strings.TrimSpace(item.Capability) == "" || strings.TrimSpace(item.Instruction) == "" {
			bad(w)
			return
		}
		s.created(w, s.db.QueryRowContext(r.Context(), "INSERT INTO items(goal_id,capability,instruction) SELECT id,$2,$3 FROM goals WHERE id=$1 RETURNING id", id, item.Capability, item.Instruction))
	})
	m.HandleFunc("POST /v1/bots/{id}/claims", func(w http.ResponseWriter, r *http.Request) {
		id, ok := pathID(w, r)
		if !ok {
			return
		}
		if !s.owns(w, r, id) {
			return
		}
		var claim json.RawMessage
		e := s.withBotLock(r.Context(), id, func(tx *sql.Tx) error {
			return tx.QueryRowContext(r.Context(), claimSQL, id, s.lease.Milliseconds()).Scan(&claim)
		})
		if errors.Is(e, sql.ErrNoRows) {
			w.WriteHeader(204)
			return
		}
		if failure(w, e) {
			return
		}
		respond(w, 200, claim)
	})
	m.HandleFunc("POST /v1/items/{id}/completion", func(w http.ResponseWriter, r *http.Request) {
		id, ok := pathID(w, r)
		if !ok {
			return
		}
		var c Completion
		if !decode(r, w, &c) || c.BotID <= 0 || c.Token == "" || len(c.Result) == 0 {
			bad(w)
			return
		}
		if !s.owns(w, r, c.BotID) {
			return
		}
		e := s.db.QueryRowContext(r.Context(), completeSQL, id, c.BotID, c.Token, string(c.Result)).Scan(&id)
		if errors.Is(e, sql.ErrNoRows) {
			respond(w, 409, map[string]string{"error": "claim is no longer valid"})
			return
		}
		if failure(w, e) {
			return
		}
		w.WriteHeader(204)
	})
	m.HandleFunc("GET /v1/goals/{id}", func(w http.ResponseWriter, r *http.Request) {
		id, ok := pathID(w, r)
		if !ok {
			return
		}
		var g json.RawMessage
		e := s.db.QueryRowContext(r.Context(), progressSQL, id).Scan(&g)
		if failure(w, e) {
			return
		}
		respond(w, 200, g)
	})
	m.HandleFunc("POST /v1/items/{id}/renewal", s.renew)
	return s.authorize(m)
}
func pathID(w http.ResponseWriter, r *http.Request) (int64, bool) {
	id, e := strconv.ParseInt(r.PathValue("id"), 10, 64)
	if e != nil || id <= 0 {
		bad(w)
		return 0, false
	}
	return id, true
}
func failure(w http.ResponseWriter, e error) bool {
	if e == nil {
		return false
	}
	if errors.Is(e, sql.ErrNoRows) {
		respond(w, 404, map[string]string{"error": "resource missing"})
	} else {
		log.Printf("database operation failed: %T", e)
		respond(w, 500, map[string]string{"error": "database operation failed"})
	}
	return true
}
func (s service) created(w http.ResponseWriter, row *sql.Row) {
	var id int64
	if failure(w, row.Scan(&id)) {
		return
	}
	respond(w, 201, map[string]int64{"id": id})
}
