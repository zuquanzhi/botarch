package main

import (
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strconv"
	"sync"
	"testing"
	"time"
)

func claimFixture(t *testing.T) (*sql.DB, http.Handler) {
	t.Helper()
	db := testDB(t)
	if err := migrate(context.Background(), db); err != nil {
		t.Fatal(err)
	}
	for _, token := range []string{"worker-1", "worker-2"} {
		hash := sha256.Sum256([]byte(token))
		if _, err := db.Exec(`INSERT INTO bots(name,capabilities,status,credential_hash)
			VALUES($1,ARRAY['research'],'ready',$2)`, token, hash[:]); err != nil {
			t.Fatal(err)
		}
	}
	_, err := db.Exec(`INSERT INTO goals(kind,title,priority) VALUES ('life','low',1),('work','high',10);
		INSERT INTO items(goal_id,capability,instruction)
		SELECT id,'research',title FROM goals ORDER BY id`)
	if err != nil {
		t.Fatal(err)
	}
	return db, service{db: db, lease: 30 * time.Second, admin: "fixture"}.routes()
}

func claimAs(api http.Handler, bot int) *httptest.ResponseRecorder {
	id := strconv.Itoa(bot)
	r := httptest.NewRequest("POST", "/v1/bots/"+id+"/claims", nil)
	r.Header.Set("Authorization", "Bearer worker-"+id)
	w := httptest.NewRecorder()
	api.ServeHTTP(w, r)
	return w
}

func checkGoal(t *testing.T, w *httptest.ResponseRecorder, expected int) {
	t.Helper()
	var job struct {
		GoalID int `json:"goal_id"`
	}
	if w.Code != http.StatusOK || json.Unmarshal(w.Body.Bytes(), &job) != nil || job.GoalID != expected {
		t.Fatalf("claim status %d, goal %d, want 200 for goal %d", w.Code, job.GoalID, expected)
	}
}

func raceClaims(t *testing.T, api http.Handler, bots ...int) *httptest.ResponseRecorder {
	t.Helper()
	var ready sync.WaitGroup
	ready.Add(len(bots))
	start := make(chan struct{})
	replies := make(chan *httptest.ResponseRecorder, len(bots))
	for _, bot := range bots {
		go func() {
			ready.Done()
			<-start
			replies <- claimAs(api, bot)
		}()
	}
	ready.Wait()
	close(start)
	var winners []*httptest.ResponseRecorder
	for range bots {
		w := <-replies
		if w.Code != http.StatusNoContent {
			winners = append(winners, w)
		}
	}
	if len(winners) != 1 {
		t.Fatalf("got %d non-204 replies, want exactly one", len(winners))
	}
	return winners[0]
}

func TestBotCapacity(t *testing.T) {
	db, api := claimFixture(t)
	// Race copies of one identity, with enough work for an overclaim.
	checkGoal(t, raceClaims(t, api, 1, 1, 1, 1, 1, 1, 1, 1), 2)
	if w := claimAs(api, 1); w.Code != http.StatusNoContent {
		t.Fatalf("busy bot claimed again: %d", w.Code)
	}
	checkGoal(t, claimAs(api, 2), 1)
	var attempts int
	if err := db.QueryRow("SELECT count(*) FROM attempts").Scan(&attempts); err != nil || attempts != 2 {
		t.Fatalf("attempts = %d, want 2: %v", attempts, err)
	}
}

func TestExclusiveClaim(t *testing.T) {
	db, api := claimFixture(t)
	if _, err := db.Exec("UPDATE goals SET status='paused' WHERE id=1"); err != nil {
		t.Fatal(err)
	}
	checkGoal(t, raceClaims(t, api, 1, 2), 2)
}

// Pause a competing claim after it has taken its statement snapshot but
// before locking the item. The winner commits during this narrow window.
func TestClaimRechecksLockedRow(t *testing.T) {
	db, api := claimFixture(t)
	if _, err := db.Exec(`UPDATE goals SET status='paused' WHERE id=1;
		ALTER VIEW ranked_workers RENAME TO current_ranking;
		CREATE VIEW ranked_workers AS
		SELECT r.* FROM current_ranking r CROSS JOIN pg_advisory_xact_lock(21581732)`); err != nil {
		t.Fatal(err)
	}
	tx, err := db.Begin()
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback()
	var goal int64
	var kind, job string
	if err = tx.QueryRow(claimSQL, 1, 30000).Scan(&goal, &kind, &job); err != nil || goal != 2 {
		t.Fatalf("first grant for goal %d: %v", goal, err)
	}
	second := make(chan *httptest.ResponseRecorder, 1)
	go func() { second <- claimAs(api, 2) }()
	deadline := time.Now().Add(5 * time.Second)
	for {
		var waiting bool
		err := tx.QueryRow(`SELECT EXISTS (SELECT FROM pg_locks
			WHERE locktype='advisory' AND objid=21581732 AND NOT granted)`).Scan(&waiting)
		if err != nil {
			t.Fatal(err)
		}
		if waiting {
			break
		}
		if time.Now().After(deadline) {
			t.Fatal("second claim did not reach the snapshot barrier")
		}
		time.Sleep(time.Millisecond)
	}
	if err = tx.Commit(); err != nil {
		t.Fatal(err)
	}
	if w := <-second; w.Code != http.StatusNoContent {
		t.Fatalf("stale candidate produced a second grant: status %d", w.Code)
	}
	var grants int
	if err = db.QueryRow("SELECT count(*) FROM attempts").Scan(&grants); err != nil || grants != 1 {
		t.Fatalf("expected one persisted grant, got %d: %v", grants, err)
	}
}
