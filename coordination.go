package main

import (
	"bytes"
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"slices"
)

// Only a turn explicitly assigned to the goal's coordinator can produce a
// proposal. The same JSON returned by any specialist is ordinary result data.
type proposal struct {
	Action      string `json:"action"`
	Reason      string `json:"reason,omitempty"`
	Capability  string `json:"capability,omitempty"`
	Instruction string `json:"instruction,omitempty"`
	Risk        string `json:"risk,omitempty"`
	Message     string `json:"message,omitempty"`
}

func parseProposal(data []byte) (proposal, error) {
	var p proposal
	invalid := requestError{400, "expected a delegate, ask or report proposal"}
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.DisallowUnknownFields()
	if dec.Decode(&p) != nil {
		return p, invalid
	}
	switch p.Action {
	case "delegate":
		if !validText(p.Reason, 2048) || !validText(p.Capability, 128) || p.Capability == "coordinate" ||
			!validText(p.Instruction, 4096) || p.Message != "" {
			return p, invalid
		}
		switch p.Risk {
		case "routine", "budget", "permission", "direction", "external", "irreversible":
		default:
			return p, invalid
		}
	case "ask", "report":
		if !validText(p.Message, 4096) || p.Capability != "" || p.Instruction != "" || p.Risk != "" || p.Reason != "" {
			return p, invalid
		}
	default:
		return p, invalid
	}
	return p, nil
}

// Keep the coordinator's context local to one goal. The newest eight entries
// are ordered chronologically. The full history remains in PostgreSQL.
const briefSQL = `SELECT $2::jsonb || jsonb_build_object('context',jsonb_build_object(
    'title',g.title,'constraints',g.constraints,'kind',g.kind,'priority',g.priority,
    'auto_capabilities',g.auto_capabilities,'auto_remaining',g.auto_limit-g.auto_used,
    'capabilities',coalesce((SELECT jsonb_agg(DISTINCT cap ORDER BY cap)
        FROM bots b CROSS JOIN LATERAL unnest(b.capabilities) cap
        WHERE b.status='ready' AND cap<>'coordinate' AND (cardinality(g.worker_ids)=0 OR b.id=ANY(g.worker_ids))
        AND (NOT $3 OR b.credential_hash IS NOT NULL)),'[]'::jsonb),
    'history',coalesce((SELECT jsonb_agg(to_jsonb(entry) ORDER BY entry.id) FROM (
        SELECT i.id,i.source_item_id,i.kind,i.capability,i.instruction,i.reason,i.state,i.result,
            d.status AS decision,d.message AS reply,
            (SELECT r.message FROM recoveries r JOIN attempts a ON a.id=r.attempt_id
             WHERE a.item_id=i.id AND r.action='skip') AS skipped_because
        FROM items i LEFT JOIN decisions d ON d.item_id=i.id
        WHERE i.goal_id=g.id AND i.state IN ('completed','cancelled','blocked')
        ORDER BY i.id DESC LIMIT 8
    ) entry),'[]'::jsonb))) FROM goals g WHERE g.id=$1`

func (s service) claim(ctx context.Context, botID int64) (json.RawMessage, error) {
	var job json.RawMessage
	err := s.withBotLock(ctx, botID, func(tx *sql.Tx) error {
		if err := lockPolicy(ctx, tx, botID); err != nil {
			return err
		}
		// A 204 is a successful poll. Commit this throttled observation even
		// when idle. It is advisory and never gates a grant or extension.
		if _, err := tx.ExecContext(ctx, `UPDATE bots SET last_poll_at=statement_timestamp()
            WHERE id=$1 AND status='ready'
              AND (last_poll_at IS NULL OR last_poll_at<statement_timestamp()-interval '15 seconds')`, botID); err != nil {
			return err
		}
		var goalID int64
		var kind string
		err := tx.QueryRowContext(ctx, claimSQL, botID, s.lease.Milliseconds()).Scan(&goalID, &kind, &job)
		if errors.Is(err, sql.ErrNoRows) {
			return nil
		}
		if err != nil || kind != "coordination" {
			return err
		}
		return tx.QueryRowContext(ctx, briefSQL, goalID, string(job), s.admin != "").Scan(&job)
	})
	if err == nil && job == nil {
		return nil, sql.ErrNoRows
	}
	return job, err
}

func queueTurn(ctx context.Context, tx *sql.Tx, goalID int64, source any, instruction, reason string) error {
	_, err := tx.ExecContext(ctx, `INSERT INTO items(goal_id,source_item_id,kind,capability,instruction,reason,max_attempts)
        VALUES($1,$2,'coordination','coordinate',$3,$4,3)`, goalID, source, instruction, reason)
	return err
}

func delegate(ctx context.Context, tx *sql.Tx, goalID, source int64, p proposal, attempts int) error {
	_, err := tx.ExecContext(ctx, `INSERT INTO items(goal_id,source_item_id,capability,instruction,reason,max_attempts,approved)
        VALUES($1,$2,$3,$4,$5,$6,$7)`, goalID, source, p.Capability, p.Instruction, p.Reason, attempts, attempts == 1)
	return err
}

func (p proposal) reviewReason(g goalState) string {
	switch {
	case p.Risk != "routine":
		return "Declared risk: " + p.Risk
	case !slices.Contains(g.Auto, p.Capability):
		return "Capability outside the goal allowlist"
	case g.Used >= g.Limit:
		return "Automatic step limit reached"
	default:
		return ""
	}
}

