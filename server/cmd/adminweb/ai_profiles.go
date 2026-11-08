package main

import (
	"license-mvp/server/internal/aiconfig"
	"net/url"
	"strings"
)

type providerView struct {
	ID, Name, Region string
	HasKey           bool
	Models           []providerModelView
}
type providerModelView struct {
	Kind, Label, Selected string
	Options               []string
}

var providerNames = []struct{ ID, Name string }{{"deepseek", "DeepSeek"}, {"volcengine", "火山方舟"}, {"openai", "OpenAI / GPT"}, {"minimax", "MiniMax"}}

func providerKinds(provider string) []string {
	if provider == "deepseek" {
		return []string{"text"}
	}
	return []string{"text", "image", "vision"}
}
func profileModels(c aiconfig.Config) map[string]map[string]string {
	profiles := make(map[string]map[string]string)
	for _, p := range providerNames {
		profiles[p.ID] = make(map[string]string)
		for _, kind := range providerKinds(p.ID) {
			value := c.ProviderModels[p.ID][kind]
			for k, m := range map[string]aiconfig.Model{"text": c.Text, "image": c.Image, "vision": c.Vision} {
				if k == kind && m.Provider == p.ID && m.Model != "" {
					value = m.Model
				}
			}
			if value == "" && len(modelCatalog[p.ID][kind]) > 0 {
				value = modelCatalog[p.ID][kind][0]
			}
			profiles[p.ID][kind] = value
		}
	}
	return profiles
}
func providerViews(c aiconfig.Config) []providerView {
	profiles := profileModels(c)
	views := []providerView{}
	labels := map[string]string{"text": "文字模型 ID", "image": "海报模型 ID", "vision": "分镜视觉模型 ID"}
	for _, p := range providerNames {
		view := providerView{ID: p.ID, Name: p.Name, Region: c.EffectiveMiniMaxRegion(), HasKey: c.ProviderKeys[p.ID] != ""}
		for _, m := range []aiconfig.Model{c.Text, c.Image, c.Vision} {
			if m.Provider == p.ID && m.APIKey != "" {
				view.HasKey = true
			}
		}
		for _, kind := range providerKinds(p.ID) {
			selected := profiles[p.ID][kind]
			options := append([]string{}, modelCatalog[p.ID][kind]...)
			found := false
			for _, value := range options {
				if value == selected {
					found = true
				}
			}
			if selected != "" && !found {
				options = append([]string{selected}, options...)
			}
			view.Models = append(view.Models, providerModelView{Kind: kind, Label: labels[kind], Selected: selected, Options: options})
		}
		views = append(views, view)
	}
	return views
}

func applyProviderForm(next *aiconfig.Config, old aiconfig.Config, form url.Values) {
	next.ProviderModels = profileModels(old)
	// Consolidate a single legacy provider credential without overwriting distinct
	// capability-specific credentials. Newly supplied shared keys replace the old ones.
	for _, p := range providerNames {
		key := strings.TrimSpace(form.Get(p.ID + "_shared_key"))
		clear := form.Get(p.ID+"_clear_shared_key") == "on"
		if key != "" {
			next.ProviderKeys[p.ID] = key
		} else if clear {
			delete(next.ProviderKeys, p.ID)
		} else if next.ProviderKeys[p.ID] == "" {
			keys := map[string]bool{}
			for _, m := range []aiconfig.Model{old.Text, old.Image, old.Vision} {
				if m.Provider == p.ID && m.APIKey != "" {
					keys[m.APIKey] = true
				}
			}
			if len(keys) == 1 {
				for legacy := range keys {
					next.ProviderKeys[p.ID] = legacy
				}
			}
		}
		for _, kind := range providerKinds(p.ID) {
			value := strings.TrimSpace(form.Get(p.ID + "_" + kind + "_model"))
			if custom := strings.TrimSpace(form.Get(p.ID + "_" + kind + "_custom")); custom != "" {
				value = custom
			}
			if value == "" && len(modelCatalog[p.ID][kind]) > 0 {
				value = modelCatalog[p.ID][kind][0]
			}
			next.ProviderModels[p.ID][kind] = value
		}
	}
	for kind, target := range map[string]*aiconfig.Model{"text": &next.Text, "image": &next.Image, "vision": &next.Vision} {
		target.Model = next.ProviderModels[target.Provider][kind]
		if form.Get(target.Provider+"_clear_shared_key") == "on" || strings.TrimSpace(form.Get(target.Provider+"_shared_key")) != "" {
			target.APIKey = ""
		}
	}
}
