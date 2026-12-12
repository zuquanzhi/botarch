package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"testing"
	"time"
)

func TestPollingAndWaitingWork(t *testing.T) {
	db := testDB(t)
	ctx := context.Background()
	if err := migrate(ctx, db); err != nil {
		t.Fatal(err)
	}
	run := func(query string) {
		t.Helper()
		if _, err := db.Exec(query); err != nil {
			t.Fatal(err)
		}
	}
	run("INSERT INTO bots(name,capabilities,status) VALUES ('reader',ARRAY['research'],'ready'),('writer',ARRAY['writing'],'ready')")
	run("INSERT INTO goals(kind,title,priority) VALUES ('work','Synthetic goal',1)")
	s := service{db: db, lease: time.Minute}
	check := func(waiting, unmatched int) {
		t.Helper()
		var raw []byte
		if err := db.QueryRow(inboxSQL, false).Scan(&raw); err != nil {
			t.Fatal(err)
		}
		var inbox struct {
			Waiting, Unmatched []struct {
				ItemID int64 `json:"item_id"`
			}
		}
		if err := json.Unmarshal(raw, &inbox); err != nil {
			t.Fatal(err)
		}
		if len(inbox.Waiting) != waiting || len(inbox.Unmatched) != unmatched {
			t.Fatalf("wanted waiting=%d unmatched=%d, got %s", waiting, unmatched, raw)
		}
	}
	// An idle poll returns 204 but must still leave a durable sign of life.
	if _, err := s.claim(ctx, 1); !errors.Is(err, sql.ErrNoRows) {
		t.Fatal(err)
	}
	var seen time.Time
	if err := db.QueryRow("SELECT last_poll_at FROM bots WHERE id=1").Scan(&seen); err != nil {
		t.Fatal(err)
	}
	run("INSERT INTO items(goal_id,capability,instruction) VALUES (1,'research','first'),(1,'writing','draft'),(1,'drawing','art')")
	check(0, 1)
	run("UPDATE items SET created_at=clock_timestamp()-interval '5 minutes'")
	check(1, 1) // The writer never polled. Research has a recent poll.
	run("UPDATE bots SET last_poll_at=clock_timestamp()-interval '3 minutes' WHERE id=1")
	check(2, 1)
	if _, err := s.claim(ctx, 1); err != nil {
		t.Fatal(err)
	}
	run("INSERT INTO items(goal_id,capability,instruction,created_at) VALUES (1,'research','second',clock_timestamp()-interval '5 minutes')")
	run("UPDATE bots SET last_poll_at=clock_timestamp()-interval '3 minutes' WHERE id=1")
	check(1, 1) // Still working on a live lease. Do not suggest restarting it.
	run("UPDATE items SET expires_at=clock_timestamp()-interval '1 second' WHERE id=1")
	check(2, 1) // Fresh expiry gets a grace period. The second item was already waiting.
	run("UPDATE items SET expires_at=clock_timestamp()-interval '3 minutes' WHERE id=1")
	check(3, 1)
	run("UPDATE goals SET status='paused'")
	check(0, 0)
	run("UPDATE goals SET status='active'")
	if _, err := s.claim(ctx, 1); err != nil {
		t.Fatal(err)
	}
	check(1, 1)
	if _, err := s.claim(ctx, 2); err != nil {
		t.Fatal(err)
	}
	check(0, 1)
}
