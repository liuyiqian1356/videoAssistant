package api

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"io"
	"license-mvp/server/internal/aiconfig"
	"license-mvp/server/internal/store"
	"net/http"
	"net/url"
	"strings"
	"time"
)

var aiSlots = make(chan struct{}, 4)
var aiHTTP = &http.Client{Timeout: 330 * time.Second, CheckRedirect: func(r *http.Request, via []*http.Request) error { return http.ErrUseLastResponse }}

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
	r.Body = http.MaxBytesReader(w, r.Body, 10<<20)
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
	if !c.CanUseBuiltinAI() {
		writeJSON(w, 403, map[string]string{"code": "builtin_ai_not_allowed", "message": "当前卡密未开通内置 AI，请配置个人 API Key 或联系管理员开通"})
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
	writeJSON(w, 200, map[string]any{"builtin_ai_allowed": true, "text": aiconfig.Public(aiconfig.Resolve(c, c.Text)), "image": aiconfig.Public(aiconfig.Resolve(c, c.Image)), "vision": aiconfig.Public(aiconfig.Resolve(c, c.Vision))})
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
	if len(q.Images) > 8 || (q.Kind == "vision" && len(q.Images) == 0) || (q.Kind == "image" && len(q.Images) > 1) {
		writeJSON(w, 400, map[string]string{"message": "视觉分析需要 1–8 张关键帧；参考图编辑仅支持 1 张封面"})
		return
	}
	for _, image := range q.Images {
		const prefix = "data:image/jpeg;base64,"
		if !strings.HasPrefix(image, prefix) || len(image) > 8<<20 {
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
	m = aiconfig.Resolve(c, m)
	if !m.Enabled || m.APIKey == "" || m.Model == "" {
		writeJSON(w, 503, map[string]string{"message": "后台尚未启用该内置模型，请配置个人 API Key 或联系管理员"})
		return
	}
	if err = aiconfig.Validate(c); err != nil {
		writeJSON(w, 503, map[string]string{"message": "后台模型配置不正确"})
		return
	}
	endpoint := "https://ark.cn-beijing.volces.com/api/v3"
	switch m.Provider {
	case "deepseek":
		endpoint = "https://api.deepseek.com"
	case "openai":
		endpoint = "https://api.openai.com/v1"
	case "minimax":
		endpoint = c.MiniMaxBaseURL()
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
			if m.Provider == "volcengine" {
				body["thinking"] = map[string]string{"type": "disabled"}
			}
		}
		if m.Provider == "openai" {
			delete(body, "max_tokens")
			body["max_completion_tokens"] = 4096
		}
		if m.Provider == "minimax" {
			body["max_tokens"] = 8192
		}
		if m.Provider == "deepseek" {
			body["thinking"] = map[string]string{"type": "disabled"}
		}
	} else {
		endpoint += "/images/generations"
		body = map[string]any{"model": m.Model, "prompt": q.Prompt, "size": imageSize(m.Size), "response_format": "b64_json"}
		if m.Provider == "volcengine" {
			body["response_format"] = "url"
		}
		if m.Provider == "openai" {
			delete(body, "response_format")
			if m.Size == "" || m.Size == "2048x2048" || m.Size == "2K" || m.Size == "4K" {
				body["size"] = "1024x1536"
			}
		}
		if m.Provider == "minimax" {
			if len(q.Images) > 0 {
				if m.Model != "MiniMax-H3-Image" {
					writeJSON(w, 400, map[string]string{"message": "当前 MiniMax 海报模型不支持参考图，请选择 MiniMax-H3-Image"})
					return
				}
				body = map[string]any{"model": m.Model, "prompt": q.Prompt,
					"images": []map[string]string{{"image_url": q.Images[0]}}, "size": "auto", "response_format": "b64_json"}
				endpoint = strings.TrimSuffix(endpoint, "/images/generations") + "/images/edits"
			} else if m.Model != "MiniMax-H3-Image" {
				// Legacy MiniMax image models use /image_generation. H3-Image uses
				// the OpenAI-compatible /v1/images/generations endpoint already set above.
				endpoint = strings.TrimSuffix(endpoint, "/images/generations") + "/image_generation"
				body = map[string]any{"model": m.Model, "prompt": q.Prompt, "aspect_ratio": "3:4", "response_format": "base64", "n": 1}
			}
		}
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
		writeJSON(w, 502, map[string]string{"message": upstreamError(response, m)})
		return
	}
	raw, err := io.ReadAll(io.LimitReader(response.Body, (24<<20)+1))
	if err != nil || len(raw) > 24<<20 {
		writeJSON(w, 502, map[string]string{"message": "AI 返回内容过大或读取失败"})
		return
	}
	if q.Kind == "image" && m.Provider == "minimax" && m.Model != "MiniMax-H3-Image" {
		var image struct {
			Data struct {
				Images []string `json:"image_base64"`
				Legacy []string `json:"image_base64s"`
			} `json:"data"`
			Base struct {
				Code int `json:"status_code"`
			} `json:"base_resp"`
		}
		if json.Unmarshal(raw, &image) == nil && image.Base.Code == 0 {
			images := image.Data.Images
			if len(images) == 0 {
				images = image.Data.Legacy
			}
			if len(images) > 0 && images[0] != "" {
				writeJSON(w, 200, map[string]string{"b64_json": images[0]})
				return
			}
		}
		writeJSON(w, 502, map[string]string{"message": "MiniMax 图片返回异常，请检查图片模型和额度"})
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
			URL   string `json:"url"`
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
	if q.Kind == "image" && m.Provider == "minimax" && m.Model == "MiniMax-H3-Image" && len(payload.Data) > 0 && payload.Data[0].URL != "" {
		u, err := url.Parse(payload.Data[0].URL)
		if err != nil || u.Scheme != "https" || (u.Host != "minimaxi.com" && !strings.HasSuffix(u.Host, ".minimaxi.com") && u.Host != "minimax.io" && !strings.HasSuffix(u.Host, ".minimax.io")) {
			writeJSON(w, 502, map[string]string{"message": "MiniMax 图片服务返回了不可信的下载地址"})
			return
		}
		download, err := http.NewRequestWithContext(r.Context(), http.MethodGet, u.String(), nil)
		if err != nil {
			writeJSON(w, 502, map[string]string{"message": "图片下载地址无效"})
			return
		}
		downloadClient := *aiHTTP
		downloadClient.Timeout = 60 * time.Second
		response, err := downloadClient.Do(download)
		if err != nil {
			writeJSON(w, 502, map[string]string{"message": "主题图已生成，但图片下载失败，可修复重试"})
			return
		}
		defer response.Body.Close()
		data, err := io.ReadAll(io.LimitReader(response.Body, (24<<20)+1))
		if err != nil || response.StatusCode != 200 || len(data) > 24<<20 {
			writeJSON(w, 502, map[string]string{"message": "主题图已生成，但图片下载失败，可修复重试"})
			return
		}
		writeJSON(w, 200, map[string]string{"b64_json": base64.StdEncoding.EncodeToString(data)})
		return
	}
	if q.Kind == "image" && m.Provider == "volcengine" && len(payload.Data) > 0 && payload.Data[0].URL != "" {
		u, err := url.Parse(payload.Data[0].URL)
		if err != nil || !trustedImageURL(u) {
			writeJSON(w, 502, map[string]string{"message": "图片服务返回了不可信的下载地址"})
			return
		}
		download, err := http.NewRequestWithContext(r.Context(), http.MethodGet, u.String(), nil)
		if err != nil {
			writeJSON(w, 502, map[string]string{"message": "图片下载地址无效"})
			return
		}
		downloadClient := *aiHTTP
		downloadClient.Timeout = 60 * time.Second
		response, err := downloadClient.Do(download)
		if err != nil {
			writeJSON(w, 502, map[string]string{"message": "主题图已生成，但图片下载失败，可修复重试"})
			return
		}
		defer response.Body.Close()
		data, err := io.ReadAll(io.LimitReader(response.Body, (24<<20)+1))
		if err != nil || response.StatusCode != 200 || len(data) == 0 || len(data) > 24<<20 {
			writeJSON(w, 502, map[string]string{"message": "生成图片下载不完整或过大"})
			return
		}
		writeJSON(w, 200, map[string]string{"b64_json": base64.StdEncoding.EncodeToString(data)})
		return
	}
	writeJSON(w, 502, map[string]string{"message": "AI 未返回有效结果"})
}

func trustedImageURL(u *url.URL) bool {
	if u.Scheme != "https" || u.User != nil || u.Port() != "" && u.Port() != "443" {
		return false
	}
	host := strings.ToLower(u.Hostname())
	for _, suffix := range []string{".volces.com", ".byteimg.com", ".bytecdn.cn", ".volccdn.com", ".volcengine.com"} {
		if strings.HasSuffix(host, suffix) {
			return true
		}
	}
	return false
}

func imageSize(s string) string {
	if s == "" {
		return "2048x2048"
	}
	return s
}

// Return an actionable, bounded provider error without exposing credentials.
func upstreamError(response *http.Response, m aiconfig.Model) string {
	raw, _ := io.ReadAll(io.LimitReader(response.Body, 8192))
	var payload struct {
		Error struct {
			Code    any    `json:"code"`
			Type    string `json:"type"`
			Message string `json:"message"`
		} `json:"error"`
		Message  string `json:"message"`
		BaseResp struct {
			StatusCode any    `json:"status_code"`
			StatusMsg  string `json:"status_msg"`
		} `json:"base_resp"`
		RequestID string `json:"request_id"`
	}
	_ = json.Unmarshal(raw, &payload)
	detail := payload.Error.Message
	if detail == "" {
		detail = payload.BaseResp.StatusMsg
	}
	if detail == "" {
		detail = payload.Message
	}
	if detail == "" && len(bytes.TrimSpace(raw)) > 0 {
		detail = strings.TrimSpace(string(raw))
	}
	detail = strings.ReplaceAll(detail, m.APIKey, "[隐藏]")
	if len(detail) > 500 {
		detail = detail[:500]
	}
	message := fmt.Sprintf("%s 模型 %s 请求失败（HTTP %d）", m.Provider, m.Model, response.StatusCode)
	if payload.Error.Type != "" {
		message += " [" + payload.Error.Type + "]"
	}
	if payload.Error.Code != nil {
		message += fmt.Sprintf(" code=%v", payload.Error.Code)
	} else if payload.BaseResp.StatusCode != nil {
		message += fmt.Sprintf(" code=%v", payload.BaseResp.StatusCode)
	}
	if detail != "" {
		message += "：" + detail
	} else {
		message += "：上游未返回错误详情"
	}
	if payload.RequestID != "" {
		message += "（request_id: " + payload.RequestID + "）"
	} else if requestID := response.Header.Get("X-Request-ID"); requestID != "" {
		message += "（request_id: " + requestID + "）"
	}
	return message
}
