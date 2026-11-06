// Command server runs the license HTTP API. It is meant to sit behind a
// TLS-terminating reverse proxy (see deploy/Caddyfile) rather than take
// public traffic directly.
package main

import (
	"encoding/hex"
	"log"
	"net/http"
	"os"
	"time"

	"license-mvp/server/internal/aiconfig"
	"license-mvp/server/internal/api"
	"license-mvp/server/internal/license"
	"license-mvp/server/internal/store"
)

func main() {
	dbPath := envOr("LICENSE_DB_PATH", "./data/licenses.json")
	addr := envOr("LICENSE_LISTEN_ADDR", "127.0.0.1:8787")
	secretHex := os.Getenv("LICENSE_SECRET")
	if secretHex == "" {
		log.Fatal("LICENSE_SECRET is not set. Generate one with: openssl rand -hex 32")
	}
	secret, err := hex.DecodeString(secretHex)
	if err != nil || len(secret) < 16 {
		log.Fatal("LICENSE_SECRET must be a hex string of at least 32 bytes (64 hex chars)")
	}

	st, err := store.Open(dbPath)
	if err != nil {
		log.Fatalf("failed to open store: %v", err)
	}
	srv := api.New(st, license.NewSigner(secret))
	srv.AIConfigPath = envOr("LICENSE_AI_CONFIG_PATH", aiconfig.Path(dbPath))

	mux := http.NewServeMux()
	mux.HandleFunc("/api/redeem", srv.Redeem)
	mux.HandleFunc("/api/ai/config", srv.AIConfig)
	mux.HandleFunc("/api/ai/generate", srv.AIGenerate)
	mux.HandleFunc("/api/verify", srv.Verify)
	mux.HandleFunc("/healthz", func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write([]byte("ok"))
	})

	httpSrv := &http.Server{
		Addr:         addr,
		Handler:      mux,
		ReadTimeout:  10 * time.Second,
		WriteTimeout: 180 * time.Second,
		IdleTimeout:  60 * time.Second,
	}
	log.Printf("license server listening on %s (db=%s)", addr, dbPath)
	log.Fatal(httpSrv.ListenAndServe())
}

func envOr(key, def string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return def
}
