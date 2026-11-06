// Package license signs and verifies compact activation tokens. It is a
// hand-rolled HMAC token (same idea as a JWT, fewer moving parts and no
// external dependency) so the client can present proof of a past
// successful /api/redeem without the server needing a session store.
package license

import (
	"crypto/hmac"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/base64"
	"encoding/json"
	"errors"
	"strings"
	"time"
)

type Claims struct {
	Card      string     `json:"c"`
	MachineID string     `json:"m"`
	ExpiresAt *time.Time `json:"e,omitempty"`
	IssuedAt  time.Time  `json:"i"`
}

var ErrInvalidToken = errors.New("invalid token")

type Signer struct {
	secret []byte
}

func NewSigner(secret []byte) *Signer {
	return &Signer{secret: secret}
}

func (s *Signer) Sign(c Claims) (string, error) {
	c.IssuedAt = time.Now().UTC()
	payload, err := json.Marshal(c)
	if err != nil {
		return "", err
	}
	p := base64.RawURLEncoding.EncodeToString(payload)
	sig := s.sign(p)
	return p + "." + base64.RawURLEncoding.EncodeToString(sig), nil
}

func (s *Signer) sign(payload string) []byte {
	mac := hmac.New(sha256.New, s.secret)
	mac.Write([]byte(payload))
	return mac.Sum(nil)
}

func (s *Signer) Verify(token string) (Claims, error) {
	var out Claims
	idx := strings.LastIndexByte(token, '.')
	if idx < 0 {
		return out, ErrInvalidToken
	}
	p, sigPart := token[:idx], token[idx+1:]

	got, err := base64.RawURLEncoding.DecodeString(sigPart)
	if err != nil {
		return out, ErrInvalidToken
	}
	want := s.sign(p)
	if subtle.ConstantTimeCompare(want, got) != 1 {
		return out, ErrInvalidToken
	}

	payload, err := base64.RawURLEncoding.DecodeString(p)
	if err != nil {
		return out, ErrInvalidToken
	}
	if err := json.Unmarshal(payload, &out); err != nil {
		return out, ErrInvalidToken
	}
	return out, nil
}
