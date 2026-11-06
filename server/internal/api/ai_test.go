package api

import (
	"encoding/json"
	"io"
	"license-mvp/server/internal/aiconfig"
	"license-mvp/server/internal/license"
	"license-mvp/server/internal/store"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

type roundTripFunc func(*http.Request) (*http.Response, error)

func (f roundTripFunc) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }
func aiFixture(t *testing.T) (*Server, string, string) {
	t.Helper()
	dir := t.TempDir()
	st, err := store.Open(filepath.Join(dir, "licenses.json"))
	if err != nil {
		t.Fatal(err)
	}
	codes, err := st.Generate(store.PlanLifetime, 1, "AI test", func() string { return "TEST-AI-CARD-1234" })
	if err != nil {
		t.Fatal(err)
	}
	machine := strings.Repeat("a", 32)
	c, err := st.Redeem(codes[0], machine)
	if err != nil {
		t.Fatal(err)
	}
	signer := license.NewSigner([]byte(strings.Repeat("x", 32)))
	token, _ := signer.Sign(license.Claims{Card: c.Code, MachineID: machine})
	s := New(st, signer)
	s.AIConfigPath = filepath.Join(dir, "ai-models.json")
	err = aiconfig.Save(s.AIConfigPath, aiconfig.Config{Text: aiconfig.Model{Enabled: true, Provider: "deepseek", Model: "test-text", APIKey: "secret-text"}, Image: aiconfig.Model{Enabled: true, Provider: "volcengine", Model: "test-image", APIKey: "secret-image"}})
	if err != nil {
		t.Fatal(err)
	}
	return s, token, machine
}
func aiCall(s *Server, token, machine, kind string, config bool) *httptest.ResponseRecorder {
	raw, _ := json.Marshal(aiRequest{Token: token, MachineID: machine, Kind: kind, System: "JSON", Prompt: "test"})
	r := httptest.NewRequest("POST", "/api/ai/generate", strings.NewReader(string(raw)))
	w := httptest.NewRecorder()
	if config {
		s.AIConfig(w, r)
	} else {
		s.AIGenerate(w, r)
	}
	return w
}
func TestAIAuthAndPublicConfig(t *testing.T) {
	s, token, machine := aiFixture(t)
	for _, pair := range [][2]string{{"invalid", machine}, {token, strings.Repeat("b", 32)}} {
		if w := aiCall(s, pair[0], pair[1], "text", true); w.Code != 401 {
			t.Fatal(w.Code)
		}
	}
	w := aiCall(s, token, machine, "text", true)
	if w.Code != 200 || strings.Contains(w.Body.String(), "secret-") || strings.Contains(w.Body.String(), "api_key") {
		t.Fatal(w.Body.String())
	}
	claims, _ := s.Signer.Verify(token)
	if err := s.Store.Revoke(claims.Card); err != nil {
		t.Fatal(err)
	}
	if w = aiCall(s, token, machine, "text", false); w.Code != 403 {
		t.Fatal(w.Code)
	}
}
func TestAIProxyUsesServerModelsAndHidesErrors(t *testing.T) {
	s, token, machine := aiFixture(t)
	old := aiHTTP
	defer func() { aiHTTP = old }()
	calls := 0
	aiHTTP = &http.Client{Timeout: time.Second, Transport: roundTripFunc(func(r *http.Request) (*http.Response, error) {
		calls++
		var b map[string]any
		json.NewDecoder(r.Body).Decode(&b)
		if calls == 1 && (r.URL.Host != "api.deepseek.com" || b["model"] != "test-text" || r.Header.Get("Authorization") != "Bearer secret-text") {
			t.Fatal("wrong text upstream")
		}
		if calls == 2 && (r.URL.Host != "ark.cn-beijing.volces.com" || b["model"] != "test-image" || r.Header.Get("Authorization") != "Bearer secret-image") {
			t.Fatal("wrong image upstream")
		}
		body := `{"choices":[{"message":{"content":"script"}}]}`
		if calls == 2 {
			body = `{"data":[{"b64_json":"aW1hZ2U="}]}`
		}
		code := 200
		if calls == 3 {
			code = 401
			body = "secret-image raw provider error"
		}
		return &http.Response{StatusCode: code, Body: io.NopCloser(strings.NewReader(body)), Header: make(http.Header)}, nil
	})}
	if w := aiCall(s, token, machine, "text", false); w.Code != 200 || !strings.Contains(w.Body.String(), "script") {
		t.Fatal(w.Body.String())
	}
	if w := aiCall(s, token, machine, "image", false); w.Code != 200 || !strings.Contains(w.Body.String(), "aW1hZ2U=") {
		t.Fatal(w.Body.String())
	}
	if w := aiCall(s, token, machine, "image", false); w.Code != 502 || strings.Contains(w.Body.String(), "secret-image") {
		t.Fatal(w.Body.String())
	}
	for i := 0; i < 33; i++ {
		aiCall(s, token, machine, "text", false)
	}
	if w := aiCall(s, token, machine, "text", false); w.Code != 429 {
		t.Fatal(w.Code)
	}
}
