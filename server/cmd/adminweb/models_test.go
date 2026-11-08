package main

import (
	"io"
	"license-mvp/server/internal/aiconfig"
	"net/http"
	"net/http/httptest"
	"net/url"
	"path/filepath"
	"strings"
	"testing"
)

type modelTransport func(*http.Request) (*http.Response, error)

func (f modelTransport) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }
func TestModelDiscoveryMasksKeysAndFiltersCapability(t *testing.T) {
	a := &app{csrf: "csrf", aiPath: filepath.Join(t.TempDir(), "ai.json")}
	c := aiconfig.Config{Text: aiconfig.Model{Provider: "deepseek"}, Image: aiconfig.Model{Provider: "openai"}, Vision: aiconfig.Model{Provider: "volcengine"}, ProviderKeys: map[string]string{"openai": "server-private"}}
	if err := aiconfig.Save(a.aiPath, c); err != nil {
		t.Fatal(err)
	}
	old := modelHTTP
	defer func() { modelHTTP = old }()
	modelHTTP = &http.Client{Transport: modelTransport(func(r *http.Request) (*http.Response, error) {
		if r.URL.String() != "https://api.openai.com/v1/models" || r.Header.Get("Authorization") != "Bearer server-private" {
			t.Fatal(r.URL, "wrong stored credential")
		}
		return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(`{"data":[{"id":"gpt-image-1.5"},{"id":"gpt-5"},{"id":"whisper-1"}]}`))}, nil
	})}
	form := url.Values{"csrf": {"csrf"}, "provider": {"openai"}, "kind": {"image"}}
	w := httptest.NewRecorder()
	a.aiModels(w, postForm("/admin/ai/models", form))
	body := w.Body.String()
	if w.Code != 200 || !strings.Contains(body, "gpt-image-1.5") || strings.Contains(body, "gpt-5") || strings.Contains(body, "server-private") {
		t.Fatal(w.Code, body)
	}
	form.Del("csrf")
	w = httptest.NewRecorder()
	a.aiModels(w, postForm("/admin/ai/models", form))
	if w.Code != 403 {
		t.Fatal("CSRF missing")
	}
}
func TestBuiltinModelListsAlwaysAvailableWithoutKeys(t *testing.T) {
	a := &app{csrf: "csrf", aiPath: filepath.Join(t.TempDir(), "ai.json")}
	for _, provider := range []string{"deepseek", "volcengine", "openai", "minimax"} {
		w := httptest.NewRecorder()
		a.aiModels(w, postForm("/admin/ai/models", url.Values{"csrf": {"csrf"}, "provider": {provider}, "kind": {"text"}}))
		if w.Code != 200 || strings.Contains(w.Body.String(), `"models":[]`) {
			t.Fatal(provider, w.Code, w.Body.String())
		}
	}
}

func TestMiniMaxDiscoveryUsesSavedOrUnsavedRegion(t *testing.T) {
	a := &app{csrf: "csrf", aiPath: filepath.Join(t.TempDir(), "ai.json")}
	c := aiconfig.Config{MiniMaxRegion: "global", Text: aiconfig.Model{Provider: "deepseek"}, Image: aiconfig.Model{Provider: "volcengine"}, Vision: aiconfig.Model{Provider: "volcengine"}, ProviderKeys: map[string]string{"minimax": "regional-secret"}}
	if err := aiconfig.Save(a.aiPath, c); err != nil {
		t.Fatal(err)
	}
	old := modelHTTP
	defer func() { modelHTTP = old }()
	for _, item := range []struct {
		override, host string
		status         int
	}{{"", "api.minimax.io", 200}, {"cn", "api.minimax.cn", 200}, {"global", "api.minimax.io", 200}, {"invalid", "", 400}} {
		called := false
		modelHTTP = &http.Client{Transport: modelTransport(func(r *http.Request) (*http.Response, error) {
			called = true
			if r.URL.Host != item.host || r.URL.Path != "/v1/models" || r.Header.Get("Authorization") != "Bearer regional-secret" {
				t.Fatal("wrong regional upstream")
			}
			return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(`{"data":[{"id":"MiniMax-M3"}]}`))}, nil
		})}
		form := url.Values{"csrf": {"csrf"}, "provider": {"minimax"}, "kind": {"text"}}
		if item.override != "" {
			form.Set("minimax_region", item.override)
		}
		w := httptest.NewRecorder()
		a.aiModels(w, postForm("/admin/ai/models", form))
		if w.Code != item.status || (item.status == 400 && called) || (item.status == 200 && !called) || strings.Contains(w.Body.String(), "regional-secret") {
			t.Fatal("invalid region or leaked key", w.Code)
		}
		saved, _ := aiconfig.Load(a.aiPath)
		if saved.MiniMaxRegion != "global" {
			t.Fatal("discovery must not save region")
		}
	}
}
