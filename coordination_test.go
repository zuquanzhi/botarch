package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestReviewPolicy(t *testing.T) {
	g := goalState{Auto: []string{"research"}, Limit: 1}
	p := proposal{Action: "delegate", Risk: "routine", Capability: "research"}
	if p.reviewReason(g) != "" {
		t.Fatal("allowlisted work should proceed")
	}
	for _, risk := range []string{"budget", "direction", "permission", "irreversible", "external"} {
		p.Risk = risk
		if p.reviewReason(g) == "" {
			t.Fatalf("%s ran without review", risk)
		}
	}
	p.Risk = "routine"
	p.Capability = "publish"
	if p.reviewReason(g) == "" {
		t.Fatal("unlisted capability ran without review")
	}
	p.Capability = "research"
	g.Used = 1
	if p.reviewReason(g) == "" {
		t.Fatal("exceeded limit")
	}
	for _, data := range []string{`null`, `{}`, `{"action":"report","message":"x","extra":true}`, `{"action":"approve"}`,
		`{"action":"delegate","reason":"test","capability":"coordinate","instruction":"nest","risk":"routine"}`,
		`{"action":"delegate","reason":"test","capability":"write","instruction":"nest"}`} {
		if _, err := parseProposal([]byte(data)); err == nil {
			t.Errorf("accepted %s", data)
		}
	}
}

func TestBoundedRecovery(t *testing.T) {
	db := testDB(t)
	ctx := context.Background()
	if err := migrate(ctx, db); err != nil {
		t.Fatal(err)
	}
	if _, err := db.Exec(`INSERT INTO bots(name,capabilities,status) VALUES
        ('lead',ARRAY['coordinate'],'ready'),('worker',ARRAY['publish'],'ready');
        INSERT INTO goals(kind,title,priority,coordinator_id) VALUES ('work','fixture',5,1);
        INSERT INTO items(goal_id,kind,capability,instruction,max_attempts)
            VALUES(1,'coordination','coordinate','fixture',3)`); err != nil {
		t.Fatal(err)
	}
	s := service{db: db, lease: time.Minute}
	api := s.routes()
	call := func(method, path, body string, want int) string {
		t.Helper()
		w := httptest.NewRecorder()
		api.ServeHTTP(w, httptest.NewRequest(method, "/v1/"+path, strings.NewReader(body)))
		if w.Code != want {
			t.Fatalf("%s %s got %d, expected %d", method, path, w.Code, want)
		}
		return w.Body.String()
	}
	type jobRef struct {
		ID        int64  `json:"id"`
		AttemptID int64  `json:"attempt_id"`
		Token     string `json:"lease_token"`
	}
	claim := func(bot int64) jobRef {
		t.Helper()
		data, err := s.claim(ctx, bot)
		if err != nil {
			t.Fatal(err)
		}
		var job jobRef
		if err = json.Unmarshal(data, &job); err != nil {
			t.Fatal(err)
		}
		return job
	}
	expire := func(id int64) {
		t.Helper()
		if _, err := db.Exec(`WITH updated AS (UPDATE items SET expires_at=clock_timestamp()-interval '1 second'
            WHERE id=$1 RETURNING expires_at)
            UPDATE attempts SET expires_at=(SELECT expires_at FROM updated)
            WHERE id=(SELECT max(id) FROM attempts WHERE item_id=$1)`, id); err != nil {
			t.Fatal(err)
		}
	}
	first := claim(1)
	result := json.RawMessage(`{"action":"delegate","reason":"test","risk":"external","instruction":"Synthetic only","capability":"publish"}`)
	if err := s.complete(ctx, first.ID, Completion{BotID: 1, Token: first.Token, Result: result}); err != nil {
		t.Fatal(err)
	}
	call("POST", "decisions/1", `{"action":"approve"}`, 204)
	job := claim(2)
	path := fmt.Sprintf("items/%d/recovery", job.ID)
	retry := fmt.Sprintf(`{"attempt_id":%d,"action":"retry","message":"Verified no effect"}`, job.AttemptID)
	call("POST", path, retry, 409)
	expire(job.ID)
	if _, err := s.claim(ctx, 2); !errors.Is(err, sql.ErrNoRows) {
		t.Fatal("approved item automatically replayed", err)
	}
	if !strings.Contains(call("GET", "inbox", "", 200), "Synthetic only") {
		t.Fatal("missing stalled task")
	}
	call("POST", path, retry, 204)
	call("POST", path, retry, 409)
	next := claim(2)
	if next.ID != job.ID || next.Token == job.Token {
		t.Fatal("retry must rotate the lease")
	}
	expire(next.ID)
	call("POST", path, retry, 409)
	skip := fmt.Sprintf(`{"attempt_id":%d,"action":"skip","message":"Review manually"}`, next.AttemptID)
	call("POST", path, skip, 204)
	call("POST", path, skip, 409)
	for range 3 {
		turn := claim(1)
		expire(turn.ID)
	}
	if _, err := s.claim(ctx, 1); !errors.Is(err, sql.ErrNoRows) {
		t.Fatal("poison job did not stop")
	}
	progress := call("GET", "goals/1", "", 200)
	if !strings.Contains(progress, "Verified no effect") || !strings.Contains(progress, "Review manually") || strings.Contains(progress, job.Token) {
		t.Fatal("incorrect recovery audit trail")
	}
}
