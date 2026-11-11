// Command adminweb serves the license management UI on loopback only.
// The admin web app provides role-aware authentication; Nginx terminates HTTPS.
package main

import (
	"crypto/rand"
	"crypto/subtle"
	"embed"
	"encoding/csv"
	"encoding/hex"
	"errors"
	"fmt"
	"html/template"
	"log"
	"net"
	"net/http"
	"net/url"
	"os"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"

	"license-mvp/server/internal/aiconfig"
	"license-mvp/server/internal/store"
)

//go:embed dashboard.tmpl ai.tmpl layout.tmpl admins.tmpl login.tmpl password.tmpl model-catalog.json
var assets embed.FS

var dashboard = template.Must(template.ParseFS(assets, "dashboard.tmpl", "layout.tmpl"))

type row struct {
	BuiltinAI                                                      bool
	Code, Plan, Status, Machine, Created, Activated, Expires, Note string
}

type view struct {
	CSRF, Error, Notice, Query, Status, Plan, Prev, Next   string
	Username, Role, Current                                string
	Rows                                                   []row
	Generated                                              []string
	Total, Unused, Active, Expired, Revoked, Matches, Page int
	Quota, QuotaUsed, QuotaRemaining, CountMax             int
	IsSuperAdmin                                           bool
}

type app struct {
	aiPath            string
	store             *store.Store
	csrf              string // Test-only fallback; production uses per-session CSRF tokens.
	authMu            *sync.Mutex
	sessions          map[string]adminSession
	loginChallenges   map[string]time.Time
	loginAttempts     map[string]loginAttempt
	bootstrapPath     string
	dummyPasswordHash string
}

func main() {
	dbPath := envOr("LICENSE_DB_PATH", "./data/licenses.json")
	addr := envOr("LICENSE_ADMIN_LISTEN_ADDR", "127.0.0.1:8788")
	host, _, err := net.SplitHostPort(addr)
	if err != nil || net.ParseIP(host) == nil || !net.ParseIP(host).IsLoopback() {
		log.Fatal("LICENSE_ADMIN_LISTEN_ADDR must be a loopback IP and port")
	}
	st, err := store.Open(dbPath)
	if err != nil {
		log.Fatal(err)
	}
	a := &app{store: st, aiPath: envOr("LICENSE_AI_CONFIG_PATH", aiconfig.Path(dbPath))}
	a.initAuth()
	if err := a.initializeSuperAdmin(dbPath); err != nil {
		log.Fatalf("initialize super administrator: %v", err)
	}
	mux := http.NewServeMux()
	mux.HandleFunc("/admin/login", a.login)
	mux.Handle("/admin/", a.requireAuth(false, http.HandlerFunc(a.home)))
	mux.Handle("/admin/password", a.requireAuth(false, http.HandlerFunc(a.password)))
	mux.Handle("/admin/logout", a.requireAuth(false, http.HandlerFunc(a.logout)))
	mux.Handle("/admin/ai", a.requireAuth(true, http.HandlerFunc(a.ai)))
	mux.Handle("/admin/ai/models", a.requireAuth(true, http.HandlerFunc(a.aiModels)))
	mux.Handle("/admin/admins", a.requireAuth(true, http.HandlerFunc(a.admins)))
	mux.Handle("/admin/generate", a.requireAuth(false, http.HandlerFunc(a.generate)))
	mux.Handle("/admin/revoke", a.requireAuth(false, http.HandlerFunc(a.revoke)))
	mux.Handle("/admin/rebind", a.requireAuth(false, http.HandlerFunc(a.rebind)))
	mux.Handle("/admin/builtin-ai", a.requireAuth(true, http.HandlerFunc(a.builtinAI)))
	mux.Handle("/admin/export.csv", a.requireAuth(false, http.HandlerFunc(a.export)))
	srv := &http.Server{Addr: addr, Handler: secureHeaders(mux), ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 10 * time.Second, WriteTimeout: 20 * time.Second, IdleTimeout: 30 * time.Second}
	log.Printf("license admin listening on %s", addr)
	log.Fatal(srv.ListenAndServe())
}

func envOr(key, fallback string) string {
	if value := os.Getenv(key); value != "" {
		return value
	}
	return fallback
}

