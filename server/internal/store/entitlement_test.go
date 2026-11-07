package store

import (
	"os"
	"path/filepath"
	"testing"
)

func TestBuiltinAIDefaultAndLegacyMigration(t *testing.T) {
	path := filepath.Join(t.TempDir(), "cards.json")
	if err := os.WriteFile(path, []byte(`{"cards":{"OLD":{"code":"OLD","plan":"lifetime","status":"unused"}}}`), 0600); err != nil {
		t.Fatal(err)
	}
	s, err := Open(path)
	if err != nil {
		t.Fatal(err)
	}
	old, err := s.Lookup("OLD")
	if err != nil || !old.CanUseBuiltinAI() {
		t.Fatal("legacy permission lost", err)
	}
	for _, item := range []struct {
		code    string
		enabled bool
	}{{"NEW", false}, {"AI", true}} {
		_, err = s.Generate(PlanLifetime, 1, "", func() string { return item.code }, item.enabled)
		if err != nil {
			t.Fatal(err)
		}
	}
	reopened, err := Open(path)
	if err != nil {
		t.Fatal(err)
	}
	for code, want := range map[string]bool{"OLD": true, "NEW": false, "AI": true} {
		card, err := reopened.Lookup(code)
		if err != nil || card.CanUseBuiltinAI() != want {
			t.Fatalf("%s permission=%v, error=%v", code, card, err)
		}
	}
	if err := s.SetBuiltinAI("OLD", false); err != nil {
		t.Fatal(err)
	}
	old, err = reopened.Lookup("OLD")
	if err != nil || old.CanUseBuiltinAI() {
		t.Fatal("live permission change not persisted")
	}
	ai, _ := reopened.Lookup("AI")
	if !ai.CanUseBuiltinAI() {
		t.Fatal("other card changed")
	}
	if err := s.SetBuiltinAI("MISSING", true); err != ErrNotFound {
		t.Fatal(err)
	}
}

func TestReadOnlyLookupDoesNotRewriteDatabase(t *testing.T) {
	path := filepath.Join(t.TempDir(), "cards.json")
	s, err := Open(path)
	if err != nil {
		t.Fatal(err)
	}
	_, err = s.Generate(PlanLifetime, 1, "", func() string { return "TEST" })
	if err != nil {
		t.Fatal(err)
	}
	before, err := os.Stat(path)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = s.Lookup("TEST"); err != nil {
		t.Fatal(err)
	}
	after, err := os.Stat(path)
	if err != nil {
		t.Fatal(err)
	}
	if !os.SameFile(before, after) {
		t.Fatal("read-only lookup replaced database")
	}
}
