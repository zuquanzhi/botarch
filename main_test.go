package main

import (
	"context"
	"database/sql"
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
func TestSchedulerHTTP(t *testing.T) {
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
	defer admin.Close()
	schema := fmt.Sprintf("botarch_test_%d", time.Now().UnixNano())
	if _, e = admin.Exec("CREATE SCHEMA " + schema); e != nil {
		t.Fatal(e)
	}
	defer admin.Exec("DROP SCHEMA " + schema + " CASCADE")
	q := u.Query()
	q.Set("search_path", schema)
	u.RawQuery = q.Encode()
	db, e := sql.Open("postgres", u.String())
	if e != nil {
		t.Fatal(e)
	}
	defer db.Close()
	for range 2 {
		if e = migrate(context.Background(), db); e != nil {
			t.Fatal(e)
		}
	}
	server := httptest.NewServer(service{db, time.Second}.routes())
	defer server.Close()
	out, e := exec.Command("python3", "demo.py", server.URL).CombinedOutput()
	if e != nil {
		t.Fatalf("%v: %s", e, out)
	}
	t.Log(string(out))
}
