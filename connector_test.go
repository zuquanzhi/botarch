package main

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"strings"
	"testing"
	"time"
)

func withTestConnector(t *testing.T, s service) service {
	t.Helper()
	relay := httptest.NewUnstartedServer(nil)
	s.connectorURL = "http://" + relay.Listener.Addr().String()
	relay.Config.Handler = s.connectorRoutes()
	relay.Start()
	t.Cleanup(relay.Close)
	return s
}

func TestAssistantConnectors(t *testing.T) {
	db := testDB(t)
	if err := migrate(context.Background(), db); err != nil {
		t.Fatal(err)
	}
	admin, _, err := issueCredential()
	if err != nil {
		t.Fatal(err)
	}
	s := withTestConnector(t, service{db: db, admin: admin, lease: 30 * time.Second})
	api := httptest.NewServer(s.routes())
	defer api.Close()
	cmd := exec.Command("python3", "-B", "tests/connector_smoke.py", api.URL, s.connectorURL)
	cmd.Env = append(os.Environ(), "BOTARCH_ADMIN_TOKEN="+admin)
	out, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("%v: %s", err, out)
	}
	t.Log(string(out))
}

func connectorRequest(t *testing.T, h http.Handler, token, path, body string, code int) map[string]any {
	t.Helper()
	method := http.MethodPost
	if body == "" {
		method = http.MethodGet
	}
	r := httptest.NewRequest(method, path, strings.NewReader(body))
	r.Header.Set("Authorization", "Bearer "+token)
	r.Header.Set("Content-Type", "application/json")
	w := httptest.NewRecorder()
	h.ServeHTTP(w, r)
	if w.Code != code {
		t.Fatalf("%s %s got %d, expected %d", method, path, w.Code, code)
	}
	var data map[string]any
	if code < 300 && w.Body.Len() > 0 {
		if err := json.Unmarshal(w.Body.Bytes(), &data); err != nil {
			t.Fatal(err)
		}
	}
	return data
}

func TestConnectorLease(t *testing.T) {
	db, _ := claimFixture(t)
	s := service{db: db, admin: "fixture", lease: 30 * time.Second, connectorURL: "http://127.0.0.1:9231"}
	api, relay := s.routes(), s.connectorRoutes()
	register := func(name string) string {
		res := connectorRequest(t, api, s.admin, "/v1/bots", fmt.Sprintf(`{"name":"%s","capabilities":["research"],"connector":true,"status":"ready"}`, name), 201)
		if res["bot_token"] != nil || res["connector_url"] != s.connectorURL {
			t.Fatal("expected a connector-only registration")
		}
		return res["connector_token"].(string)
	}
	muse, dot := register("Muse"), register("Dot")
	call := func(key, path, body string, status int) map[string]any {
		return connectorRequest(t, relay, key, "/v1/connector/"+path, body, status)
	}
	for _, wrong := range []string{"", s.admin, "worker-1"} {
		call(wrong, "status", "", 401)
	}
	connectorRequest(t, api, muse, "/v1/bots/3/claims", "{}", 401)
	connectorRequest(t, api, muse, "/v1/goals", "", 401)
	connectorRequest(t, relay, muse, "/v1/goals", "", 404)
	connectorRequest(t, api, s.admin, "/v1/bots", `{"name":"lead","capabilities":["coordinate"],"connector":true,"status":"ready"}`, 400)
	call(muse, "claim", `{"request_id":"a","goal_id":1}`, 400)
	if call(muse, "status", "", 200)["available"] != false || call(muse, "claim", `{"request_id":"a"}`, 200)["state"] != "empty" {
		t.Fatal("unlisted goals must not be visible, including goals with no worker list")
	}
	exec := func(q string) {
		t.Helper()
		if _, err := db.Exec(q); err != nil {
			t.Fatal(err)
		}
	}
	exec(`UPDATE goals SET worker_ids=ARRAY[3,4]::bigint[] WHERE id=1`)
	if call(muse, "status", "", 200)["available"] != true {
		t.Fatal("expected an available assignment")
	}
	job := call(muse, "claim", `{"request_id":"attempt-one"}`, 200)
	if job["instruction"] != "low" || job["lease_token"] != nil || job["can_block"] != false {
		t.Fatal("incorrect projection")
	}
	receipt := job["receipt"].(string)
	out := fmt.Sprintf(`{"receipt":"%s","text":"result"}`, receipt)
	call(dot, "complete", out, 409)
	call(muse, "block", out, 409)
	// Simulate a new HTTP process with no knowledge of prior requests.
	relay = s.connectorRoutes()
	if call(muse, "claim", `{"request_id":"attempt-one"}`, 200)["receipt"] != receipt {
		t.Fatal("lost in-flight receipt")
	}
	if call(muse, "claim", `{"request_id":"another"}`, 200)["state"] != "empty" {
		t.Fatal("extra slot")
	}
	exec(`UPDATE items SET expires_at=clock_timestamp()+interval '4 seconds' WHERE id=1;
	UPDATE attempts SET expires_at=(SELECT expires_at FROM items WHERE id=1) WHERE item_id=1;
	UPDATE connector_claims SET finish_by=clock_timestamp()+interval '12 seconds'`)
	if err := s.renewConnectors(context.Background()); err != nil {
		t.Fatal(err)
	}
	var bounded bool
	if err := db.QueryRow(`SELECT a.expires_at=i.expires_at AND i.expires_at=c.finish_by
		FROM attempts a JOIN items i ON i.id=a.item_id JOIN connector_claims c ON c.attempt_id=a.id`).Scan(&bounded); err != nil || !bounded {
		t.Fatalf("renewal must be bounded and persisted: %v", err)
	}
	exec(`UPDATE items SET expires_at=clock_timestamp()-interval '1 second' WHERE id=1;
	UPDATE attempts SET expires_at=(SELECT expires_at FROM items WHERE id=1) WHERE item_id=1`)
	if err := s.renewConnectors(context.Background()); err != nil {
		t.Fatal(err)
	}
	call(muse, "claim", `{"request_id":"attempt-one"}`, 409)
	replacement := call(dot, "claim", `{"request_id":"attempt-one"}`, 200)
	if replacement["receipt"] == receipt || replacement["operation_id"] != job["operation_id"] {
		t.Fatal("takeover must rotate receipts on the same item")
	}
	call(muse, "complete", out, 409)
	next := strings.Replace(out, receipt, replacement["receipt"].(string), 1)
	call(dot, "complete", next, 200)
	call(dot, "complete", next, 200)
	call(dot, "complete", strings.Replace(next, "result", "changed", 1), 409)
	call(dot, "claim", `{"request_id":"attempt-one"}`, 409)
	var attempts, finished int
	if err := db.QueryRow(`SELECT count(*), count(completed_at) FROM attempts`).Scan(&attempts, &finished); err != nil || attempts != 2 || finished != 1 {
		t.Fatalf("attempts=%d finished=%d error=%v", attempts, finished, err)
	}
}

