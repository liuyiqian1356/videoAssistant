package main

import (
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/base64"
	"encoding/hex"
	"fmt"
	"html/template"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"

	"license-mvp/server/internal/store"
)

const (
	sessionCookieName = "license_admin_session"
	loginCookieName   = "license_admin_login"
	sessionLifetime   = 12 * time.Hour
	loginWindow       = 15 * time.Minute
	passwordRounds    = 310000
)

var (
	loginPage   = template.Must(template.ParseFS(assets, "login.tmpl"))
	adminUserRE = regexp.MustCompile(`^[a-zA-Z0-9_.-]{3,32}$`)
)

type adminSession struct {
	Username string
	Role     store.AdminRole
	CSRF     string
	Expires  time.Time
}

type loginAttempt struct {
	Failures int
	Until    time.Time
}

type loginPageView struct{ CSRF, Error string }

func (a *app) initAuth() {
	a.authMu = &sync.Mutex{}
	a.sessions = map[string]adminSession{}
	a.loginChallenges = map[string]time.Time{}
	a.loginAttempts = map[string]loginAttempt{}
	if hash, err := hashPassword("invalid-placeholder-password"); err == nil {
		a.dummyPasswordHash = hash
	}
}

func (a *app) initializeSuperAdmin(dbPath string) error {
	count, err := a.store.AdminCount()
	if err != nil {
		return err
	}
	credentialPath := filepath.Join(filepath.Dir(dbPath), "admin-initial-credentials.txt")
	if count > 0 {
		if _, statErr := os.Stat(credentialPath); statErr == nil {
			a.bootstrapPath = credentialPath
		}
		return nil
	}
	username := strings.ToLower(strings.TrimSpace(os.Getenv("LICENSE_ADMIN_BOOTSTRAP_USERNAME")))
	if username == "" {
		username = "superadmin"
	}
	password := os.Getenv("LICENSE_ADMIN_BOOTSTRAP_PASSWORD")
	generatedPassword := false
	if password == "" {
		// Preserve a generated bootstrap credential if startup was interrupted
		// between writing it and committing the initial account.
		if raw, readErr := os.ReadFile(credentialPath); readErr == nil {
			lines := strings.Split(strings.TrimSpace(string(raw)), "\n")
			if len(lines) == 2 && strings.HasPrefix(lines[0], "username=") && strings.HasPrefix(lines[1], "password=") {
				username = strings.TrimPrefix(lines[0], "username=")
				password = strings.TrimPrefix(lines[1], "password=")
				generatedPassword = true
			}
		}
		if password == "" {
			random := make([]byte, 32)
			if _, err := rand.Read(random); err != nil {
				return err
			}
			password = base64.RawURLEncoding.EncodeToString(random)
			generatedPassword = true
		}
	}
	if !adminUserRE.MatchString(username) || !validAdminPassword(password) {
		return fmt.Errorf("invalid initial administrator credentials")
	}
	if generatedPassword {
		content := []byte("username=" + username + "\npassword=" + password + "\n")
		if err := os.MkdirAll(filepath.Dir(credentialPath), 0o700); err != nil {
			return err
		}
		if err := os.WriteFile(credentialPath, content, 0o600); err != nil {
			return err
		}
		if err := os.Chmod(credentialPath, 0o600); err != nil {
			return err
		}
	}
	hash, err := hashPassword(password)
	if err != nil {
		return err
	}
	if err := a.store.BootstrapAdmin(username, hash); err != nil {
		return err
	}
	if generatedPassword {
		a.bootstrapPath = credentialPath
	}
	return nil
}

func validAdminPassword(password string) bool {
	if len(password) > 1024 || len(password) < 9 {
		return false
	}
	hasLetter, hasDigit := false, false
	for _, r := range password {
		if r >= 'A' && r <= 'Z' || r >= 'a' && r <= 'z' {
			hasLetter = true
		}
		if r >= '0' && r <= '9' {
			hasDigit = true
		}
	}
	return hasLetter && hasDigit
}

func hashPassword(password string) (string, error) {
	salt := make([]byte, 16)
	if _, err := rand.Read(salt); err != nil {
		return "", err
	}
	derived := pbkdf2SHA256([]byte(password), salt, passwordRounds, 32)
	return fmt.Sprintf("pbkdf2-sha256$%d$%s$%s", passwordRounds,
		base64.RawStdEncoding.EncodeToString(salt), base64.RawStdEncoding.EncodeToString(derived)), nil
}

