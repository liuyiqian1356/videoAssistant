package main

import (
	"html/template"
	"license-mvp/server/internal/aiconfig"
	"license-mvp/server/internal/store"
	"log"
	"net/http"
	"strings"
)

var aiPage = template.Must(template.ParseFS(assets, "ai.tmpl", "layout.tmpl"))

type aiView struct {
	Catalog                                      template.JS
	Providers                                    []providerView
	CSRF, Error, Notice, Username, Role, Current string
	Text, Image, Vision                          aiconfig.Model
	TextHasKey, ImageHasKey, VisionHasKey        bool
	OpenAIHasKey, MiniMaxHasKey                  bool
	IsSuperAdmin                                 bool
}

func (a *app) ai(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet && r.Method != http.MethodPost {
		w.WriteHeader(405)
		return
	}
	if r.Method == http.MethodPost && !a.checkPost(w, r) {
		return
	}
	c, err := aiconfig.Load(a.aiPath)
	if err != nil {
		http.Error(w, "无法读取 AI 配置", 500)
		return
	}
	session := a.currentSession(r)
	v := aiView{CSRF: session.CSRF, Username: session.Username, Role: string(session.Role), Current: "ai", IsSuperAdmin: session.Role == store.RoleSuperAdmin, Catalog: template.JS(catalogBytes)}
	status := 200
	if r.Method == http.MethodPost {
		next := aiconfig.Config{MiniMaxRegion: c.MiniMaxRegion, ProviderKeys: make(map[string]string), ProviderModels: c.ProviderModels}
		if r.PostForm.Has("minimax_region") {
			next.MiniMaxRegion = strings.TrimSpace(r.PostForm.Get("minimax_region"))
		}
		for provider, key := range c.ProviderKeys {
			next.ProviderKeys[provider] = key
		}
		for _, provider := range []string{"openai", "minimax"} {
			key := strings.TrimSpace(r.PostForm.Get(provider + "_shared_key"))
			if key != "" {
				next.ProviderKeys[provider] = key
			} else if r.PostForm.Get(provider+"_clear_shared_key") == "on" {
				delete(next.ProviderKeys, provider)
			}
		}
		for _, item := range []struct {
			prefix string
			old    aiconfig.Model
			target *aiconfig.Model
		}{{"text", c.Text, &next.Text}, {"image", c.Image, &next.Image}, {"vision", c.Vision, &next.Vision}} {
			if item.prefix == "vision" && r.PostForm.Get("vision_provider") == "" {
				*item.target = item.old
				continue
			}
			m := item.target
			p := item.prefix
			m.Provider = r.PostForm.Get(p + "_provider")
			m.Model = strings.TrimSpace(r.PostForm.Get(p + "_model"))
			m.Size = strings.TrimSpace(r.PostForm.Get(p + "_size"))
			m.Enabled = r.PostForm.Get(p+"_enabled") == "on"
			m.APIKey = strings.TrimSpace(r.PostForm.Get(p + "_key"))
			if m.APIKey == "" && m.Provider == item.old.Provider && r.PostForm.Get(p+"_clear_key") != "on" {
				m.APIKey = item.old.APIKey
			}
		}
		if r.PostForm.Get("layout_version") == "2" {
			applyProviderForm(&next, c, r.PostForm)
		}
		if err = aiconfig.Validate(next); err != nil {
			v.Error = err.Error()
			status = 400
		} else if err = aiconfig.Save(a.aiPath, next); err != nil {
			log.Printf("save AI config: %v", err)
			v.Error = "保存失败，请检查服务端数据目录权限"
			status = 500
		} else {
			c = next
			v.Notice = "AI 模型配置已保存，客户端下次生成时生效"
		}
	}
	v.Providers = providerViews(c)
	v.TextHasKey = c.Text.APIKey != ""
	v.OpenAIHasKey = c.ProviderKeys["openai"] != ""
	v.MiniMaxHasKey = c.ProviderKeys["minimax"] != ""
	v.ImageHasKey = c.Image.APIKey != ""
	v.VisionHasKey = c.Vision.APIKey != ""
	c.Vision.APIKey = ""
	v.Vision = c.Vision
	c.Text.APIKey = ""
	c.Image.APIKey = ""
	v.Text = c.Text
	v.Image = c.Image
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.WriteHeader(status)
	if err = aiPage.ExecuteTemplate(w, "ai.tmpl", v); err != nil {
		log.Printf("render AI page: %v", err)
	}
}