func TestConnectorPolicy(t *testing.T) {
	for _, addr := range []string{"0.0.0.0:8911", "[::]:8911", ":8911", "localhost:8911", "192.0.2.1:8911"} {
		if loopbackAddr(addr) {
			t.Fatalf("unexpected listener address %s", addr)
		}
	}
	db, api := claimFixture(t)
	body := `{"name":"Muse","capabilities":["research"],"cost_units":4,"connector":true,"status":"ready"}`
	connectorRequest(t, api, "fixture", "/v1/bots", body, 409)
	s := service{db: db, admin: "fixture", lease: 30 * time.Second, connectorURL: "http://127.0.0.1:8911"}
	api, relay := s.routes(), s.connectorRoutes()
	res := connectorRequest(t, api, s.admin, "/v1/bots", body, 201)
	key := res["connector_token"].(string)
	claim := func(request string) map[string]any {
		return connectorRequest(t, relay, key, "/v1/connector/claim", fmt.Sprintf(`{"request_id":"%s"}`, request), 200)
	}
	run := func(q string) {
		t.Helper()
		if _, err := db.Exec(q); err != nil {
			t.Fatal(err)
		}
	}
	run(`UPDATE goals SET worker_ids=ARRAY[3]::bigint[],budget_units=4`)
	if claim("daily-hold")["state"] != "empty" {
		t.Fatal("connector bypassed daily limit")
	}
	run(`UPDATE workspace_policy SET daily_limit_units=4,review_capabilities=ARRAY['research']`)
	if claim("approval-hold")["state"] != "empty" {
		t.Fatal("connector bypassed mandatory approval")
	}
	connectorRequest(t, api, s.admin, "/v1/items/2/authorize", `{"action":"approve"}`, 204)
	assigned := claim("authorized")
	if assigned["instruction"] != "high" || claim("authorized")["receipt"] != assigned["receipt"] {
		t.Fatal("expected one approved claim and an identical retry")
	}
	connectorRequest(t, relay, key, "/v1/connector/complete", fmt.Sprintf(`{"receipt":"%s","text":"Checked."}`, assigned["receipt"]), 200)
	run(`UPDATE workspace_policy SET review_capabilities='{}'`)
	if claim("second")["state"] != "empty" {
		t.Fatal("spent daily allowance was reused")
	}
	var spent int
	if err := db.QueryRow("SELECT today_units FROM current_policy").Scan(&spent); err != nil || spent != 4 {
		t.Fatalf("charged %d units, expected exactly four: %v", spent, err)
	}
}
