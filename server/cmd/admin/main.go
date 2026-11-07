// Command admin manages the license store directly: generate cards to
// sell, revoke one, or list current state. It operates on the same JSON
// file as the running server (safe to use while the server is up, thanks
// to store's file locking).
package main

import (
	"crypto/rand"
	"flag"
	"fmt"
	"log"
	"os"
	"strings"

	"license-mvp/server/internal/store"
)

func main() {
	op := flag.String("op", "", "operation: gen | revoke | list")
	plan := flag.String("plan", "30d", "plan for gen: 30d | 365d | lifetime")
	builtinAI := flag.Bool("builtin-ai", false, "allow server-funded built-in AI")
	count := flag.Int("count", 1, "number of cards to generate")
	code := flag.String("code", "", "card code for revoke")
	note := flag.String("note", "", "optional note stored with generated cards")
	dbPath := flag.String("db", envOr("LICENSE_DB_PATH", "./data/licenses.json"), "path to license store json file")
	flag.Parse()

	st, err := store.Open(*dbPath)
	if err != nil {
		log.Fatalf("open store: %v", err)
	}

	switch *op {
	case "gen":
		p := store.Plan(*plan)
		if _, ok := p.Duration(); !ok && p != store.PlanLifetime {
			log.Fatalf("unknown plan %q (use 30d | 365d | lifetime)", *plan)
		}
		codes, err := st.Generate(p, *count, *note, randomCode, *builtinAI)
		if err != nil {
			log.Fatalf("generate: %v", err)
		}
		for _, c := range codes {
			fmt.Println(c)
		}
	case "revoke":
		if *code == "" {
			log.Fatal("missing -code")
		}
		if err := st.Revoke(strings.ToUpper(strings.TrimSpace(*code))); err != nil {
			log.Fatalf("revoke: %v", err)
		}
		fmt.Println("revoked:", *code)
	case "list":
		cards, err := st.List()
		if err != nil {
			log.Fatalf("list: %v", err)
		}
		for _, c := range cards {
			exp := "-"
			if c.ExpiresAt != nil {
				exp = c.ExpiresAt.Format("2006-01-02")
			}
			fmt.Printf("%-24s plan=%-8s status=%-8s machine=%-32s expires=%s\n", c.Code, c.Plan, c.Status, c.MachineID, exp)
		}
	default:
		fmt.Println("usage:")
		fmt.Println("  admin -op=gen -plan=30d -count=10 [-note=\"2026-10 batch\"]")
		fmt.Println("  admin -op=revoke -code=AB3K-7F2M-QX9P-2R4T")
		fmt.Println("  admin -op=list")
		os.Exit(1)
	}
}

func envOr(key, def string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return def
}

// randomCode generates a human-typable code like AB3K-7F2M-QX9P-2R4T,
// avoiding visually ambiguous characters (0/O, 1/I).
func randomCode() string {
	const alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
	buf := make([]byte, 16)
	if _, err := rand.Read(buf); err != nil {
		panic(err)
	}
	var sb strings.Builder
	for i, b := range buf {
		if i > 0 && i%4 == 0 {
			sb.WriteByte('-')
		}
		sb.WriteByte(alphabet[int(b)%len(alphabet)])
	}
	return sb.String()
}
