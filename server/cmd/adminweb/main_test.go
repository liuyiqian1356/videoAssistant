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

func postForm(path string, form url.Values) *http.Request {
	r := httptest.NewRequest(http.MethodPost, path, strings.NewReader(form.Encode()))
	r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	return r
}
