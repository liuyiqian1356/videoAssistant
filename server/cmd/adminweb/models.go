package main

import (
	"encoding/json"
	"io"
	"license-mvp/server/internal/aiconfig"
	"net/http"
	"strings"
	"time"
)

// Only IDs and modality metadata are returned. Provider credentials stay on the server.
var modelHTTP = &http.Client{Timeout: 12 * time.Second, CheckRedirect: func(r *http.Request, via []*http.Request) error { return http.ErrUseLastResponse }}
var catalogBytes, _ = assets.ReadFile("model-catalog.json")
var modelCatalog = func() map[string]map[string][]string {
	var data map[string]map[string][]string
	_ = json.Unmarshal(catalogBytes, &data)
	return data
}()

func (a *app) aiModels(w http.ResponseWriter, r *http.Request) {
	if !a.checkPost(w, r) {
		return
	}
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	provider, kind := r.FormValue("provider"), r.FormValue("kind")
	bases := map[string]string{"deepseek": "https://api.deepseek.com", "volcengine": "https://ark.cn-beijing.volces.com/api/v3", "openai": "https://api.openai.com/v1", "minimax": "https://api.minimax.cn/v1"}
	base, ok := bases[provider]
	if !ok || kind != "text" && kind != "image" && kind != "vision" {
		http.Error(w, "不支持的模型用途", 400)
		return
	}
	ids := append([]string{}, modelCatalog[provider][kind]...)
	result := map[string]any{"models": ids, "source": "builtin", "updated": "2026-11-08", "message": "内置候选列表不代表账号已开通，请刷新核实权限"}
	c, err := aiconfig.Load(a.aiPath)
	if err != nil {
		http.Error(w, "无法读取 AI 配置", 500)
		return
	}
	if provider == "minimax" {
		region := c.EffectiveMiniMaxRegion()
		if r.PostForm.Has("minimax_region") {
			region = strings.TrimSpace(r.PostForm.Get("minimax_region"))
		}
		if region != "cn" && region != "global" {
			http.Error(w, "MiniMax 接口区域无效", 400)
			return
		}
		regionConfig := c
		regionConfig.MiniMaxRegion = region
		base = regionConfig.MiniMaxBaseURL()
	}
	key := strings.TrimSpace(r.FormValue("key"))
	if key == "" {
		m := c.Text
		if kind == "image" {
			m = c.Image
		}
		if kind == "vision" {
			m = c.Vision
		}
		if m.Provider == provider {
			key = m.APIKey
		}
		if key == "" {
			key = c.ProviderKeys[provider]
		}
		if key == "" {
			legacy := map[string]bool{}
			for _, candidate := range []aiconfig.Model{c.Text, c.Image, c.Vision} {
				if candidate.Provider == provider && candidate.APIKey != "" {
					legacy[candidate.APIKey] = true
				}
			}
			if len(legacy) == 1 {
				for saved := range legacy {
					key = saved
				}
			}
		}
	}
	if len(key) > 4096 || strings.ContainsAny(key, "\r\n") {
		http.Error(w, "Key 格式错误", 400)
		return
	}
	if key != "" {
		req, _ := http.NewRequestWithContext(r.Context(), http.MethodGet, base+"/models", nil)
		req.Header.Set("Authorization", "Bearer "+key)
		response, err := modelHTTP.Do(req)
		if err == nil {
			defer response.Body.Close()
			raw, readErr := io.ReadAll(io.LimitReader(response.Body, (4<<20)+1))
			var payload struct {
				Data []map[string]any `json:"data"`
			}
			if response.StatusCode == 200 && readErr == nil && len(raw) <= 4<<20 && json.Unmarshal(raw, &payload) == nil && payload.Data != nil {
				visible := []string{}
				for _, item := range payload.Data {
					id, _ := item["id"].(string)
					if id != "" && matchesKind(item, id, provider, kind) {
						visible = append(visible, id)
					}
				}
				result["models"] = visible
				result["source"] = "account"
				result["message"] = "已获取账号可见模型；生成权限和余额请用实际请求确认"
			} else {
				result["message"] = "模型列表接口未返回有效列表，暂用内置候选；请检查 Key 和列表权限"
			}
		} else {
			result["message"] = "获取模型列表超时或网络异常，暂用内置候选"
		}
	}
	_ = json.NewEncoder(w).Encode(result)
}

func matchesKind(item map[string]any, id, provider, kind string) bool {
	meta := item
	if modalities, ok := item["modalities"].(map[string]any); ok {
		meta = modalities
	}
	has := func(key, want string) bool {
		values, _ := meta[key].([]any)
		for _, v := range values {
			if v == want {
				return true
			}
		}
		return false
	}
	if _, ok := meta["output_modalities"].([]any); ok {
		if kind == "image" {
			return has("output_modalities", "image")
		}
		if kind == "vision" {
			return has("input_modalities", "image") && has("output_modalities", "text")
		}
		return has("output_modalities", "text")
	}
	for _, known := range modelCatalog[provider][kind] {
		if known == id {
			return true
		}
	}
	name := strings.ToLower(id)
	image := strings.Contains(name, "seedream") || strings.Contains(name, "gpt-image") || strings.Contains(name, "dall-e") || strings.Contains(name, "image-01") || strings.Contains(name, "chatgpt-image")
	if kind == "image" {
		return image
	}
	for _, excluded := range []string{"embedding", "audio", "tts", "transcribe", "realtime", "moderation", "seedance", "sora", "whisper"} {
		if strings.Contains(name, excluded) {
			return false
		}
	}
	if image {
		return false
	}
	if kind == "text" {
		return true
	}
	for _, vision := range []string{"vision", "-vl", "gpt-4o", "gpt-4.1", "gpt-5", "gpt-6", "seed-1.6", "seed-2", "minimax-m3"} {
		if strings.Contains(name, vision) {
			return true
		}
	}
	return false
}
