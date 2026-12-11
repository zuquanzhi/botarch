package main

import (
	"context"
	"crypto/rand"
	"database/sql"
	"encoding/hex"
	"fmt"
	"net/http/httptest"
	"net/url"
	"os"
	"os/exec"
	"strings"
	"testing"
	"time"
)

func TestValidation(t *testing.T) {
	for _, body := range []string{`{"kind":"invalid","title":"sample"}`, `{"kind":"life","title":" "}`, `{"title":"x","extra":1}`, `{}{}`} {
		w := httptest.NewRecorder()
		r := httptest.NewRequest("POST", "/v1/goals", strings.NewReader(body))
		service{}.routes().ServeHTTP(w, r)
		if w.Code != 400 {
			t.Fatalf("status %d for %s", w.Code, body)
		}
	}
}
func testDB(t *testing.T) *sql.DB {
	t.Helper()
	dsn := os.Getenv("BOTARCH_TEST_DATABASE_URL")
	if dsn == "" {
		t.Skip("set BOTARCH_TEST_DATABASE_URL to run PostgreSQL integration")
	}
	u, e := url.Parse(dsn)
	if e != nil {
		t.Fatal(e)
	}
	admin, e := sql.Open("postgres", dsn)
	if e != nil {
		t.Fatal(e)
	}
	t.Cleanup(func() { admin.Close() })
	schema := fmt.Sprintf("botarch_test_%d", time.Now().UnixNano())
	if _, e = admin.Exec("CREATE SCHEMA " + schema); e != nil {
		t.Fatal(e)
	}
	t.Cleanup(func() { admin.Exec("DROP SCHEMA " + schema + " CASCADE") })
	q := u.Query()
	q.Set("search_path", schema)
	u.RawQuery = q.Encode()
	db, e := sql.Open("postgres", u.String())
	if e != nil {
		t.Fatal(e)
	}
	t.Cleanup(func() { db.Close() })
	return db
}
func TestSchedulerHTTP(t *testing.T) {
	db := testDB(t)
	for range 2 {
		if e := migrate(context.Background(), db); e != nil {
			t.Fatal(e)
		}
	}
	server := httptest.NewServer(service{db: db, lease: time.Second}.routes())
	defer server.Close()
	out, e := exec.Command("python3", "demo.py", server.URL).CombinedOutput()
	if e != nil {
		t.Fatalf("%v: %s", e, out)
	}
	t.Log(string(out))
}

func TestAuthenticatedUpgrade(t *testing.T) {
	db := testDB(t)
	_, e := db.Exec(initial + "; CREATE TABLE botarch_versions(version integer PRIMARY KEY); INSERT INTO botarch_versions VALUES(1); INSERT INTO goals(kind,title,priority) VALUES('life','legacy',1); INSERT INTO bots(name,capabilities,status) VALUES('legacy',ARRAY['old'],'ready'); INSERT INTO items(goal_id,capability,instruction) VALUES(1,'old','fixture')")
	if e != nil {
		t.Fatal(e)
	}
	var claim string
	if e = db.QueryRow(claimSQL, 1, 30000).Scan(&claim); e != nil {
		t.Fatal(e)
	}
	if e = migrate(context.Background(), db); e != nil {
		t.Fatal(e)
	}
	var preserved bool
	if e = db.QueryRow("SELECT EXISTS(SELECT FROM attempts JOIN bots ON bots.id=attempts.bot_id WHERE credential_hash IS NULL AND item_id=1)").Scan(&preserved); e != nil || !preserved {
		t.Fatal("legacy claim lost", e)
	}
	var secret [32]byte
	if _, e = rand.Read(secret[:]); e != nil {
		t.Fatal(e)
	}
	admin := hex.EncodeToString(secret[:])
	server := httptest.NewServer(service{db: db, lease: time.Second, admin: admin}.routes())
	defer server.Close()
	cmd := exec.Command("python3", "tests/auth_smoke.py", server.URL)
	cmd.Env = append(os.Environ(), "BOTARCH_ADMIN_TOKEN="+admin)
	out, e := cmd.CombinedOutput()
	if e != nil {
		t.Fatalf("%v: %s", e, out)
	}
	t.Log(string(out))
}
