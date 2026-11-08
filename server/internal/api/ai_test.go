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
	codes, err := st.Generate(store.PlanLifetime, 1, "AI test", func() string { return "TEST-AI-CARD-1234" }, true)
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

func TestVisionProxyIncludesFramesAndKeepsKeysOnServer(t *testing.T) {
	s, token, machine := aiFixture(t)
	cfg, err := aiconfig.Load(s.AIConfigPath)
	if err != nil {
		t.Fatal(err)
	}
	cfg.Vision = aiconfig.Model{Enabled: true, Provider: "volcengine", Model: "test-vision", APIKey: "vision-secret"}
	if err := aiconfig.Save(s.AIConfigPath, cfg); err != nil {
		t.Fatal(err)
	}
	old := aiHTTP
	defer func() { aiHTTP = old }()
	called := false
	aiHTTP = &http.Client{Transport: roundTripFunc(func(r *http.Request) (*http.Response, error) {
		called = true
		var body struct {
			Model    string `json:"model"`
			Messages []struct {
				Content any `json:"content"`
			} `json:"messages"`
		}
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Fatal(err)
		}
		content, ok := body.Messages[1].Content.([]any)
		if !ok || len(content) != 2 || body.Model != "test-vision" || r.Header.Get("Authorization") != "Bearer vision-secret" {
			t.Fatal("missing vision frames or wrong upstream")
		}
		return &http.Response{StatusCode: 200, Header: make(http.Header), Body: io.NopCloser(strings.NewReader(`{"choices":[{"message":{"content":"角色与场景描述"}}]}`))}, nil
	})}
	images := []string{"data:image/jpeg;base64,aW1hZ2U="}
	for _, input := range []struct {
		images []string
		want   int
	}{
		{nil, 400}, {[]string{"https://example.com/frame.jpg"}, 400}, {images, 200},
	} {
		raw, _ := json.Marshal(aiRequest{Token: token, MachineID: machine, Kind: "vision", Prompt: "分析画面", Images: input.images})
		w := httptest.NewRecorder()
		s.AIGenerate(w, httptest.NewRequest("POST", "/api/ai/generate", strings.NewReader(string(raw))))
		if w.Code != input.want || strings.Contains(w.Body.String(), "vision-secret") {
			t.Fatalf("%d %s", w.Code, w.Body.String())
		}
	}
	if !called {
		t.Fatal("vision request not sent")
	}
}

func TestProviderImageProtocols(t *testing.T) {
	for _, provider := range []string{"openai", "minimax", "volcengine"} {
		t.Run(provider, func(t *testing.T) {
			s, token, machine := aiFixture(t)
			config, _ := aiconfig.Load(s.AIConfigPath)
			config.Image.Provider = provider
			if provider == "openai" {
				config.Image.Model = "gpt-image-1.5"
			} else if provider == "minimax" {
				config.Image.Model = "image-01"
			}
			if err := aiconfig.Save(s.AIConfigPath, config); err != nil {
				t.Fatal(err)
			}
			old := aiHTTP
			defer func() { aiHTTP = old }()
			aiHTTP = &http.Client{Transport: roundTripFunc(func(r *http.Request) (*http.Response, error) {
				if r.Method == "GET" {
					if r.Header.Get("Authorization") != "" {
						t.Fatal("download leaked API key")
					}
					return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader("image-bytes"))}, nil
				}
				var body map[string]any
				if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
					t.Fatal(err)
				}
				result := `{"data":[{"b64_json":"aW1hZ2U="}]}`
				switch provider {
				case "openai":
					if r.URL.Host != "api.openai.com" || body["response_format"] != nil || body["size"] != "1024x1536" {
						t.Fatal(r.URL, body)
					}
				case "minimax":
					if r.URL.Path != "/v1/image_generation" || body["response_format"] != "base64" || body["aspect_ratio"] != "3:4" {
						t.Fatal(r.URL, body)
					}
					result = `{"data":{"image_base64":["aW1hZ2U="]},"base_resp":{"status_code":0}}`
				case "volcengine":
					if body["response_format"] != "url" {
						t.Fatal(body)
					}
					result = `{"data":[{"url":"https://example.tos-cn-beijing.volces.com/image.png"}]}`
				}
				return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(result))}, nil
			})}
			w := aiCall(s, token, machine, "image", false)
			if w.Code != 200 || !strings.Contains(w.Body.String(), "b64_json") || strings.Contains(w.Body.String(), "secret-image") {
				t.Fatal(w.Code, w.Body.String())
			}
		})
	}
}

