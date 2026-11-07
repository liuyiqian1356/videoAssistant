package api

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"io"
	"license-mvp/server/internal/aiconfig"
	"license-mvp/server/internal/store"
	"net/http"
	"strings"
	"time"
)

var aiSlots = make(chan struct{}, 4)
var aiHTTP = &http.Client{Timeout: 150 * time.Second, CheckRedirect: func(r *http.Request, via []*http.Request) error { return http.ErrUseLastResponse }}

type aiRequest struct {
	Token     string   `json:"token"`
	MachineID string   `json:"machine_id"`
	Kind      string   `json:"kind"`
	System    string   `json:"system"`
	Prompt    string   `json:"prompt"`
	Images    []string `json:"images,omitempty"`
}

func (s *Server) aiAuth(w http.ResponseWriter, r *http.Request) (aiRequest, string, bool) {
	w.Header().Set("Cache-Control", "no-store")
	var q aiRequest
	if r.Method != http.MethodPost {
		writeJSON(w, 405, map[string]string{"message": "仅支持 POST"})
		return q, "", false
	}
	r.Body = http.MaxBytesReader(w, r.Body, 8<<20)
	if json.NewDecoder(r.Body).Decode(&q) != nil {
		writeJSON(w, 400, map[string]string{"message": "参数格式错误"})
		return q, "", false
	}
	claims, err := s.Signer.Verify(q.Token)
	if err != nil || !machineIDRe.MatchString(q.MachineID) || claims.MachineID != q.MachineID {
		writeJSON(w, 401, map[string]string{"message": "请先激活软件"})
		return q, "", false
	}
	c, err := s.Store.Lookup(claims.Card)
	if err != nil || c.Status != store.StatusActive || c.MachineID != q.MachineID || (c.ExpiresAt != nil && !time.Now().Before(*c.ExpiresAt)) {
		writeJSON(w, 403, map[string]string{"message": "授权已失效，请检查卡密状态"})
		return q, "", false
	}
	return q, claims.Card, true
}
func (s *Server) AIConfig(w http.ResponseWriter, r *http.Request) {
	_, _, ok := s.aiAuth(w, r)
	if !ok {
		return
	}
	c, err := aiconfig.Load(s.AIConfigPath)
	if err != nil {
		writeJSON(w, 503, map[string]string{"message": "AI 配置读取失败"})
		return
	}
	writeJSON(w, 200, map[string]any{"text": aiconfig.Public(c.Text), "image": aiconfig.Public(c.Image), "vision": aiconfig.Public(c.Vision)})
}
func (s *Server) AIGenerate(w http.ResponseWriter, r *http.Request) {
	q, card, ok := s.aiAuth(w, r)
	if !ok {
		return
	}
	if q.Kind != "text" && q.Kind != "image" && q.Kind != "vision" || strings.TrimSpace(q.Prompt) == "" || len(q.Prompt) > 12000 || len(q.System) > 8000 {
		writeJSON(w, 400, map[string]string{"message": "生成参数不正确"})
		return
	}
	if len(q.Images) > 8 || (q.Kind == "vision" && len(q.Images) == 0) {
		writeJSON(w, 400, map[string]string{"message": "视觉分析需要 1–8 张关键帧"})
		return
	}
	for _, image := range q.Images {
		const prefix = "data:image/jpeg;base64,"
		if !strings.HasPrefix(image, prefix) || len(image) > 1<<20 {
			writeJSON(w, 400, map[string]string{"message": "图片格式或大小不正确"})
			return
		}
		if _, err := base64.StdEncoding.DecodeString(strings.TrimPrefix(image, prefix)); err != nil {
			writeJSON(w, 400, map[string]string{"message": "图片编码不正确"})
			return
		}
	}
	if !s.allow("ai:"+card, 36, time.Minute) {
		writeJSON(w, 429, map[string]string{"message": "AI 请求过于频繁，请稍后再试"})
		return
	}
	select {
	case aiSlots <- struct{}{}:
		defer func() { <-aiSlots }()
	default:
		writeJSON(w, 429, map[string]string{"message": "AI 服务繁忙，请稍后再试"})
		return
	}
	c, err := aiconfig.Load(s.AIConfigPath)
	if err != nil {
		writeJSON(w, 503, map[string]string{"message": "AI 配置读取失败"})
		return
	}
	m := c.Text
	if q.Kind == "image" {
		m = c.Image
	}
	if q.Kind == "vision" {
		m = c.Vision
	}
	if !m.Enabled || m.APIKey == "" || m.Model == "" {
		writeJSON(w, 503, map[string]string{"message": "后台尚未启用该内置模型，请配置个人 API Key 或联系管理员"})
		return
	}
	if err = aiconfig.Validate(c); err != nil {
		writeJSON(w, 503, map[string]string{"message": "后台模型配置不正确"})
		return
	}
	endpoint := "https://ark.cn-beijing.volces.com/api/v3"
	if m.Provider == "deepseek" {
		endpoint = "https://api.deepseek.com"
	}
	var body map[string]any
	if q.Kind != "image" {
		endpoint += "/chat/completions"
		body = map[string]any{"model": m.Model, "messages": []map[string]string{{"role": "system", "content": q.System}, {"role": "user", "content": q.Prompt}}, "stream": false, "max_tokens": 4096}
		if q.Kind == "vision" {
			content := []map[string]any{{"type": "text", "text": q.Prompt}}
			for _, image := range q.Images {
				content = append(content, map[string]any{"type": "image_url", "image_url": map[string]string{"url": image}})
			}
			body["messages"] = []map[string]any{{"role": "system", "content": q.System}, {"role": "user", "content": content}}
			body["thinking"] = map[string]string{"type": "disabled"}
		}
		if m.Provider == "deepseek" {
			body["thinking"] = map[string]string{"type": "disabled"}
		}
	} else {
		endpoint += "/images/generations"
		body = map[string]any{"model": m.Model, "prompt": q.Prompt, "size": imageSize(m.Size), "response_format": "b64_json", "stream": false}
	}
	b, _ := json.Marshal(body)
	req, err := http.NewRequestWithContext(r.Context(), http.MethodPost, endpoint, bytes.NewReader(b))
	if err != nil {
		writeJSON(w, 500, map[string]string{"message": "生成请求失败"})
		return
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Authorization", "Bearer "+m.APIKey)
	response, err := aiHTTP.Do(req)
	if err != nil {
		writeJSON(w, 502, map[string]string{"message": "连接 AI 服务失败或超时"})
		return
	}
	defer response.Body.Close()
	if response.StatusCode != 200 {
		writeJSON(w, 502, map[string]string{"message": "AI 服务拒绝请求，请联系管理员检查模型、密钥、额度和模型权限"})
		return
	}
	raw, err := io.ReadAll(io.LimitReader(response.Body, (24<<20)+1))
	if err != nil || len(raw) > 24<<20 {
		writeJSON(w, 502, map[string]string{"message": "AI 返回内容过大或读取失败"})
		return
	}
	var payload struct {
		Choices []struct {
			Message struct {
				Content string `json:"content"`
			} `json:"message"`
		} `json:"choices"`
		Data []struct {
			Image string `json:"b64_json"`
		} `json:"data"`
	}
	if json.Unmarshal(raw, &payload) != nil {
		writeJSON(w, 502, map[string]string{"message": "AI 返回格式异常"})
		return
	}
	if q.Kind != "image" && len(payload.Choices) > 0 && payload.Choices[0].Message.Content != "" {
		writeJSON(w, 200, map[string]string{"text": payload.Choices[0].Message.Content})
		return
	}
	if q.Kind == "image" && len(payload.Data) > 0 && payload.Data[0].Image != "" {
		writeJSON(w, 200, map[string]string{"b64_json": payload.Data[0].Image})
		return
	}
	writeJSON(w, 502, map[string]string{"message": "AI 未返回有效结果"})
}

func imageSize(s string) string {
	if s == "" {
		return "2048x2048"
	}
	return s
}