func verifyPassword(password, encoded string) bool {
	parts := strings.Split(encoded, "$")
	if len(parts) != 4 || parts[0] != "pbkdf2-sha256" {
		return false
	}
	rounds, err := strconv.Atoi(parts[1])
	if err != nil || rounds < 100000 || rounds > 1000000 {
		return false
	}
	salt, err := base64.RawStdEncoding.DecodeString(parts[2])
	if err != nil || len(salt) < 16 || len(salt) > 64 {
		return false
	}
	expected, err := base64.RawStdEncoding.DecodeString(parts[3])
	if err != nil || len(expected) != 32 {
		return false
	}
	actual := pbkdf2SHA256([]byte(password), salt, rounds, len(expected))
	return subtle.ConstantTimeCompare(actual, expected) == 1
}

func pbkdf2SHA256(password, salt []byte, rounds, length int) []byte {
	result := make([]byte, 0, length)
	for block := uint32(1); len(result) < length; block++ {
		mac := hmac.New(sha256.New, password)
		mac.Write(salt)
		mac.Write([]byte{byte(block >> 24), byte(block >> 16), byte(block >> 8), byte(block)})
		u := mac.Sum(nil)
		acc := append([]byte(nil), u...)
		for i := 1; i < rounds; i++ {
			mac = hmac.New(sha256.New, password)
			mac.Write(u)
			u = mac.Sum(nil)
			for j := range acc {
				acc[j] ^= u[j]
			}
		}
		result = append(result, acc...)
	}
	return result[:length]
}

func randomToken() (string, error) {
	value := make([]byte, 32)
	if _, err := rand.Read(value); err != nil {
		return "", err
	}
	return hex.EncodeToString(value), nil
}

func (a *app) secureCookie(r *http.Request) bool {
	return r.TLS != nil || strings.EqualFold(r.Header.Get("X-Forwarded-Proto"), "https")
}

func (a *app) setCookie(w http.ResponseWriter, r *http.Request, name, value string, maxAge int) {
	http.SetCookie(w, &http.Cookie{Name: name, Value: value, Path: "/admin", MaxAge: maxAge,
		Expires: time.Now().Add(time.Duration(maxAge) * time.Second), HttpOnly: true,
		Secure: a.secureCookie(r), SameSite: http.SameSiteStrictMode})
}

func (a *app) clearCookie(w http.ResponseWriter, r *http.Request, name string) {
	a.setCookie(w, r, name, "", -1)
}

func (a *app) login(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet && r.Method != http.MethodPost {
		w.Header().Set("Allow", "GET, POST")
		http.Error(w, "仅支持 GET 或 POST", http.StatusMethodNotAllowed)
		return
	}
	if r.Method == http.MethodGet {
		if _, ok := a.session(r); ok {
			http.Redirect(w, r, "/admin/", http.StatusSeeOther)
			return
		}
		challenge, err := randomToken()
		if err != nil {
			http.Error(w, "登录暂不可用", 500)
			return
		}
		a.authMu.Lock()
		for token, expires := range a.loginChallenges {
			if !time.Now().Before(expires) {
				delete(a.loginChallenges, token)
			}
		}
		if len(a.loginChallenges) >= 5000 {
			a.authMu.Unlock()
			http.Error(w, "登录暂不可用，请稍后重试", http.StatusTooManyRequests)
			return
		}
		a.loginChallenges[challenge] = time.Now().Add(10 * time.Minute)
		a.authMu.Unlock()
		a.setCookie(w, r, loginCookieName, challenge, 600)
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		_ = loginPage.Execute(w, loginPageView{CSRF: challenge})
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, 4<<10)
	if err := r.ParseForm(); err != nil {
		http.Error(w, "提交内容过大或格式错误", http.StatusBadRequest)
		return
	}
	cookie, err := r.Cookie(loginCookieName)
	if err != nil || !a.consumeLoginChallenge(cookie.Value, r.PostForm.Get("csrf")) {
		a.renderLoginError(w, r, http.StatusForbidden, "页面已失效，请刷新后重试")
		return
	}
	username := strings.TrimSpace(r.PostForm.Get("username"))
	password := r.PostForm.Get("password")
	if len(username) > 32 || len(password) > 1024 {
		a.recordLoginFailure(r)
		a.renderLoginError(w, r, http.StatusUnauthorized, "账号或密码错误")
		return
	}
	key := a.loginKey(r)
	if a.loginLocked(key) {
		a.renderLoginError(w, r, http.StatusTooManyRequests, "尝试次数过多，请 15 分钟后再登录")
		return
	}
	account, err := a.store.Admin(username)
	passwordHash := a.dummyPasswordHash
	if err == nil && account != nil {
		passwordHash = account.PasswordHash
	}
	passwordOK := verifyPassword(password, passwordHash)
	if err != nil || account == nil || account.Disabled || !passwordOK {
		a.recordLoginFailure(r)
		a.renderLoginError(w, r, http.StatusUnauthorized, "账号或密码错误")
		return
	}
	a.clearLoginFailures(r)
	sid, err := randomToken()
	if err != nil {
		http.Error(w, "登录暂不可用", 500)
		return
	}
	csrf, err := randomToken()
	if err != nil {
		http.Error(w, "登录暂不可用", 500)
		return
	}
	a.authMu.Lock()
	a.sessions[sid] = adminSession{Username: account.Username, Role: account.Role, CSRF: csrf, Expires: time.Now().Add(sessionLifetime)}
	a.authMu.Unlock()
	a.clearCookie(w, r, loginCookieName)
	a.setCookie(w, r, sessionCookieName, sid, int(sessionLifetime.Seconds()))
	if a.bootstrapPath != "" {
		_ = os.Remove(a.bootstrapPath)
		a.bootstrapPath = ""
	}
	http.Redirect(w, r, "/admin/", http.StatusSeeOther)
}

