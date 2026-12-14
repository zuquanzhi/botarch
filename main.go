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
	if !loopbackAddr(addr) {
		log.Fatal("BOTARCH_ADDR requires a loopback IP")
	}
	connectorAddr := os.Getenv("BOTARCH_CONNECTOR_ADDR")
	if connectorAddr != "" && (admin == "" || !loopbackAddr(connectorAddr)) {
		log.Fatal("BOTARCH_CONNECTOR_ADDR requires auth mode and a loopback IP")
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
	listener, err := net.Listen("tcp", addr)
	if err != nil {
		log.Fatal(err)
	}
	if connectorAddr != "" {
		connector, err := net.Listen("tcp", connectorAddr)
		if err != nil {
			log.Fatal(err)
		}
		s.connectorURL = "http://" + connector.Addr().String()
		relay := http.Server{Handler: s.connectorRoutes(), ReadTimeout: 10 * time.Second, WriteTimeout: 15 * time.Second, IdleTimeout: 30 * time.Second, MaxHeaderBytes: 16384}
		go func() { log.Fatal(relay.Serve(connector)) }()
		go s.runConnectorRenewals(context.Background())
		log.Printf("BotArch connectors listening on %s", s.connectorURL)
	}
	server := http.Server{Addr: addr, Handler: s.routes(), ReadTimeout: 10 * time.Second, WriteTimeout: 15 * time.Second}
	// Port zero lets a disposable workspace bind atomically without racing
	// another local process for a supposedly free port.
	log.Printf("BotArch listening on http://%s", listener.Addr())
	log.Fatal(server.Serve(listener))
}

func loopbackAddr(addr string) bool {
	host, _, err := net.SplitHostPort(addr)
	return err == nil && net.ParseIP(host).IsLoopback()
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
	s.collaborationRoutes(m)
	s.agendaRoutes(m)
	m.HandleFunc("GET /v1/policy", s.list("SELECT to_jsonb(p)-'id' FROM current_policy p"))
	m.HandleFunc("PATCH /v1/policy", s.editPolicy)
	m.HandleFunc("GET /v1/audit", s.list("SELECT coalesce(jsonb_agg(to_jsonb(log) ORDER BY id DESC),'[]'::jsonb) FROM (SELECT * FROM audit_events ORDER BY id DESC LIMIT 200) log"))
	m.HandleFunc("PATCH /v1/bots/{id}", s.editBot)
	m.HandleFunc("POST /v1/items/{id}/authorize", s.authorizeItem)
	m.HandleFunc("POST /v1/items/{id}/reviews", s.reviewItem)
	m.HandleFunc("GET /v1/skills", s.list("SELECT coalesce(jsonb_agg(to_jsonb(s) ORDER BY bot_id,capability),'[]'::jsonb) FROM skill_stats s"))
	m.HandleFunc("GET /v1/me", s.me)
	m.HandleFunc("POST /v1/goals", s.createGoal)
	m.HandleFunc("GET /v1/goals", s.list(goalsSQL))
	m.HandleFunc("GET /v1/bots", s.list(botsSQL))
	m.HandleFunc("GET /v1/inbox", s.list(inboxSQL, s.admin != ""))
	m.HandleFunc("PATCH /v1/goals/{id}", s.editGoal)
	m.HandleFunc("PUT /v1/goals/{id}/automation", s.changeAutomation)
	m.HandleFunc("POST /v1/goals/{id}/messages", s.followUp)
	m.HandleFunc("POST /v1/decisions/{id}", s.decide)
	m.HandleFunc("POST /v1/items/{id}/recovery", s.recoverItem)
	m.HandleFunc("POST /v1/items/{id}/updates", s.updateItem)
	m.HandleFunc("POST /v1/bots", func(w http.ResponseWriter, r *http.Request) {
		var b Bot
		if !decode(r, w, &b) || b.CostUnits < 0 || strings.TrimSpace(b.Name) == "" || len(b.Capabilities) == 0 || (b.Status != "ready" && b.Status != "offline") {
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
	m.HandleFunc("POST /v1/goals/{id}/items", s.addItem)
	m.HandleFunc("POST /v1/bots/{id}/claims", func(w http.ResponseWriter, r *http.Request) {
		id, ok := pathID(w, r)
		if !ok {
			return
		}
		if !s.owns(w, r, id) {
			return
		}
		claim, e := s.claim(r.Context(), id)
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
		e := s.complete(r.Context(), id, c)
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
	if s.admin == "" {
		return m
	}
	m.HandleFunc("POST /v1/goals/{id}/replace-bot", s.replaceBot)
	s.channelRoutes(m)
	return workspace(s.authorize(m))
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
	var problem requestError
	if errors.As(e, &problem) {
		respond(w, problem.code, map[string]string{"error": problem.message})
	} else if errors.Is(e, sql.ErrNoRows) {
		respond(w, 404, map[string]string{"error": "resource missing"})
	} else if errors.Is(e, context.Canceled) {
		w.WriteHeader(http.StatusRequestTimeout)
	} else {
		log.Printf("database operation failed: %T", e)
		respond(w, 500, map[string]string{"error": "database operation failed"})
	}
	return true
}

type requestError struct {
	code    int
	message string
}

func (e requestError) Error() string { return e.message }
