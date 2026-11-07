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
