package main

import (
	"embed"
	"net/http"
)

// Embed only the public shell. Data and actions still pass through the exact
// same authenticated API used by the CLI. No secrets go into the document.
//
//go:embed web/index.html web/app.css web/app.js web/labels.js web/forms.js web/ui.js web/views.js web/control.js web/room.js web/manifest.webmanifest assets/botarch.svg assets/botarch-dark.svg
var workspaceFiles embed.FS

func workspace(api http.Handler) http.Handler {
	mux := http.NewServeMux()
	mux.Handle("/", api)
	for _, path := range []string{"web/index.html", "web/app.css", "web/app.js", "web/labels.js", "web/forms.js", "web/ui.js", "web/views.js", "web/control.js", "web/room.js", "web/manifest.webmanifest", "assets/botarch.svg", "assets/botarch-dark.svg"} {
		route := "GET /" + path
		if path == "web/index.html" {
			route = "GET /{$}"
		}
		mux.HandleFunc(route, func(w http.ResponseWriter, r *http.Request) {
			w.Header().Set("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; manifest-src 'self'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'")
			w.Header().Set("X-Content-Type-Options", "nosniff")
			w.Header().Set("Referrer-Policy", "no-referrer")
			w.Header().Set("Cache-Control", "no-store")
			http.ServeFileFS(w, r, workspaceFiles, path)
		})
	}
	return mux
}
