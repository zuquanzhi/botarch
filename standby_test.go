package main

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestCoordinatorStandby(t *testing.T) {
	db := testDB(t)
	if err := migrate(context.Background(), db); err != nil {
		t.Fatal(err)
	}
	sql := func(q string, args ...any) {
		t.Helper()
		if _, err := db.Exec(q, args...); err != nil {
			t.Fatal(err)
		}
	}
	api := service{db: db, admin: "fixture-admin", lease: time.Minute}.routes()
	call := func(method, path, token, body string, want int) string {
		t.Helper()
		req := httptest.NewRequest(method, "/v1/"+path, strings.NewReader(body))
		req.Header.Set("Authorization", "Bearer "+token)
		w := httptest.NewRecorder()
		api.ServeHTTP(w, req)
		if w.Code != want {
			t.Fatalf("%s %s got %d, want %d", method, path, w.Code, want)
		}
		return w.Body.String()
	}
	const admin = "fixture-admin"
	keys := map[int]string{}
	for i, capability := range []string{"coordinate", "coordinate", "coordinate", "writing"} {
		reply := call("POST", "bots", admin, fmt.Sprintf(`{"name":"bot%d","capabilities":["%s"],"status":"ready"}`, i, capability), 201)
		var bot struct {
			ID    int
			Token string `json:"bot_token"`
		}
		if err := json.Unmarshal([]byte(reply), &bot); err != nil || bot.Token == "" {
			t.Fatal("registration failed")
		}
		keys[bot.ID] = bot.Token
	}
	for _, bad := range []struct {
		fields string
		status int
	}{
		{`"backup_coordinator_id":2`, 400},
		{`"coordinator_id":1,"backup_coordinator_id":1`, 400},
		{`"coordinator_id":1,"backup_coordinator_id":4`, 409},
		{`"coordinator_id":1,"backup_coordinator_id":99`, 409},
	} {
		call("POST", "goals", admin, `{"kind":"work","title":"bad",`+bad.fields+"}", bad.status)
	}
	claim := func(id, want int) map[string]any {
		t.Helper()
		body := call("POST", fmt.Sprintf("bots/%d/claims", id), keys[id], "", want)
		var job map[string]any
		if want == 200 {
			if err := json.Unmarshal([]byte(body), &job); err != nil {
				t.Fatal(err)
			}
		}
		return job
	}
	finish := func(bot int, job map[string]any, want int) {
		t.Helper()
		data, _ := json.Marshal(map[string]any{"bot_id": bot, "lease_token": job["lease_token"], "result": map[string]string{
			"action": "report", "message": "Synthetic review complete",
		}})
		call("POST", fmt.Sprintf("items/%.0f/completion", job["id"]), keys[bot], string(data), want)
	}
	expire := func(job map[string]any) {
		t.Helper()
		sql(`WITH changed AS (UPDATE items SET expires_at=clock_timestamp()-interval '1 second'
             WHERE id=$1 RETURNING expires_at) UPDATE attempts SET expires_at=(SELECT expires_at FROM changed)
             WHERE id=$2`, job["id"], job["attempt_id"])
	}
	call("POST", "goals", admin, `{"kind":"life","title":"primary only","coordinator_id":1}`, 201)
	private := claim(1, 200)
	expire(private)
	claim(2, 204)
	finish(1, claim(1, 200), 204)
	call("POST", "goals", admin, `{"kind":"work","title":"shared plan","coordinator_id":1,"backup_coordinator_id":2}`, 201)
	claim(2, 204)
	primary := claim(1, 200)
	claim(2, 204)
	expire(primary)
	claim(3, 204)
	backup := claim(2, 200)
	if backup["id"] != primary["id"] || backup["lease_token"] == primary["lease_token"] ||
		backup["context"].(map[string]any)["title"] != "shared plan" {
		t.Fatal("unexpected takeover")
	}
	claim(1, 204)
	finish(1, primary, 409)
	finish(3, backup, 409)
	impersonation, _ := json.Marshal(map[string]any{"bot_id": 2, "lease_token": backup["lease_token"],
		"result": map[string]string{"action": "report", "message": "impersonation"}})
	call("POST", fmt.Sprintf("items/%.0f/completion", backup["id"]), keys[3], string(impersonation), 403)
	finish(2, backup, 204)
	path := fmt.Sprintf("goals/%.0f", backup["goal_id"])
	snapshot := call("GET", path, admin, "", 200)
	var saved struct {
		Status string
		Backup int `json:"backup_coordinator_id"`
		Items  []struct {
			Attempts []struct {
				Bot int `json:"bot_id"`
			}
		}
	}
	if err := json.Unmarshal([]byte(snapshot), &saved); err != nil || saved.Status != "active" || saved.Backup != 2 ||
		len(saved.Items) != 1 || len(saved.Items[0].Attempts) != 2 || saved.Items[0].Attempts[1].Bot != 2 {
		t.Fatal("takeover history missing")
	}
	call("POST", path+"/messages", admin, fmt.Sprintf(`{"report_id":%.0f,"message":"Review again"}`, backup["id"]), 204)
	claim(2, 204)
	sql("UPDATE items SET created_at=clock_timestamp()-interval '3 minutes' WHERE state='queued'")
	claim(3, 204)
	queued := claim(2, 200)
	if queued["instruction"] != "Review again" {
		t.Fatal("backup received wrong follow-up")
	}
	finish(2, queued, 204)
}
