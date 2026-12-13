package main

import (
	"context"
	"crypto/rand"
	"database/sql"
	"encoding/hex"
	"fmt"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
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
func TestCancelledRequest(t *testing.T) {
	db := testDB(t)
	api := service{db: db, admin: "fixture"}.routes()
	ctx, cancel := context.WithCancel(context.Background())
	r := httptest.NewRequest("GET", "/v1/goals", nil).WithContext(ctx)
	r.Header.Set("Authorization", "Bearer fixture")
	w := httptest.NewRecorder()
	cancel()
	api.ServeHTTP(w, r)
	if w.Code != http.StatusRequestTimeout || w.Body.Len() != 0 {
		t.Fatalf("cancelled request returned %d with %d response bytes", w.Code, w.Body.Len())
	}
}

func testDatabaseURL(t *testing.T) string {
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
	t.Cleanup(func() {
		if _, err := admin.Exec("DROP SCHEMA " + schema + " CASCADE"); err != nil {
			t.Error(err)
		}
	})
	q := u.Query()
	q.Set("search_path", schema)
	u.RawQuery = q.Encode()
	return u.String()
}

func testDB(t *testing.T) *sql.DB {
	t.Helper()
	db, e := sql.Open("postgres", testDatabaseURL(t))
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
	out, e := exec.Command("python3", "-B", "demo.py", server.URL).CombinedOutput()
	if e != nil {
		t.Fatalf("%v: %s", e, out)
	}
	t.Log(string(out))
}

func TestAuthenticatedDemo(t *testing.T) {
	demoProcesses(t, "demo.py", "--auth")
}

func TestCoordinatedDemo(t *testing.T) {
	demoProcesses(t, "tests/team_demo.py")
}

// Each process starts its own authenticated server. The database owns all
// progress. Test credentials and expected API responses live in t.TempDir.
func demoProcesses(t *testing.T, script string, options ...string) {
	t.Helper()
	if phase := os.Getenv("BOTARCH_DEMO_PHASE"); phase != "" {
		if (phase != "--record" && phase != "--verify") || os.Getenv("BOTARCH_DEMO_DATABASE_URL") == "" || len(os.Getenv("BOTARCH_ADMIN_TOKEN")) < 32 {
			t.Fatal("invalid demo subprocess configuration")
		}
		db, err := sql.Open("postgres", os.Getenv("BOTARCH_DEMO_DATABASE_URL"))
		if err != nil {
			t.Fatal(err)
		}
		defer db.Close()
		if err := migrate(context.Background(), db); err != nil {
			t.Fatal(err)
		}
		s := service{db: db, lease: 2 * time.Second, admin: os.Getenv("BOTARCH_ADMIN_TOKEN")}
		server := httptest.NewServer(s.routes())
		defer server.Close()
		args := append([]string{"-B", script, server.URL}, options...)
		cmd := exec.Command("python3", append(args, phase, os.Getenv("BOTARCH_DEMO_SNAPSHOT"))...)
		out, err := cmd.CombinedOutput()
		if err != nil {
			t.Fatalf("%v: %s", err, out)
		}
		t.Log(string(out))
		return
	}
	dsn := testDatabaseURL(t)
	snapshot := filepath.Join(t.TempDir(), "progress.json")
	var secret [32]byte
	if _, err := rand.Read(secret[:]); err != nil {
		t.Fatal(err)
	}
	for _, phase := range []string{"--record", "--verify"} {
		cmd := exec.Command(os.Args[0], "-test.run=^"+t.Name()+"$", "-test.v")
		cmd.Env = append(os.Environ(), "BOTARCH_DEMO_PHASE="+phase, "BOTARCH_DEMO_DATABASE_URL="+dsn,
			"BOTARCH_DEMO_SNAPSHOT="+snapshot, "BOTARCH_ADMIN_TOKEN="+hex.EncodeToString(secret[:]))
		out, err := cmd.CombinedOutput()
		if err != nil {
			t.Fatalf("%v: %s", err, out)
		}
		t.Log(string(out))
	}
}

func TestAuthenticatedUpgrade(t *testing.T) {
	db := testDB(t)
	_, e := db.Exec(initial + "; CREATE TABLE botarch_versions(version integer PRIMARY KEY); INSERT INTO botarch_versions VALUES(1); INSERT INTO goals(kind,title,priority) VALUES('life','legacy',1); INSERT INTO bots(name,capabilities,status) VALUES('legacy',ARRAY['old'],'ready'); INSERT INTO items(goal_id,capability,instruction) VALUES(1,'old','fixture')")
	if e != nil {
		t.Fatal(e)
	}
	// Use only v1 columns when seeding an actual pre-migration lease.
	if _, e = db.Exec(`WITH leased AS (
		UPDATE items SET state='leased',bot_id=1,token=gen_random_uuid(),
		expires_at=clock_timestamp()+interval '30 seconds' WHERE id=1 RETURNING *
	) INSERT INTO attempts(item_id,bot_id,expires_at) SELECT id,bot_id,expires_at FROM leased`); e != nil {
		t.Fatal(e)
	}
	if e = migrate(context.Background(), db); e != nil {
		t.Fatal(e)
	}
	var preserved bool
	if e = db.QueryRow("SELECT EXISTS(SELECT FROM attempts JOIN bots ON bots.id=attempts.bot_id WHERE credential_hash IS NULL AND item_id=1)").Scan(&preserved); e != nil || !preserved {
		t.Fatal("legacy claim lost", e)
	}
	runWorkerSmoke(t, db, "tests/auth_smoke.py", time.Second)
}

func TestOfflineProvider(t *testing.T) {
	db := testDB(t)
	if err := migrate(context.Background(), db); err != nil {
		t.Fatal(err)
	}
	runWorkerSmoke(t, db, "tests/provider_smoke.py", 10*time.Second)
}

func TestCoordination(t *testing.T) {
	db := testDB(t)
	if err := migrate(context.Background(), db); err != nil {
		t.Fatal(err)
	}
	runWorkerSmoke(t, db, "tests/coordination_smoke.py", 15*time.Second)
}

func TestAdapterRoundTrip(t *testing.T) {
	db := testDB(t)
	if err := migrate(context.Background(), db); err != nil {
		t.Fatal(err)
	}
	runWorkerSmoke(t, db, "tests/adapter_smoke.py", 10*time.Second)
}

func TestSupervisedTeam(t *testing.T) {
	db := testDB(t)
	if err := migrate(context.Background(), db); err != nil {
		t.Fatal(err)
	}
	runWorkerSmoke(t, db, "tests/team_smoke.py", 10*time.Second)
}

func runWorkerSmoke(t *testing.T, db *sql.DB, script string, lease time.Duration) {
	t.Helper()
	var secret [32]byte
	if _, e := rand.Read(secret[:]); e != nil {
		t.Fatal(e)
	}
	admin := hex.EncodeToString(secret[:])
	server := httptest.NewServer(service{db: db, lease: lease, admin: admin}.routes())
	defer server.Close()
	cmd := exec.Command("python3", "-B", script, server.URL)
	cmd.Env = append(os.Environ(), "BOTARCH_ADMIN_TOKEN="+admin)
	out, e := cmd.CombinedOutput()
	if e != nil {
		t.Fatalf("%v: %s", e, out)
	}
	t.Log(string(out))
}