func secureHeaders(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "no-store")
		w.Header().Set("X-Content-Type-Options", "nosniff")
		w.Header().Set("X-Frame-Options", "DENY")
		w.Header().Set("Referrer-Policy", "no-referrer")
		w.Header().Set("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; form-action 'self'; base-uri 'none'")
		next.ServeHTTP(w, r)
	})
}

func (a *app) render(w http.ResponseWriter, r *http.Request, status int, message string, generated []string) {
	cards, err := a.store.List()
	if err != nil {
		http.Error(w, "读取卡密失败", http.StatusInternalServerError)
		log.Printf("list cards: %v", err)
		return
	}
	sort.Slice(cards, func(i, j int) bool { return cards[i].CreatedAt.After(cards[j].CreatedAt) })
	q := strings.ToLower(strings.TrimSpace(r.URL.Query().Get("q")))
	statusFilter := r.URL.Query().Get("status")
	planFilter := r.URL.Query().Get("plan")
	page, _ := strconv.Atoi(r.URL.Query().Get("page"))
	if page < 1 {
		page = 1
	}
	session := a.currentSession(r)
	if session.Role == store.RoleAdmin {
		owned := cards[:0]
		for _, card := range cards {
			if card.CreatedBy == session.Username {
				owned = append(owned, card)
			}
		}
		cards = owned
	}
	v := view{CSRF: session.CSRF, Username: session.Username, Role: string(session.Role), Current: "cards", IsSuperAdmin: session.Role == store.RoleSuperAdmin, Query: r.URL.Query().Get("q"), Status: statusFilter, Plan: planFilter, Page: page, Generated: generated, Total: len(cards), CountMax: 100}
	if session.Role == store.RoleAdmin {
		if account, getErr := a.store.Admin(session.Username); getErr == nil {
			v.Quota = account.CardQuota
		}
		v.QuotaUsed, _ = a.store.CardCountByAdmin(session.Username)
		v.QuotaRemaining = v.Quota - v.QuotaUsed
		if v.QuotaRemaining < 0 {
			v.QuotaRemaining = 0
		}
		if v.QuotaRemaining < v.CountMax {
			v.CountMax = v.QuotaRemaining
		}
	} else {
		v.QuotaRemaining = -1
	}
	if status >= 400 {
		v.Error = message
	} else {
		v.Notice = message
	}
	for _, card := range cards {
		switch card.Status {
		case store.StatusUnused:
			v.Unused++
		case store.StatusActive:
			v.Active++
		case store.StatusExpired:
			v.Expired++
		case store.StatusRevoked:
			v.Revoked++
		}
		if q != "" && !strings.Contains(strings.ToLower(card.Code+" "+card.Note+" "+card.MachineID), q) {
			continue
		}
		if statusFilter != "" && string(card.Status) != statusFilter {
			continue
		}
		if planFilter != "" && string(card.Plan) != planFilter {
			continue
		}
		v.Matches++
		if v.Matches <= (page-1)*50 || len(v.Rows) >= 50 {
			continue
		}
		v.Rows = append(v.Rows, row{BuiltinAI: card.CanUseBuiltinAI(), Code: card.Code, Plan: string(card.Plan), Status: string(card.Status), Machine: card.MachineID, Created: formatTime(&card.CreatedAt), Activated: formatTime(card.ActivatedAt), Expires: formatTime(card.ExpiresAt), Note: card.Note})
	}
	filters := url.Values{"q": {v.Query}, "status": {v.Status}, "plan": {v.Plan}}
	if page > 1 {
		filters.Set("page", strconv.Itoa(page-1))
		v.Prev = "/admin/?" + filters.Encode()
	}
	if page*50 < v.Matches {
		filters.Set("page", strconv.Itoa(page+1))
		v.Next = "/admin/?" + filters.Encode()
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.WriteHeader(status)
	if err := dashboard.ExecuteTemplate(w, "dashboard.tmpl", v); err != nil {
		log.Printf("render dashboard: %v", err)
	}
}

func formatTime(value *time.Time) string {
	if value == nil {
		return "—"
	}
	return value.In(time.FixedZone("CST", 8*3600)).Format("2006-01-02 15:04")
}

func (a *app) home(w http.ResponseWriter, r *http.Request) {
	if r.URL.Path != "/admin/" || r.Method != http.MethodGet {
		http.NotFound(w, r)
		return
	}
	a.render(w, r, http.StatusOK, "", nil)
}

func (a *app) checkPost(w http.ResponseWriter, r *http.Request) bool {
	if r.Method != http.MethodPost {
		w.Header().Set("Allow", "POST")
		http.Error(w, "仅支持 POST", http.StatusMethodNotAllowed)
		return false
	}
	r.Body = http.MaxBytesReader(w, r.Body, 16<<10)
	if err := r.ParseForm(); err != nil {
		http.Error(w, "提交内容过大或格式错误", http.StatusBadRequest)
		return false
	}
	provided := r.PostForm.Get("csrf")
	expected := a.currentSession(r).CSRF
	if expected == "" || subtle.ConstantTimeCompare([]byte(provided), []byte(expected)) != 1 {
		http.Error(w, "页面已失效，请刷新后重试", http.StatusForbidden)
		return false
	}
	return true
}

func (a *app) generate(w http.ResponseWriter, r *http.Request) {
	if !a.checkPost(w, r) {
		return
	}
	plan := store.Plan(r.PostForm.Get("plan"))
	count, err := strconv.Atoi(r.PostForm.Get("count"))
	if (plan != store.Plan30Days && plan != store.Plan365Days && plan != store.PlanLifetime) || err != nil || count < 1 || count > 100 {
		a.render(w, r, http.StatusBadRequest, "请选择有效套餐，单次生成 1–100 张", nil)
		return
	}
	note := strings.TrimSpace(r.PostForm.Get("note"))
	if len([]rune(note)) > 200 {
		a.render(w, r, http.StatusBadRequest, "备注不能超过 200 字", nil)
		return
	}
	session := a.currentSession(r)
	codes, err := a.store.GenerateForAdmin(session.Username, plan, count, note, randomCode, r.PostForm.Get("builtin_ai") == "on")
	if err != nil {
		if errors.Is(err, store.ErrQuotaExceeded) {
			a.render(w, r, http.StatusForbidden, "已达到当前管理员的卡密配额，请联系超级管理员调整", nil)
			return
		}
		log.Printf("generate cards: %v", err)
		a.render(w, r, http.StatusInternalServerError, "生成失败，请稍后重试", nil)
		return
	}
	a.render(w, r, http.StatusOK, fmt.Sprintf("已生成 %d 张卡密，请及时复制保存", len(codes)), codes)
}

func (a *app) revoke(w http.ResponseWriter, r *http.Request) {
	if !a.checkPost(w, r) {
		return
	}
	code := strings.ToUpper(strings.TrimSpace(r.PostForm.Get("code")))
	if len(code) < 8 || len(code) > 40 {
		a.render(w, r, http.StatusBadRequest, "卡密格式错误", nil)
		return
	}
	if !a.canManageCard(r, code) {
		a.render(w, r, http.StatusForbidden, "无权操作其他管理员创建的卡密", nil)
		return
	}
	if err := a.store.Revoke(code); err != nil {
		if errors.Is(err, store.ErrNotFound) {
			a.render(w, r, http.StatusNotFound, "卡密不存在", nil)
			return
		}
		log.Printf("revoke card: %v", err)
		a.render(w, r, http.StatusInternalServerError, "吊销失败，请稍后重试", nil)
		return
	}
	a.render(w, r, http.StatusOK, "卡密已吊销，客户端下次联网校验后将失效", nil)
}

func (a *app) rebind(w http.ResponseWriter, r *http.Request) {
	if !a.checkPost(w, r) {
		return
	}
	code := strings.ToUpper(strings.TrimSpace(r.PostForm.Get("code")))
	oldID := r.PostForm.Get("old_machine")
	newID := strings.ToLower(strings.TrimSpace(r.PostForm.Get("new_machine")))
	if len(code) < 8 || len(code) > 40 || len(newID) != 32 || newID == oldID {
		a.render(w, r, http.StatusBadRequest, "请输入不同的 32 位机器码", nil)
		return
	}
	if !a.canManageCard(r, code) {
		a.render(w, r, http.StatusForbidden, "无权操作其他管理员创建的卡密", nil)
		return
	}
	if _, err := hex.DecodeString(newID); err != nil {
		a.render(w, r, http.StatusBadRequest, "机器码格式错误", nil)
		return
	}
	if err := a.store.RebindMachine(code, oldID, newID); err != nil {
		switch {
		case errors.Is(err, store.ErrNotFound):
			a.render(w, r, http.StatusNotFound, "卡密不存在", nil)
		case errors.Is(err, store.ErrBoundElsewhere), errors.Is(err, store.ErrRevoked), errors.Is(err, store.ErrExpired):
			a.render(w, r, http.StatusConflict, "卡密状态或绑定已变化，请刷新后重试", nil)
		default:
			log.Printf("rebind card: %v", err)
			a.render(w, r, http.StatusInternalServerError, "换绑失败，请稍后重试", nil)
		}
		return
	}
	a.render(w, r, http.StatusOK, "机器码已更新，原到期时间保留。请在目标设备重新打开软件。", nil)
}

func (a *app) export(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		http.Error(w, "仅支持 GET", http.StatusMethodNotAllowed)
		return
	}
	cards, err := a.store.List()
	if err != nil {
		log.Printf("export cards: %v", err)
		http.Error(w, "导出失败", http.StatusInternalServerError)
		return
	}
	if session := a.currentSession(r); session.Role == store.RoleAdmin {
		owned := cards[:0]
		for _, card := range cards {
			if card.CreatedBy == session.Username {
				owned = append(owned, card)
			}
		}
		cards = owned
	}
	sort.Slice(cards, func(i, j int) bool { return cards[i].CreatedAt.After(cards[j].CreatedAt) })
	w.Header().Set("Content-Type", "text/csv; charset=utf-8")
	w.Header().Set("Content-Disposition", "attachment; filename=licenses-"+time.Now().Format("20060102")+".csv")
	_, _ = w.Write([]byte{0xef, 0xbb, 0xbf})
	writer := csv.NewWriter(w)
	_ = writer.Write([]string{"卡密", "套餐", "状态", "机器码", "创建时间", "激活时间", "到期时间", "备注", "内置AI权限"})
	for _, card := range cards {
		_ = writer.Write([]string{card.Code, string(card.Plan), string(card.Status), card.MachineID, formatTime(&card.CreatedAt), formatTime(card.ActivatedAt), formatTime(card.ExpiresAt), safeCSVText(card.Note), strconv.FormatBool(card.CanUseBuiltinAI())})
	}
	writer.Flush()
}

