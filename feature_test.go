package main

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func featureTest(t *testing.T, script string) {
	t.Helper()
	db := testDB(t)
	if err := migrate(context.Background(), db); err != nil {
		t.Fatal(err)
	}
	runWorkerSmoke(t, db, "tests/"+script+"_smoke.py", 30*time.Second)
}

func TestWorkspacePolicy(t *testing.T)  { featureTest(t, "policy") }
func TestOperatorCLI(t *testing.T)      { featureTest(t, "operator") }
func TestTeamAvailability(t *testing.T) { featureTest(t, "availability") }
func TestPersonalTeam(t *testing.T)     { featureTest(t, "personal") }
func TestReplaceBot(t *testing.T)       { featureTest(t, "replacement") }
func TestAutomationPolicy(t *testing.T) { featureTest(t, "automation") }
func TestChannelScope(t *testing.T)     { featureTest(t, "channel") }
func TestAdapterProtocols(t *testing.T) { featureTest(t, "protocol") }
func TestProjectReview(t *testing.T)    { featureTest(t, "review") }
func TestDocumentRevision(t *testing.T) { featureTest(t, "rework") }
func TestGoalWakeups(t *testing.T)      { featureTest(t, "agenda") }
func TestScopedSharing(t *testing.T)    { featureTest(t, "sharing") }
func TestArtifactHandoff(t *testing.T)  { featureTest(t, "handoff") }
func TestParallelReview(t *testing.T)   { featureTest(t, "parallel") }

func TestExpiredChannel(t *testing.T) {
	db, api := claimFixture(t)
	token, digest, err := issueCredential()
	if err != nil {
		t.Fatal(err)
	}
	_, err = db.Exec(`INSERT INTO channels(name,goal_ids,credential_hash,event_limit,expires_at)
		VALUES ('expired',ARRAY[1],$1,3,clock_timestamp()-interval '1 second')`, digest)
	if err != nil {
		t.Fatal(err)
	}
	for method, path := range map[string]string{"GET": "/v1/feed", "POST": "/v1/feed/1/events"} {
		r := httptest.NewRequest(method, path, strings.NewReader(`{"event_key":"1","message":"expired"}`))
		r.Header.Set("Authorization", "Bearer "+token)
		w := httptest.NewRecorder()
		api.ServeHTTP(w, r)
		if w.Code != http.StatusUnauthorized {
			t.Fatalf("expired credential on %s got %d", path, w.Code)
		}
	}
}
