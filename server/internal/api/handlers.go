// Package api implements the two HTTP endpoints the client talks to:
// POST /api/redeem  - first-time activation of a card on a machine
// POST /api/verify   - opportunistic background re-check of an existing
//
//	activation (can report revoked/expired)
package api

import (
	"encoding/json"
	"log"
	"net"
	"net/http"
	"regexp"
	"strings"
	"sync"
	"time"

	"license-mvp/server/internal/license"
	"license-mvp/server/internal/store"
)

type Server struct {
	AIConfigPath string
	Store        *store.Store
	Signer       *license.Signer

	limiterMu sync.Mutex
	limiters  map[string]*bucket
}

type bucket struct {
	count      int
	windowFrom time.Time
}

func New(st *store.Store, signer *license.Signer) *Server {
	return &Server{Store: st, Signer: signer, limiters: map[string]*bucket{}}
}

// allow implements a fixed-window rate limit (max requests per window per
// key). It is intentionally simple -- enough to blunt card-guessing brute
// force without a third-party dependency; put this behind Caddy/Nginx's own
// rate limiting too in production if you expect abuse at scale.
func (s *Server) allow(key string, max int, window time.Duration) bool {
	s.limiterMu.Lock()
	defer s.limiterMu.Unlock()
	now := time.Now()
	b, ok := s.limiters[key]
	if !ok || now.Sub(b.windowFrom) > window {
		s.limiters[key] = &bucket{count: 1, windowFrom: now}
		return true
	}
	if b.count >= max {
		return false
	}
	b.count++
	return true
}

func clientIP(r *http.Request) string {
	if xf := r.Header.Get("X-Forwarded-For"); xf != "" {
		return strings.TrimSpace(strings.Split(xf, ",")[0])
	}
	host, _, err := net.SplitHostPort(r.RemoteAddr)
	if err != nil {
		return r.RemoteAddr
	}
	return host
}

var (
	cardCodeRe  = regexp.MustCompile(`^[A-Z0-9-]{8,40}$`)
	machineIDRe = regexp.MustCompile(`^[a-f0-9]{16,64}$`)
)

func normalizeCard(raw string) string {
	return strings.ToUpper(strings.TrimSpace(raw))
}

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

type redeemRequest struct {
	Card      string `json:"card"`
	MachineID string `json:"machine_id"`
}

type redeemResponse struct {
	OK      bool   `json:"ok"`
	Token   string `json:"token,omitempty"`
	Message string `json:"message"`
}

func (s *Server) Redeem(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed, redeemResponse{OK: false, Message: "method not allowed"})
		return
	}
	if !s.allow("redeem:"+clientIP(r), 10, time.Minute) {
		writeJSON(w, http.StatusTooManyRequests, redeemResponse{OK: false, Message: "请求过于频繁，请稍后再试"})
		return
	}
	var req redeemRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, redeemResponse{OK: false, Message: "请求格式错误"})
		return
	}
	code := normalizeCard(req.Card)
	machineID := strings.ToLower(strings.TrimSpace(req.MachineID))
	if !cardCodeRe.MatchString(code) || !machineIDRe.MatchString(machineID) {
		writeJSON(w, http.StatusBadRequest, redeemResponse{OK: false, Message: "参数格式错误"})
		return
	}

	card, err := s.Store.Redeem(code, machineID)
	switch err {
	case nil:
		token, signErr := s.Signer.Sign(license.Claims{Card: card.Code, MachineID: machineID, ExpiresAt: card.ExpiresAt})
		if signErr != nil {
			log.Printf("sign error: %v", signErr)
			writeJSON(w, http.StatusInternalServerError, redeemResponse{OK: false, Message: "服务器内部错误"})
			return
		}
		log.Printf("redeem ok card=%s machine=%s ip=%s", code, machineID, clientIP(r))
		writeJSON(w, http.StatusOK, redeemResponse{OK: true, Token: token, Message: "激活成功"})
	case store.ErrNotFound:
		writeJSON(w, http.StatusOK, redeemResponse{OK: false, Message: "卡密不存在"})
	case store.ErrRevoked:
		writeJSON(w, http.StatusOK, redeemResponse{OK: false, Message: "卡密已被吊销"})
	case store.ErrExpired:
		writeJSON(w, http.StatusOK, redeemResponse{OK: false, Message: "卡密已过期"})
	case store.ErrBoundElsewhere:
		writeJSON(w, http.StatusOK, redeemResponse{OK: false, Message: "该卡密已在其他设备激活"})
	default:
		log.Printf("redeem error: %v", err)
		writeJSON(w, http.StatusInternalServerError, redeemResponse{OK: false, Message: "服务器内部错误，请稍后重试"})
	}
}

type verifyRequest struct {
	MachineID string `json:"machine_id"`
	Token     string `json:"token"`
}

type verifyResponse struct {
	Status string `json:"status"` // ok | revoked | expired | invalid
	Token  string `json:"token,omitempty"`
}

func (s *Server) Verify(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed, verifyResponse{Status: "invalid"})
		return
	}
	if !s.allow("verify:"+clientIP(r), 60, time.Minute) {
		writeJSON(w, http.StatusTooManyRequests, verifyResponse{Status: "invalid"})
		return
	}
	var req verifyRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, verifyResponse{Status: "invalid"})
		return
	}
	machineID := strings.ToLower(strings.TrimSpace(req.MachineID))
	claims, err := s.Signer.Verify(req.Token)
	if err != nil || claims.MachineID != machineID {
		writeJSON(w, http.StatusOK, verifyResponse{Status: "invalid"})
		return
	}

	card, err := s.Store.Lookup(claims.Card)
	if err != nil {
		writeJSON(w, http.StatusOK, verifyResponse{Status: "invalid"})
		return
	}
	if card.MachineID != machineID {
		// token's machine matches, but the card has since been bound to a
		// different one (e.g. an admin manually reassigned it) -- treat as
		// invalid rather than trusting the stale token.
		writeJSON(w, http.StatusOK, verifyResponse{Status: "invalid"})
		return
	}

	switch card.Status {
	case store.StatusRevoked:
		writeJSON(w, http.StatusOK, verifyResponse{Status: "revoked"})
	case store.StatusExpired:
		writeJSON(w, http.StatusOK, verifyResponse{Status: "expired"})
	default:
		newToken, signErr := s.Signer.Sign(license.Claims{Card: card.Code, MachineID: machineID, ExpiresAt: card.ExpiresAt})
		if signErr != nil {
			writeJSON(w, http.StatusOK, verifyResponse{Status: "ok"})
			return
		}
		writeJSON(w, http.StatusOK, verifyResponse{Status: "ok", Token: newToken})
	}
}
