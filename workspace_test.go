package main

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"strings"
	"testing"
	"time"
)

func TestWorkspaceBoundary(t *testing.T) {
	admin := strings.Repeat("a", 32)
	handler := service{admin: admin}.routes()
	for _, path := range []string{"/", "/web/app.css", "/web/app.js", "/web/forms.js", "/web/ui.js", "/web/views.js", "/web/labels.js", "/web/control.js", "/web/room.js", "/web/manifest.webmanifest", "/assets/botarch.svg", "/assets/botarch-dark.svg"} {
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, httptest.NewRequest(http.MethodGet, path, nil))
		if w.Code != 200 || w.Body.Len() == 0 || strings.Contains(w.Body.String(), admin) ||
			w.Header().Get("Cache-Control") != "no-store" || w.Header().Get("X-Content-Type-Options") != "nosniff" ||
			!strings.Contains(w.Header().Get("Content-Security-Policy"), "frame-ancestors 'none'") {
			t.Fatalf("unexpected public response %s: %d %v", path, w.Code, w.Header())
		}
		if strings.HasSuffix(path, ".js") && !strings.Contains(w.Header().Get("Content-Type"), "javascript") {
			t.Fatalf("bad module type: %v", w.Header())
		}
	}
	for _, path := range []string{"/v1/goals", "/v1/bots", "/v1/inbox", "/v1/me", "/v1/channels", "/v1/feed", "/go.mod", "/web/", "/web/index.html", "/assets/", "/migrations/001.sql"} {
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, httptest.NewRequest(http.MethodGet, path, nil))
		if w.Code != 401 || w.Body.Len() != 0 {
			t.Fatalf("unauthenticated request %s got %d", path, w.Code)
		}
	}
	w := httptest.NewRecorder()
	service{}.routes().ServeHTTP(w, httptest.NewRequest(http.MethodGet, "/", nil))
	if w.Code != 404 {
		t.Fatal("dev mode must not serve a workspace")
	}
}

// The optional browser test runs in CI. It uses the same isolated schema
// and the same HTTP handlers as the other integration tests.
func TestWorkspaceBrowser(t *testing.T) {
	if os.Getenv("BOTARCH_PLAYWRIGHT_CORE") == "" || os.Getenv("BOTARCH_CHROME") == "" {
		t.Skip("set BOTARCH_PLAYWRIGHT_CORE and BOTARCH_CHROME for the browser test")
	}
	db := testDB(t)
	if err := migrate(context.Background(), db); err != nil {
		t.Fatal(err)
	}
	var secret [32]byte
	if _, err := rand.Read(secret[:]); err != nil {
		t.Fatal(err)
	}
	admin := hex.EncodeToString(secret[:])
	server := httptest.NewServer(withTestConnector(t, service{db: db, admin: admin, lease: 3 * time.Second}).routes())
	defer server.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 90*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, "node", "tests/workspace.cjs", server.URL)
	cmd.Env = append(os.Environ(), "BOTARCH_ADMIN_TOKEN="+admin)
	out, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("browser: %v\n%s", err, out)
	}
	t.Log(string(out))
}