func TestUpstreamErrorMasksKey(t *testing.T) {
	m := aiconfig.Model{Provider: "openai", Model: "gpt-image", APIKey: "secret-image"}
	response := &http.Response{StatusCode: 403, Body: io.NopCloser(strings.NewReader(`{"error":{"message":"invalid secret-image"}}`))}
	detail := upstreamError(response, m)
	if strings.Contains(detail, "secret-image") || !strings.Contains(detail, "403") {
		t.Fatal(detail)
	}
}

func TestBuiltinAIPermissionIsCheckedLiveForAllCapabilities(t *testing.T) {
	s, token, machine := aiFixture(t)
	claims, _ := s.Signer.Verify(token)
	if w := aiCall(s, token, machine, "text", true); w.Code != 200 {
		t.Fatal(w.Code)
	}
	if err := s.Store.SetBuiltinAI(claims.Card, false); err != nil {
		t.Fatal(err)
	}
	for _, kind := range []string{"text", "image", "vision"} {
		for _, config := range []bool{true, false} {
			w := aiCall(s, token, machine, kind, config)
			if w.Code != 403 || !strings.Contains(w.Body.String(), "builtin_ai_not_allowed") {
				t.Fatalf("%s config=%v: %d %s", kind, config, w.Code, w.Body.String())
			}
		}
	}
	if err := s.Store.SetBuiltinAI(claims.Card, true); err != nil {
		t.Fatal(err)
	}
	if w := aiCall(s, token, machine, "text", true); w.Code != 200 {
		t.Fatal("same activation token must work after permission restored", w.Code)
	}
}

func TestMiniMaxRegionRoutesEveryCapability(t *testing.T) {
	for _, region := range []string{"", "cn", "global"} {
		for _, kind := range []string{"text", "image", "vision"} {
			t.Run(region+"/"+kind, func(t *testing.T) {
				s, token, machine := aiFixture(t)
				c, _ := aiconfig.Load(s.AIConfigPath)
				c.MiniMaxRegion = region
				c.ProviderKeys = map[string]string{"minimax": "regional-secret"}
				c.Text = aiconfig.Model{Enabled: true, Provider: "minimax", Model: "MiniMax-M3"}
				c.Image = aiconfig.Model{Enabled: true, Provider: "minimax", Model: "image-01"}
				c.Vision = aiconfig.Model{Enabled: true, Provider: "minimax", Model: "MiniMax-M3"}
				if err := aiconfig.Save(s.AIConfigPath, c); err != nil {
					t.Fatal(err)
				}
				old := aiHTTP
				defer func() { aiHTTP = old }()
				called := false
				aiHTTP = &http.Client{Transport: roundTripFunc(func(r *http.Request) (*http.Response, error) {
					called = true
					host := "api.minimax.cn"
					path := "/v1/chat/completions"
					if region == "global" {
						host = "api.minimax.io"
					}
					if kind == "image" {
						path = "/v1/image_generation"
					}
					if r.URL.Host != host || r.URL.Path != path || r.Header.Get("Authorization") != "Bearer regional-secret" {
						t.Fatal("wrong regional upstream", r.URL)
					}
					result := `{"choices":[{"message":{"content":"OK"}}]}`
					if kind == "image" {
						result = `{"data":{"image_base64":["aW1hZ2U="]},"base_resp":{"status_code":0}}`
					}
					return &http.Response{StatusCode: 200, Header: make(http.Header), Body: io.NopCloser(strings.NewReader(result))}, nil
				})}
				q := aiRequest{Token: token, MachineID: machine, Kind: kind, Prompt: "test"}
				if kind == "vision" {
					q.Images = []string{"data:image/jpeg;base64,aW1hZ2U="}
				}
				raw, _ := json.Marshal(q)
				w := httptest.NewRecorder()
				s.AIGenerate(w, httptest.NewRequest("POST", "/api/ai/generate", strings.NewReader(string(raw))))
				if w.Code != 200 || !called || strings.Contains(w.Body.String(), "regional-secret") {
					t.Fatal(w.Code, w.Body.String())
				}
			})
		}
	}
}
