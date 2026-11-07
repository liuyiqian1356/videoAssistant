// Package store implements the license database. For this MVP it is a
// single JSON file guarded by an advisory file lock, which is enough
// throughput for a card-activation workload and needs no external
// dependency or database server. Swap this package out for Postgres/SQLite
// later without touching the API layer if volume grows.
package store

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"sync"
	"time"
)

type Plan string

const (
	Plan30Days   Plan = "30d"
	Plan365Days  Plan = "365d"
	PlanLifetime Plan = "lifetime"
)

// Duration returns the activation period for the plan. ok is false for a
// plan with no expiry (lifetime) or an unrecognized plan.
func (p Plan) Duration() (time.Duration, bool) {
	switch p {
	case Plan30Days:
		return 30 * 24 * time.Hour, true
	case Plan365Days:
		return 365 * 24 * time.Hour, true
	default:
		return 0, false
	}
}

type Status string

const (
	StatusUnused  Status = "unused"
	StatusActive  Status = "active"
	StatusRevoked Status = "revoked"
	StatusExpired Status = "expired"
)

type Card struct {
	BuiltinAI   *bool      `json:"builtin_ai,omitempty"`
	Code        string     `json:"code"`
	Plan        Plan       `json:"plan"`
	Status      Status     `json:"status"`
	MachineID   string     `json:"machine_id,omitempty"`
	CreatedAt   time.Time  `json:"created_at"`
	ActivatedAt *time.Time `json:"activated_at,omitempty"`
	ExpiresAt   *time.Time `json:"expires_at,omitempty"`
	Note        string     `json:"note,omitempty"`
}

type data struct {
	Cards map[string]*Card `json:"cards"`
}

type Store struct {
	path string
	mu   sync.Mutex
	d    data
}

var (
	ErrNotFound       = errors.New("card not found")
	ErrRevoked        = errors.New("card revoked")
	ErrExpired        = errors.New("card expired")
	ErrBoundElsewhere = errors.New("card bound to another device")
)

func Open(path string) (*Store, error) {
	s := &Store{path: path, d: data{Cards: map[string]*Card{}}}
	if err := s.load(); err != nil {
		return nil, err
	}
	return s, nil
}

func (s *Store) load() error {
	raw, err := os.ReadFile(s.path)
	if errors.Is(err, os.ErrNotExist) {
		return s.saveLocked()
	}
	if err != nil {
		return err
	}
	if len(raw) == 0 {
		return nil
	}
	return json.Unmarshal(raw, &s.d)
}

// withLock takes an OS-level advisory lock on a sibling .lock file so the
// long-running server process and one-off admin CLI invocations never
// clobber each other's writes, then reloads from disk before running fn so
// callers always see the latest state.
func (s *Store) withLock(fn func() error) error {
	lockPath := s.path + ".lock"
	deadline := time.Now().Add(5 * time.Second)
	for {
		f, err := os.OpenFile(lockPath, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o600)
		if err == nil {
			f.Close()
			break
		}
		if info, statErr := os.Stat(lockPath); statErr == nil && time.Since(info.ModTime()) > 5*time.Second {
			os.Remove(lockPath) // reclaim a lock left behind by a crashed process
			continue
		}
		if time.Now().After(deadline) {
			return fmt.Errorf("timed out waiting for store lock")
		}
		time.Sleep(20 * time.Millisecond)
	}
	defer os.Remove(lockPath)

	if err := s.load(); err != nil {
		return err
	}
	before, err := json.Marshal(s.d)
	if err != nil {
		return err
	}
	if err := fn(); err != nil {
		return err
	}
	after, err := json.Marshal(s.d)
	if err != nil {
		return err
	}
	if bytes.Equal(before, after) {
		return nil
	}
	return s.saveLocked()
}

func (s *Store) saveLocked() error {
	if err := os.MkdirAll(filepath.Dir(s.path), 0o755); err != nil {
		return err
	}
	raw, err := json.MarshalIndent(s.d, "", "  ")
	if err != nil {
		return err
	}
	tmp := s.path + ".tmp"
	if err := os.WriteFile(tmp, raw, 0o600); err != nil {
		return err
	}
	return os.Rename(tmp, s.path)
}

