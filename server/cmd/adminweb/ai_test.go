package main

import (
	"license-mvp/server/internal/aiconfig"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestAIConfigForm(t *testing.T) {
	a := &app{csrf: "csrf", aiPath: filepath.Join(t.TempDir(), "ai.json")}
	form := url.Values{"csrf": {"csrf"}, "text_enabled": {"on"}, "text_provider": {"deepseek"}, "text_model": {"test"}, "text_key": {"private-key"}, "image_provider": {"volcengine"}}
	w := httptest.NewRecorder()
	a.ai(w, postForm("/admin/ai", form))
	if w.Code != 200 || strings.Contains(w.Body.String(), "private-key") || !strings.Contains(w.Body.String(), "已保存 Key") {
		t.Fatal(w.Code, w.Body.String())
	}
	form.Set("text_key", "")
	form.Set("text_model", "changed")
	w = httptest.NewRecorder()
	a.ai(w, postForm("/admin/ai", form))
	c, err := aiconfig.Load(a.aiPath)
	if err != nil || c.Text.APIKey != "private-key" || c.Text.Model != "changed" {
		t.Fatal(c.Text.Model, err)
	}
	stat, _ := os.Stat(a.aiPath)
	if stat.Mode().Perm() != 0600 {
		t.Fatal(stat.Mode())
	}
	form.Del("csrf")
	w = httptest.NewRecorder()
	a.ai(w, postForm("/admin/ai", form))
	if w.Code != 403 {
		t.Fatal(w.Code)
	}
	form.Set("csrf", "csrf")
	form.Set("text_clear_key", "on")
	form.Del("text_enabled")
	w = httptest.NewRecorder()
	a.ai(w, postForm("/admin/ai", form))
	c, _ = aiconfig.Load(a.aiPath)
	if w.Code != 200 || c.Text.APIKey != "" || c.Text.Enabled {
		t.Fatal("key not cleared")
	}
}

func TestSharedProviderKeysRemainServerSide(t *testing.T) {
	a := &app{csrf: "csrf", aiPath: filepath.Join(t.TempDir(), "ai.json")}
	form := url.Values{"csrf": {"csrf"}, "text_provider": {"deepseek"}, "image_provider": {"openai"}, "image_enabled": {"on"}, "image_model": {"gpt-image-1.5"}, "vision_provider": {"volcengine"}, "openai_shared_key": {"secret-gpt-shared"}, "minimax_shared_key": {"secret-minimax-shared"}}
	w := httptest.NewRecorder()
	a.ai(w, postForm("/admin/ai", form))
	if w.Code != 200 || strings.Contains(w.Body.String(), "secret-gpt-shared") || strings.Contains(w.Body.String(), "secret-minimax-shared") {
		t.Fatal(w.Code, "shared key leaked or save failed")
	}
	c, err := aiconfig.Load(a.aiPath)
	if err != nil || aiconfig.Resolve(c, c.Image).APIKey != "secret-gpt-shared" || c.ProviderKeys["minimax"] != "secret-minimax-shared" {
		t.Fatal("shared keys not retained", err)
	}
	form.Set("openai_shared_key", "")
	form.Set("minimax_shared_key", "")
	w = httptest.NewRecorder()
	a.ai(w, postForm("/admin/ai", form))
	c, _ = aiconfig.Load(a.aiPath)
	if w.Code != 200 || c.ProviderKeys["openai"] != "secret-gpt-shared" {
		t.Fatal("blank input should keep key")
	}
}

func TestProviderLayoutDefaultsAndSavedProfiles(t *testing.T) {
	a := &app{csrf: "csrf", aiPath: filepath.Join(t.TempDir(), "ai.json")}
	form := url.Values{"csrf": {"csrf"}, "layout_version": {"2"}, "text_provider": {"openai"}, "text_enabled": {"on"}, "image_provider": {"volcengine"}, "vision_provider": {"volcengine"}, "openai_shared_key": {"private-gpt"}}
	w := httptest.NewRecorder()
	a.ai(w, postForm("/admin/ai", form))
	if w.Code != 200 {
		t.Fatal(w.Code, w.Body.String())
	}
	c, _ := aiconfig.Load(a.aiPath)
	if c.Text.Model != modelCatalog["openai"]["text"][0] || c.Image.Model != modelCatalog["volcengine"]["image"][0] || c.Vision.Model != modelCatalog["volcengine"]["vision"][0] {
		t.Fatal("missing defaults")
	}
	if strings.Contains(w.Body.String(), "private-gpt") {
		t.Fatal("key leaked")
	}
	form.Set("openai_shared_key", "")
	form.Set("openai_text_model", "saved-custom-gpt")
	form.Set("text_provider", "minimax")
	form.Set("minimax_shared_key", "private-mini")
	w = httptest.NewRecorder()
	a.ai(w, postForm("/admin/ai", form))
	c, _ = aiconfig.Load(a.aiPath)
	if w.Code != 200 || c.Text.Provider != "minimax" || c.Text.Model != modelCatalog["minimax"]["text"][0] || c.ProviderModels["openai"]["text"] != "saved-custom-gpt" {
		t.Fatal("provider choices were not retained")
	}
	form.Set("minimax_shared_key", "")
	form.Set("text_provider", "openai")
	w = httptest.NewRecorder()
	a.ai(w, postForm("/admin/ai", form))
	c, _ = aiconfig.Load(a.aiPath)
	if w.Code != 200 || c.Text.Model != "saved-custom-gpt" || aiconfig.Resolve(c, c.Text).APIKey != "private-gpt" {
		t.Fatal("switching back lost model or key")
	}
}

func TestProviderLayoutPreservesLegacyKey(t *testing.T) {
	a := &app{csrf: "csrf", aiPath: filepath.Join(t.TempDir(), "ai.json")}
	old := aiconfig.Config{Text: aiconfig.Model{Provider: "deepseek", Model: "custom-legacy", APIKey: "private-legacy", Enabled: true}, Image: aiconfig.Model{Provider: "volcengine"}, Vision: aiconfig.Model{Provider: "volcengine"}}
	if err := aiconfig.Save(a.aiPath, old); err != nil {
		t.Fatal(err)
	}
	form := url.Values{"csrf": {"csrf"}, "layout_version": {"2"}, "text_provider": {"deepseek"}, "text_enabled": {"on"}, "deepseek_text_model": {"custom-legacy"}, "image_provider": {"volcengine"}, "vision_provider": {"volcengine"}}
	w := httptest.NewRecorder()
	a.ai(w, postForm("/admin/ai", form))
	c, _ := aiconfig.Load(a.aiPath)
	if w.Code != 200 || aiconfig.Resolve(c, c.Text).APIKey != "private-legacy" || c.Text.Model != "custom-legacy" {
		t.Fatal("legacy key/model changed")
	}
	form.Del("text_enabled")
	form.Set("deepseek_clear_shared_key", "on")
	w = httptest.NewRecorder()
	a.ai(w, postForm("/admin/ai", form))
	c, _ = aiconfig.Load(a.aiPath)
	if w.Code != 200 || aiconfig.Resolve(c, c.Text).APIKey != "" {
		t.Fatal("provider key not cleared")
	}
}

func TestMiniMaxRegionFormPreservesCredentialsAndLegacyPosts(t *testing.T) {
	a := &app{csrf: "csrf", aiPath: filepath.Join(t.TempDir(), "ai.json")}
	initial := aiconfig.Config{Text: aiconfig.Model{Provider: "deepseek"}, Image: aiconfig.Model{Provider: "volcengine"}, Vision: aiconfig.Model{Provider: "volcengine"}, ProviderKeys: map[string]string{"minimax": "private-regional-key"}}
	if err := aiconfig.Save(a.aiPath, initial); err != nil {
		t.Fatal(err)
	}
	form := url.Values{"csrf": {"csrf"}, "layout_version": {"2"}, "text_provider": {"deepseek"}, "image_provider": {"volcengine"}, "vision_provider": {"volcengine"}, "minimax_region": {"global"}}
	w := httptest.NewRecorder()
	a.ai(w, postForm("/admin/ai", form))
	c, _ := aiconfig.Load(a.aiPath)
	if w.Code != 200 || c.MiniMaxRegion != "global" || c.ProviderKeys["minimax"] != "private-regional-key" || strings.Contains(w.Body.String(), "private-regional-key") {
		t.Fatal("save lost region/key or leaked key")
	}
	if !strings.Contains(w.Body.String(), `value="global" selected`) {
		t.Fatal("region dropdown did not retain selection")
	}
	form.Del("minimax_region")
	w = httptest.NewRecorder()
	a.ai(w, postForm("/admin/ai", form))
	c, _ = aiconfig.Load(a.aiPath)
	if w.Code != 200 || c.MiniMaxRegion != "global" {
		t.Fatal("legacy post reset region")
	}
	form.Set("minimax_region", "https://evil.example")
	w = httptest.NewRecorder()
	a.ai(w, postForm("/admin/ai", form))
	c, _ = aiconfig.Load(a.aiPath)
	if w.Code != 400 || c.MiniMaxRegion != "global" || c.ProviderKeys["minimax"] != "private-regional-key" {
		t.Fatal("invalid region overwrote config")
	}
}