func applyProposal(ctx context.Context, tx *sql.Tx, g goalState, itemID int64, p proposal) error {
	kind, reason := "question", p.Message
	switch p.Action {
	case "report":
		return nil // The goal remains active until explicitly closed.
	case "delegate":
		kind, reason = "approval", p.reviewReason(g)
		if reason == "" {
			var guarded bool
			if err := tx.QueryRowContext(ctx, "SELECT $1=ANY(review_capabilities) FROM workspace_policy", p.Capability).Scan(&guarded); err != nil {
				return err
			}
			if guarded {
				reason = "Approval required by workspace policy"
			}
		}
		if reason == "" {
			if _, err := tx.ExecContext(ctx, "UPDATE goals SET auto_used=auto_used+1 WHERE id=$1", g.ID); err != nil {
				return err
			}
			return delegate(ctx, tx, g.ID, itemID, p, 3)
		}
	}
	_, err := tx.ExecContext(ctx, "INSERT INTO decisions(item_id,kind,reason) VALUES($1,$2,$3)", itemID, kind, reason)
	return err
}

// Completion, the attempt timestamp and either a successor or an inbox
// decision commit together. No in-memory callback must survive a restart.
func (s service) complete(ctx context.Context, id int64, c Completion) error {
	return s.transaction(ctx, func(tx *sql.Tx) error {
		var goalID int64
		var kind string
		if err := tx.QueryRowContext(ctx, `SELECT goal_id,kind FROM items
            WHERE id=$1 AND bot_id=$2 AND token::text=$3 AND state='leased' AND expires_at>clock_timestamp()`,
			id, c.BotID, c.Token).Scan(&goalID, &kind); err != nil {
			return err
		}
		g, err := lockGoal(ctx, tx, goalID)
		if err != nil {
			return err
		}
		var p proposal
		state := "completed"
		if g.Coordinator.Valid && len(c.Result) > 16384 {
			return requestError{400, "coordinated results must fit in 16384 bytes"}
		}
		if c.Outcome != "" && c.Outcome != "blocked" {
			return requestError{400, "unknown outcome"}
		}
		if c.Outcome == "blocked" {
			if kind != "work" || !g.Coordinator.Valid {
				return requestError{409, "only a delegated step can report a blocker"}
			}
			var blocker struct {
				Message string `json:"message"`
			}
			decoder := json.NewDecoder(bytes.NewReader(c.Result))
			decoder.DisallowUnknownFields()
			if decoder.Decode(&blocker) != nil || !validText(blocker.Message, 2048) {
				return requestError{400, "expected a blocker message"}
			}
			c.Result, err = json.Marshal(blocker)
			if err != nil {
				return err
			}
			state = "blocked"
		}
		if kind == "coordination" {
			if !g.Coordinator.Valid || (g.Coordinator.Int64 != c.BotID && (!g.Backup.Valid || g.Backup.Int64 != c.BotID)) {
				return sql.ErrNoRows
			}
			p, err = parseProposal(c.Result)
			if err != nil {
				return err
			}
			// Persist the exact, validated decision that the controller uses.
			c.Result, err = json.Marshal(p)
			if err != nil {
				return err
			}
		}
		err = tx.QueryRowContext(ctx, completeSQL, id, c.BotID, c.Token, string(c.Result), state).Scan(&kind)
		if err != nil || !g.Coordinator.Valid {
			return err
		}
		if kind == "coordination" {
			return applyProposal(ctx, tx, g, id, p)
		}
		if state == "blocked" {
			return queueTurn(ctx, tx, g.ID, id,
				"Review the specialist's blocker. Check for prior effects before proposing further work. Ask the owner if a decision is needed.",
				"Specialist reported a blocker")
		}
		return queueTurn(ctx, tx, g.ID, id, "Review the specialist's result and choose the next action.", "Specialist completed work")
	})
}

// Resolve an immutable proposal under its goal lock. Reading the decision
// after the lock also handles a simultaneous close or another answer.
func (s service) resolve(ctx context.Context, id int64, action, message string) error {
	return s.transaction(ctx, func(tx *sql.Tx) error {
		var goalID int64
		err := tx.QueryRowContext(ctx, `SELECT i.goal_id FROM decisions d JOIN items i ON i.id=d.item_id
            WHERE d.id=$1`, id).Scan(&goalID)
		if err != nil {
			return err
		}
		g, err := lockGoal(ctx, tx, goalID)
		if err != nil {
			return err
		}
		if g.Status != "active" {
			return requestError{409, "goal is not active"}
		}
		var source int64
		var kind string
		var raw json.RawMessage
		err = tx.QueryRowContext(ctx, `SELECT d.item_id,d.kind,i.result FROM decisions d JOIN items i ON i.id=d.item_id
            WHERE d.id=$1 AND d.status='pending' FOR UPDATE OF d`, id).Scan(&source, &kind, &raw)
		if errors.Is(err, sql.ErrNoRows) {
			return requestError{409, "decision is no longer pending"}
		}
		if err != nil {
			return err
		}
		if (kind == "question") != (action == "answer") {
			return requestError{409, "action does not match decision kind"}
		}
		status := map[string]string{"approve": "approved", "reject": "rejected", "answer": "answered"}[action]
		if _, err = tx.ExecContext(ctx, `UPDATE decisions SET status=$2,message=$3,resolved_at=clock_timestamp()
            WHERE id=$1`, id, status, message); err != nil {
			return err
		}
		if action == "approve" {
			p, err := parseProposal(raw)
			if err != nil {
				return err
			}
			return delegate(ctx, tx, goalID, source, p, 1)
		}
		return queueTurn(ctx, tx, goalID, source, message, "User "+status)
	})
}
