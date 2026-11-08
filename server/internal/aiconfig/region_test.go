package aiconfig

import (
	"path/filepath"
	"testing"
)

func TestMiniMaxRegionCompatibilityAndPersistence(t *testing.T) {
	for _, item := range []struct{ region, host string }{{"", "https://api.minimax.cn/v1"}, {"cn", "https://api.minimax.cn/v1"}, {"global", "https://api.minimax.io/v1"}} {
		c := Config{MiniMaxRegion: item.region, Text: Model{Provider: "deepseek"}, Image: Model{Provider: "volcengine"}, Vision: Model{Provider: "volcengine"}, ProviderKeys: map[string]string{"minimax": "test-secret"}}
		path := filepath.Join(t.TempDir(), "ai.json")
		if err := Save(path, c); err != nil {
			t.Fatal(err)
		}
		loaded, err := Load(path)
		if err != nil {
			t.Fatal(err)
		}
		if loaded.MiniMaxBaseURL() != item.host || loaded.ProviderKeys["minimax"] != "test-secret" {
			t.Fatal("region or credential not preserved")
		}
	}
	c := Config{MiniMaxRegion: "https://untrusted.example"}
	if Validate(c) == nil {
		t.Fatal("arbitrary endpoint accepted")
	}
}
