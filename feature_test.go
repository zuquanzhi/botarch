package main

import (
	"context"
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
func TestAdapterProtocols(t *testing.T) { featureTest(t, "protocol") }
func TestProjectReview(t *testing.T)    { featureTest(t, "review") }
func TestGoalWakeups(t *testing.T)      { featureTest(t, "agenda") }
func TestScopedSharing(t *testing.T)    { featureTest(t, "sharing") }
func TestParallelReview(t *testing.T)   { featureTest(t, "parallel") }
