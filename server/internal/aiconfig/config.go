// Package aiconfig stores administrator-managed AI credentials on the server only.
package aiconfig

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"
)

type Model struct {
	Size     string `json:"size,omitempty"`
	Enabled  bool   `json:"enabled"`
	Provider string `json:"provider"`
	Model    string `json:"model"`
	APIKey   string `json:"api_key,omitempty"`
}
type Config struct {
	MiniMaxRegion  string                       `json:"minimax_region,omitempty"`
	Text           Model                        `json:"text"`
	Image          Model                        `json:"image"`
	Vision         Model                        `json:"vision"`
	ProviderKeys   map[string]string            `json:"provider_keys,omitempty"`
	ProviderModels map[string]map[string]string `json:"provider_models,omitempty"`
}

// A capability-specific credential takes precedence over the provider's shared key.
func Resolve(c Config, m Model) Model {
	if m.APIKey == "" {
		m.APIKey = c.ProviderKeys[m.Provider]
	}
	return m
}

func Path(db string) string { return filepath.Join(filepath.Dir(db), "ai-models.json") }
func Load(path string) (Config, error) {
	var c Config
	b, err := os.ReadFile(path)
	if os.IsNotExist(err) {
		return Config{Text: Model{Provider: "deepseek"}, Image: Model{Provider: "volcengine"}, Vision: Model{Provider: "volcengine"}}, nil
	}
	if err != nil {
		return c, err
	}
	err = json.Unmarshal(b, &c)
	if c.Vision.Provider == "" {
		c.Vision.Provider = "volcengine"
	}
	return c, err
}
func Validate(c Config) error {
	if c.MiniMaxRegion != "" && c.MiniMaxRegion != "cn" && c.MiniMaxRegion != "global" {
		return errors.New("MiniMax 接口区域请选择国内站或国际站")
	}
	for provider, models := range c.ProviderModels {
		if provider != "openai" && provider != "minimax" && provider != "deepseek" && provider != "volcengine" {
			return errors.New("不支持的模型服务商")
		}
		for kind, model := range models {
			if kind != "text" && kind != "image" && kind != "vision" || len(model) > 200 {
				return errors.New("服务商模型配置格式错误")
			}
		}
	}
	for provider, key := range c.ProviderKeys {
		if provider != "openai" && provider != "minimax" && provider != "deepseek" && provider != "volcengine" {
			return errors.New("不支持的服务商 Key")
		}
		if len(key) > 4096 || strings.ContainsAny(key, "\r\n") {
			return errors.New("服务商 Key 格式错误")
		}
	}
	for i, m := range []Model{c.Text, c.Image, c.Vision} {
		m = Resolve(c, m)
		if i == 2 && !m.Enabled && m.Provider == "" {
			continue
		}
		if i == 2 && m.Provider != "volcengine" && m.Provider != "openai" && m.Provider != "minimax" {
			return errors.New("内置视觉模型支持火山方舟、OpenAI 和 MiniMax M3")
		}
		if m.Provider != "deepseek" && m.Provider != "volcengine" && m.Provider != "openai" && m.Provider != "minimax" {
			return errors.New("请选择支持的服务商")
		}
		if i == 1 && m.Size != "" && m.Size != "1024x1024" && m.Size != "2048x2048" && m.Size != "2K" && m.Size != "4K" && m.Size != "1024x1536" && m.Size != "1536x1024" && m.Size != "auto" {
			return errors.New("图片尺寸请选择 1024x1024、2048x2048、2K 或 4K")
		}
		if i == 1 && m.Provider != "volcengine" && m.Provider != "openai" && m.Provider != "minimax" {
			return errors.New("图片模型支持火山引擎、OpenAI 和 MiniMax")
		}
		if i == 1 {
			name := strings.ToLower(m.Model)
			if strings.HasPrefix(name, "gpt-") && !strings.HasPrefix(name, "gpt-image") || strings.HasPrefix(name, "doubao-seed-") || strings.HasPrefix(name, "minimax-") && name != "minimax-h3-image" || strings.HasPrefix(name, "deepseek") {
				return errors.New("海报请选择图片模型，不能使用文字或视觉模型")
			}
		}
		if len(m.Model) > 200 || len(m.APIKey) > 4096 || strings.ContainsAny(m.APIKey, "\r\n") {
			return errors.New("模型或密钥格式错误")
		}
		if m.Enabled && (strings.TrimSpace(m.Model) == "" || strings.TrimSpace(m.APIKey) == "") {
			return errors.New("启用时必须填写模型 ID 和 API Key")
		}
	}
	return nil
}
func Save(path string, c Config) error {
	if err := Validate(c); err != nil {
		return err
	}
	b, err := json.MarshalIndent(c, "", "  ")
	if err != nil {
		return err
	}
	if err = os.MkdirAll(filepath.Dir(path), 0700); err != nil {
		return err
	}
	f, err := os.CreateTemp(filepath.Dir(path), ".ai-models-*")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	if err = f.Chmod(0600); err == nil {
		_, err = f.Write(b)
	}
	if err == nil {
		err = f.Sync()
	}
	closeErr := f.Close()
	if err == nil {
		err = closeErr
	}
	if err != nil {
		return err
	}
	return os.Rename(f.Name(), path)
}
func Public(m Model) map[string]any {
	return map[string]any{"enabled": m.Enabled && m.Model != "" && m.APIKey != "", "provider": m.Provider, "model": m.Model}
}

// Legacy configurations keep their original mainland endpoint.
func (c Config) EffectiveMiniMaxRegion() string {
	if c.MiniMaxRegion == "" {
		return "cn"
	}
	return c.MiniMaxRegion
}
func (c Config) MiniMaxBaseURL() string {
	if c.MiniMaxRegion == "global" {
		return "https://api.minimax.io/v1"
	}
	return "https://api.minimax.cn/v1"
}