func refreshExpiry(c *Card) {
	if c.Status == StatusActive && c.ExpiresAt != nil && time.Now().UTC().After(*c.ExpiresAt) {
		c.Status = StatusExpired
	}
}

// Generate creates n new unused cards for the given plan and returns their
// codes. codeFn produces one random human-typable code per call.
func (s *Store) Generate(plan Plan, n int, note string, codeFn func() string, builtinAI ...bool) ([]string, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	var codes []string
	enabled := len(builtinAI) > 0 && builtinAI[0]
	err := s.withLock(func() error {
		for i := 0; i < n; i++ {
			var code string
			for attempt := 0; ; attempt++ {
				code = codeFn()
				if _, exists := s.d.Cards[code]; !exists {
					break
				}
				if attempt > 10 {
					return fmt.Errorf("could not generate a unique code after 10 attempts")
				}
			}
			s.d.Cards[code] = &Card{
				Code:      code,
				BuiltinAI: &enabled,
				Plan:      plan,
				Status:    StatusUnused,
				CreatedAt: time.Now().UTC(),
				Note:      note,
			}
			codes = append(codes, code)
		}
		return nil
	})
	return codes, err
}

func (s *Store) Revoke(code string) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.withLock(func() error {
		c, ok := s.d.Cards[code]
		if !ok {
			return ErrNotFound
		}
		c.Status = StatusRevoked
		return nil
	})
}

func (s *Store) List() ([]*Card, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	var out []*Card
	err := s.withLock(func() error {
		for _, c := range s.d.Cards {
			refreshExpiry(c)
			cp := *c
			out = append(out, &cp)
		}
		return nil
	})
	return out, err
}

// Redeem activates an unused card for machineID, or confirms an existing
// activation when the same machineID redeems again (e.g. after a
// reinstall). It returns a copy of the card's state after the operation.
func (s *Store) Redeem(code, machineID string) (*Card, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	var result *Card
	err := s.withLock(func() error {
		c, ok := s.d.Cards[code]
		if !ok {
			return ErrNotFound
		}
		refreshExpiry(c)
		switch c.Status {
		case StatusRevoked:
			return ErrRevoked
		case StatusExpired:
			return ErrExpired
		case StatusActive:
			if c.MachineID != "" && c.MachineID != machineID {
				return ErrBoundElsewhere
			}
			c.MachineID = machineID
		case StatusUnused:
			now := time.Now().UTC()
			c.MachineID = machineID
			c.Status = StatusActive
			c.ActivatedAt = &now
			if d, ok := c.Plan.Duration(); ok {
				exp := now.Add(d)
				c.ExpiresAt = &exp
			}
		}
		cp := *c
		result = &cp
		return nil
	})
	return result, err
}

// RebindMachine changes an active card's device without resetting its term.
func (s *Store) RebindMachine(code, oldID, newID string) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.withLock(func() error {
		c, ok := s.d.Cards[code]
		if !ok {
			return ErrNotFound
		}
		refreshExpiry(c)
		if c.Status == StatusRevoked {
			return ErrRevoked
		}
		if c.Status == StatusExpired {
			return ErrExpired
		}
		if c.Status != StatusActive || oldID == "" || c.MachineID != oldID {
			return ErrBoundElsewhere
		}
		c.MachineID = newID
		return nil
	})
}

// Lookup returns the current card state by code, promoting it to "expired"
// first if its expiry has passed.
func (s *Store) Lookup(code string) (*Card, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	var result *Card
	err := s.withLock(func() error {
		c, ok := s.d.Cards[code]
		if !ok {
			return ErrNotFound
		}
		refreshExpiry(c)
		cp := *c
		result = &cp
		return nil
	})
	return result, err
}

// Legacy cards retain their former AI access. Every newly generated card has an explicit flag.
func (c *Card) CanUseBuiltinAI() bool { return c.BuiltinAI == nil || *c.BuiltinAI }
func (s *Store) SetBuiltinAI(code string, enabled bool) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.withLock(func() error {
		c, ok := s.d.Cards[code]
		if !ok {
			return ErrNotFound
		}
		c.BuiltinAI = &enabled
		return nil
	})
}