func (a *app) consumeLoginChallenge(cookie, posted string) bool {
	a.authMu.Lock()
	defer a.authMu.Unlock()
	expires, ok := a.loginChallenges[cookie]
	delete(a.loginChallenges, cookie)
	return ok && time.Now().Before(expires) && len(cookie) == len(posted) && subtle.ConstantTimeCompare([]byte(cookie), []byte(posted)) == 1
}

func (a *app) renderLoginError(w http.ResponseWriter, r *http.Request, status int, message string) {
	challenge, _ := randomToken()
	a.authMu.Lock()
	a.loginChallenges[challenge] = time.Now().Add(10 * time.Minute)
	a.authMu.Unlock()
	a.setCookie(w, r, loginCookieName, challenge, 600)
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.WriteHeader(status)
	_ = loginPage.Execute(w, loginPageView{CSRF: challenge, Error: message})
}

func (a *app) session(r *http.Request) (adminSession, bool) {
	cookie, err := r.Cookie(sessionCookieName)
	if err != nil {
		return adminSession{}, false
	}
	a.authMu.Lock()
	defer a.authMu.Unlock()
	session, ok := a.sessions[cookie.Value]
	if !ok || !time.Now().Before(session.Expires) {
		delete(a.sessions, cookie.Value)
		return adminSession{}, false
	}
	return session, true
}

func (a *app) requireAuth(superOnly bool, next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		session, ok := a.session(r)
		if !ok {
			a.clearCookie(w, r, sessionCookieName)
			http.Redirect(w, r, "/admin/login", http.StatusSeeOther)
			return
		}
		if superOnly && session.Role != store.RoleSuperAdmin {
			http.Error(w, "仅超级管理员可操作", http.StatusForbidden)
			return
		}
		next.ServeHTTP(w, r)
	})
}

func (a *app) logout(w http.ResponseWriter, r *http.Request) {
	if !a.checkPost(w, r) {
		return
	}
	if cookie, err := r.Cookie(sessionCookieName); err == nil {
		a.authMu.Lock()
		delete(a.sessions, cookie.Value)
		a.authMu.Unlock()
	}
	a.clearCookie(w, r, sessionCookieName)
	http.Redirect(w, r, "/admin/login", http.StatusSeeOther)
}

func (a *app) currentSession(r *http.Request) adminSession {
	if session, ok := a.session(r); ok {
		return session
	}
	return adminSession{CSRF: a.csrf} // Allows isolated handler tests to supply a CSRF token.
}

func (a *app) loginKey(r *http.Request) string {
	if forwarded := net.ParseIP(strings.TrimSpace(r.Header.Get("X-Real-IP"))); forwarded != nil {
		return forwarded.String()
	}
	host, _, err := net.SplitHostPort(r.RemoteAddr)
	if err == nil {
		return host
	}
	return r.RemoteAddr
}

func (a *app) loginLocked(key string) bool {
	a.authMu.Lock()
	defer a.authMu.Unlock()
	state := a.loginAttempts[key]
	if state.Until.IsZero() || time.Now().After(state.Until) {
		delete(a.loginAttempts, key)
		return false
	}
	return state.Failures >= 5
}

func (a *app) recordLoginFailure(r *http.Request) {
	a.authMu.Lock()
	defer a.authMu.Unlock()
	key := a.loginKey(r)
	state := a.loginAttempts[key]
	if state.Until.IsZero() || time.Now().After(state.Until) {
		state = loginAttempt{Until: time.Now().Add(loginWindow)}
	}
	state.Failures++
	a.loginAttempts[key] = state
}

func (a *app) clearLoginFailures(r *http.Request) {
	a.authMu.Lock()
	delete(a.loginAttempts, a.loginKey(r))
	a.authMu.Unlock()
}

func constantTimeStringEqual(aValue, bValue string) bool {
	return len(aValue) == len(bValue) && subtle.ConstantTimeCompare([]byte(aValue), []byte(bValue)) == 1
}
