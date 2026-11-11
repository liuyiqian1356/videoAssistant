package main

import (
	"errors"
	"html/template"
	"log"
	"net/http"
	"sort"
	"strconv"
	"strings"

	"license-mvp/server/internal/store"
)

var adminsPage = template.Must(template.ParseFS(assets, "admins.tmpl", "layout.tmpl"))
var passwordPage = template.Must(template.ParseFS(assets, "password.tmpl", "layout.tmpl"))

type adminRow struct {
	Username, Created string
	Quota, Used       int
	Disabled          bool
}

type adminsView struct {
	CSRF, Error, Notice, Username, Role, Current string
	Users                                        []adminRow
	IsSuperAdmin                                 bool
}

type passwordView struct {
	CSRF, Error, Notice, Username, Role, Current string
	IsSuperAdmin                                 bool
}

func (a *app) admins(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet && r.Method != http.MethodPost {
		http.Error(w, "仅支持 GET 或 POST", http.StatusMethodNotAllowed)
		return
	}
	v := a.adminsView(r)
	status := http.StatusOK
	if r.Method == http.MethodPost {
		if !a.checkPost(w, r) {
			return
		}
		username := strings.ToLower(strings.TrimSpace(r.PostForm.Get("username")))
		switch r.PostForm.Get("action") {
		case "create":
			password := r.PostForm.Get("password")
			quota, err := strconv.Atoi(r.PostForm.Get("quota"))
			switch {
			case !adminUserRE.MatchString(username):
				v.Error, status = "账号使用 3–32 位英文字母、数字、点、下划线或短横线", http.StatusBadRequest
			case !validAdminPassword(password):
				v.Error, status = "初始密码至少 9 位，并包含英文字母和数字", http.StatusBadRequest
			case err != nil || quota < 1 || quota > 1000000:
				v.Error, status = "卡密总配额须为 1–1,000,000", http.StatusBadRequest
			default:
				hash, hashErr := hashPassword(password)
				if hashErr != nil {
					log.Printf("hash administrator password: %v", hashErr)
					v.Error, status = "创建失败，请稍后重试", http.StatusInternalServerError
				} else if err = a.store.CreateAdmin(username, hash, quota); err != nil {
					if errors.Is(err, store.ErrAdminExists) {
						v.Error, status = "这个账号已存在", http.StatusConflict
					} else {
						log.Printf("create administrator: %v", err)
						v.Error, status = "创建失败，请稍后重试", http.StatusInternalServerError
					}
				} else {
					v.Notice = "管理员账号已创建"
				}
			}
		case "quota":
			quota, err := strconv.Atoi(r.PostForm.Get("quota"))
			if err != nil || quota < 0 || quota > 1000000 {
				v.Error, status = "卡密总配额须为 0–1,000,000", http.StatusBadRequest
			} else if err := a.store.SetAdminQuota(username, quota); err != nil {
				if errors.Is(err, store.ErrQuotaExceeded) {
					v.Error, status = "新配额不能低于该管理员已生成的卡密数", http.StatusConflict
				} else {
					v.Error, status = "管理员不存在或配额不可修改", http.StatusBadRequest
				}
			} else {
				v.Notice = "管理员卡密配额已更新"
			}
		case "disable", "enable":
			disabled := r.PostForm.Get("action") == "disable"
			if username == a.currentSession(r).Username {
				v.Error, status = "不能停用当前登录的超级管理员", http.StatusBadRequest
			} else if err := a.store.SetAdminDisabled(username, disabled); err != nil {
				v.Error, status = "管理员不存在或状态不可修改", http.StatusBadRequest
			} else {
				a.invalidateUserSessions(username)
				if disabled {
					v.Notice = "管理员已停用，其现有会话已失效"
				} else {
					v.Notice = "管理员已启用"
				}
			}
		default:
			v.Error, status = "操作无效", http.StatusBadRequest
		}
	}
	v.Users = a.adminRows()
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.WriteHeader(status)
	if err := adminsPage.ExecuteTemplate(w, "admins.tmpl", v); err != nil {
		log.Printf("render administrators: %v", err)
	}
}

func (a *app) adminsView(r *http.Request) adminsView {
	session := a.currentSession(r)
	return adminsView{CSRF: session.CSRF, Username: session.Username, Role: string(session.Role), Current: "admins", IsSuperAdmin: session.Role == store.RoleSuperAdmin}
}

func (a *app) adminRows() []adminRow {
	accounts, err := a.store.Admins()
	if err != nil {
		log.Printf("list administrators: %v", err)
		return nil
	}
	rows := make([]adminRow, 0, len(accounts))
	for _, account := range accounts {
		if account.Role != store.RoleAdmin {
			continue
		}
		used, err := a.store.CardCountByAdmin(account.Username)
		if err != nil {
			log.Printf("count administrator cards: %v", err)
			continue
		}
		rows = append(rows, adminRow{Username: account.Username, Created: formatTime(&account.CreatedAt), Quota: account.CardQuota, Used: used, Disabled: account.Disabled})
	}
	sort.Slice(rows, func(i, j int) bool { return rows[i].Username < rows[j].Username })
	return rows
}

func (a *app) invalidateUserSessions(username string) {
	a.authMu.Lock()
	defer a.authMu.Unlock()
	for id, session := range a.sessions {
		if session.Username == username {
			delete(a.sessions, id)
		}
	}
}

func (a *app) password(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet && r.Method != http.MethodPost {
		http.Error(w, "仅支持 GET 或 POST", 405)
		return
	}
	session := a.currentSession(r)
	v := passwordView{CSRF: session.CSRF, Username: session.Username, Role: string(session.Role), Current: "password", IsSuperAdmin: session.Role == store.RoleSuperAdmin}
	status := http.StatusOK
	if r.Method == http.MethodPost {
		if !a.checkPost(w, r) {
			return
		}
		account, err := a.store.Admin(session.Username)
		current := r.PostForm.Get("current_password")
		next := r.PostForm.Get("new_password")
		if err != nil || !verifyPassword(current, account.PasswordHash) {
			v.Error, status = "当前密码不正确", http.StatusUnauthorized
		} else if !validAdminPassword(next) {
			v.Error, status = "新密码至少 9 位，并包含英文字母和数字", http.StatusBadRequest
		} else if next == current {
			v.Error, status = "新密码不能与当前密码相同", http.StatusBadRequest
		} else if hash, hashErr := hashPassword(next); hashErr != nil {
			v.Error, status = "保存失败，请稍后重试", http.StatusInternalServerError
		} else if saveErr := a.store.SetAdminPassword(session.Username, hash); saveErr != nil {
			v.Error, status = "保存失败，请稍后重试", http.StatusInternalServerError
		} else {
			a.invalidateUserSessions(session.Username)
			a.clearCookie(w, r, sessionCookieName)
			http.Redirect(w, r, "/admin/login", http.StatusSeeOther)
			return
		}
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.WriteHeader(status)
	if err := passwordPage.ExecuteTemplate(w, "password.tmpl", v); err != nil {
		log.Printf("render password page: %v", err)
	}
}
