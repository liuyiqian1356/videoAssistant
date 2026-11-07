package main

import (
	"net/http"
	"net/http/httptest"
	"net/url"
	"path/filepath"
	"strings"
	"testing"

	"license-mvp/server/internal/store"
)

func TestAdminFlow(t *testing.T) {
	st, err := store.Open(filepath.Join(t.TempDir(), "licenses.json"))
	if err != nil {
		t.Fatal(err)
	}
	a := &app{store: st, csrf: strings.Repeat("a", 64)}
	home := httptest.NewRecorder()
	a.home(home, httptest.NewRequest(http.MethodGet, "/admin/", nil))
	if home.Code != http.StatusOK || !strings.Contains(home.Body.String(), "卡密管理") {
		t.Fatalf("dashboard: %d %s", home.Code, home.Body.String())
	}
	if strings.Contains(home.Body.String(), "{{") || !strings.Contains(home.Body.String(), "<b>0</b>") {
		t.Fatal("dashboard contains unrendered template markers or missing statistics")
	}
	bad := httptest.NewRecorder()
	a.generate(bad, postForm("/admin/generate", url.Values{"plan": {"30d"}, "count": {"1"}}))
	if bad.Code != http.StatusForbidden {
		t.Fatalf("missing CSRF: got %d", bad.Code)
	}
	form := url.Values{"csrf": {a.csrf}, "plan": {"30d"}, "count": {"2"}, "note": {"<script>alert(1)</script>"}}
	generated := httptest.NewRecorder()
	a.generate(generated, postForm("/admin/generate", form))
	if generated.Code != http.StatusOK || !strings.Contains(generated.Body.String(), "已生成 2 张") || !strings.Contains(generated.Body.String(), "确认吊销这张卡密？") || strings.Contains(generated.Body.String(), "<script>alert(1)</script>") || strings.Contains(generated.Body.String(), "{{") {
		t.Fatalf("generate: %d", generated.Code)
	}
	cards, err := st.List()
	if err != nil || len(cards) != 2 {
		t.Fatalf("cards: %d %v", len(cards), err)
	}
	revoked := httptest.NewRecorder()
	a.revoke(revoked, postForm("/admin/revoke", url.Values{"csrf": {a.csrf}, "code": {cards[0].Code}}))
	if revoked.Code != http.StatusOK {
		t.Fatalf("revoke: %d", revoked.Code)
	}
	card, err := st.Lookup(cards[0].Code)
	if err != nil || card.Status != store.StatusRevoked {
		t.Fatalf("revoke state: %v %v", card, err)
	}
	exported := httptest.NewRecorder()
	a.export(exported, httptest.NewRequest(http.MethodGet, "/admin/export.csv", nil))
	if exported.Code != http.StatusOK || !strings.Contains(exported.Body.String(), cards[0].Code) {
		t.Fatalf("export: %d", exported.Code)
	}
	fileRequest := httptest.NewRecorder()
	a.home(fileRequest, httptest.NewRequest(http.MethodGet, "/admin/dashboard.tmpl", nil))
	if fileRequest.Code != http.StatusNotFound {
		t.Fatalf("raw template route: got %d", fileRequest.Code)
	}
}

func TestSafeCSVText(t *testing.T) {
	for _, value := range []string{"=1+1", " +SUM(1)", "\t@evil"} {
		if !strings.HasPrefix(safeCSVText(value), "'") {
			t.Fatalf("unsafe CSV text: %q", value)
		}
	}
}

func TestRebindPreservesLicenseTerm(t *testing.T) {
	st, err := store.Open(filepath.Join(t.TempDir(), "licenses.json"))
	if err != nil {
		t.Fatal(err)
	}
	codes, err := st.Generate(store.Plan30Days, 1, "", randomCode)
	if err != nil {
		t.Fatal(err)
	}
	oldID := strings.Repeat("a", 32)
	newID := strings.Repeat("b", 32)
	before, err := st.Redeem(codes[0], oldID)
	if err != nil {
		t.Fatal(err)
	}
	a := &app{store: st, csrf: "test-csrf"}
	form := url.Values{"csrf": {a.csrf}, "code": {codes[0]}, "old_machine": {oldID}, "new_machine": {newID}}
	response := httptest.NewRecorder()
	a.rebind(response, postForm("/admin/rebind", form))
	if response.Code != http.StatusOK {
		t.Fatalf("rebind: %d", response.Code)
	}
	after, err := st.Redeem(codes[0], newID)
	if err != nil {
		t.Fatal(err)
	}
	if after.MachineID != newID || !after.ActivatedAt.Equal(*before.ActivatedAt) || !after.ExpiresAt.Equal(*before.ExpiresAt) {
		t.Fatal("rebind changed activation or expiry dates, or did not update the machine")
	}
	if _, err := st.Redeem(codes[0], oldID); err != store.ErrBoundElsewhere {
		t.Fatalf("old machine still accepted: %v", err)
	}
	response = httptest.NewRecorder()
	a.rebind(response, postForm("/admin/rebind", form))
	if response.Code != http.StatusConflict {
		t.Fatalf("stale rebind: %d", response.Code)
	}
}

func postForm(path string, form url.Values) *http.Request {
	r := httptest.NewRequest(http.MethodPost, path, strings.NewReader(form.Encode()))
	r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	return r
}

func TestCardAIChoiceAndProtectedUpdate(t *testing.T) {
	st, err := store.Open(filepath.Join(t.TempDir(), "cards.json"))
	if err != nil {
		t.Fatal(err)
	}
	a := &app{store: st, csrf: "test-csrf"}
	form := url.Values{"csrf": {a.csrf}, "plan": {"lifetime"}, "count": {"1"}, "builtin_ai": {"on"}}
	response := httptest.NewRecorder()
	a.generate(response, postForm("/admin/generate", form))
	if response.Code != 200 {
		t.Fatal(response.Code)
	}
	cards, _ := st.List()
	if len(cards) != 1 || !cards[0].CanUseBuiltinAI() {
		t.Fatal("generation checkbox ignored")
	}
	for _, test := range []struct {
		csrf, enabled string
		status        int
	}{{"wrong", "false", 403}, {a.csrf, "invalid", 400}, {a.csrf, "false", 200}} {
		response = httptest.NewRecorder()
		a.builtinAI(response, postForm("/admin/builtin-ai", url.Values{"csrf": {test.csrf}, "code": {cards[0].Code}, "enabled": {test.enabled}}))
		if response.Code != test.status {
			t.Fatal(response.Code, test.status)
		}
	}
	card, _ := st.Lookup(cards[0].Code)
	if card.CanUseBuiltinAI() {
		t.Fatal("permission was not disabled")
	}
}