// Spreadsheet programs may execute formula-looking text when opening a CSV.
func safeCSVText(value string) string {
	trimmed := strings.TrimLeft(value, " \t\r\n")
	if trimmed != "" && strings.ContainsRune("=+-@", []rune(trimmed)[0]) {
		return "'" + value
	}
	return value
}

func randomCode() string {
	const alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
	buf := make([]byte, 16)
	if _, err := rand.Read(buf); err != nil {
		panic(err)
	}
	var out strings.Builder
	for i, b := range buf {
		if i > 0 && i%4 == 0 {
			out.WriteByte('-')
		}
		out.WriteByte(alphabet[int(b)%len(alphabet)])
	}
	return out.String()
}

func (a *app) builtinAI(w http.ResponseWriter, r *http.Request) {
	if !a.checkPost(w, r) {
		return
	}
	code := strings.ToUpper(strings.TrimSpace(r.PostForm.Get("code")))
	if code == "" || (r.PostForm.Get("enabled") != "true" && r.PostForm.Get("enabled") != "false") {
		a.render(w, r, 400, "卡密或权限参数无效", nil)
		return
	}
	if !a.canManageCard(r, code) {
		a.render(w, r, http.StatusForbidden, "无权操作其他管理员创建的卡密", nil)
		return
	}
	if err := a.store.SetBuiltinAI(code, r.PostForm.Get("enabled") == "true"); err != nil {
		a.render(w, r, 400, "卡密不存在或更新失败", nil)
		return
	}
	a.render(w, r, 200, "内置 AI 权限已更新，下一次请求立即生效", nil)
}

func (a *app) canManageCard(r *http.Request, code string) bool {
	session := a.currentSession(r)
	if session.Role == store.RoleSuperAdmin {
		return true
	}
	card, err := a.store.Lookup(code)
	return err == nil && card.CreatedBy == session.Username
}
