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
	Action      string     `json:"action"`
	Reason      string     `json:"reason,omitempty"`
	Capability  string     `json:"capability,omitempty"`
	Instruction string     `json:"instruction,omitempty"`
	Risk        string     `json:"risk,omitempty"`
	Message     string     `json:"message,omitempty"`
	Tasks       []proposal `json:"tasks,omitempty"`
	Plan        []string   `json:"plan,omitempty"`
}

func parseProposal(data []byte) (proposal, error) {
	var p proposal
	invalid := requestError{400, "expected a delegate, parallel, ask or report proposal"}
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.DisallowUnknownFields()
	if dec.Decode(&p) != nil || len(p.Plan) > 12 || (p.Action != "parallel" && len(p.Tasks) > 0) {
		return p, invalid
	}
	for _, step := range p.Plan {
		if !validText(step, 512) {
			return p, invalid
		}
	}
	switch p.Action {
	case "parallel":
		if len(p.Tasks) < 2 || len(p.Tasks) > 6 || !validText(p.Reason, 2048) || p.Capability != "" || p.Instruction != "" || p.Message != "" || p.Risk != "" {
			return p, invalid
		}
		for _, task := range p.Tasks {
			if task.Action != "delegate" || len(task.Plan) != 0 || len(task.Tasks) != 0 {
				return p, invalid
			}
			raw, err := json.Marshal(task)
			if err != nil {
				return p, invalid
			}
			if _, err := parseProposal(raw); err != nil {
				return p, invalid
			}
		}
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
    'success_criteria',g.success_criteria,'target_at',g.target_at,
    'round_request',(SELECT instruction FROM items WHERE goal_id=g.id AND kind='coordination'
         AND id>coalesce((SELECT max(id) FROM items WHERE goal_id=g.id AND kind='coordination' AND result->>'action'='report'),0)
         ORDER BY id LIMIT 1),
    'round_steps',coalesce((SELECT jsonb_object_agg(capability,n) FROM (
        SELECT capability,count(*) AS n FROM items WHERE goal_id=g.id AND kind='work' AND state IN ('completed','blocked','cancelled')
          AND id>coalesce((SELECT max(id) FROM items WHERE goal_id=g.id AND kind='coordination' AND result->>'action'='report'),0)
        GROUP BY capability) counts),'{}'::jsonb),
    'last_report',(SELECT result->>'message' FROM items WHERE goal_id=g.id AND kind='coordination'
        AND result->>'action'='report' ORDER BY id DESC LIMIT 1),
    'plan',coalesce((SELECT result->'plan' FROM items WHERE goal_id=g.id AND kind='coordination'
        AND result ? 'plan' ORDER BY id DESC LIMIT 1),'[]'::jsonb),
    'auto_capabilities',g.auto_capabilities,'auto_remaining',g.auto_limit-g.auto_used,
    'capabilities',coalesce((SELECT jsonb_agg(DISTINCT cap ORDER BY cap)
        FROM bots b CROSS JOIN LATERAL unnest(b.capabilities) cap
        WHERE b.status='ready' AND cap<>'coordinate' AND (b.id=ANY(g.worker_ids) OR (NOT b.connector AND cardinality(g.worker_ids)=0))
        AND (NOT $3 OR b.credential_hash IS NOT NULL)),'[]'::jsonb),
    'history',coalesce((SELECT jsonb_agg(to_jsonb(entry) ORDER BY entry.id) FROM (
        SELECT i.id,i.source_item_id,i.kind,i.capability,i.instruction,i.reason,i.state,i.result,i.branch_index,
            i.bot_id,
            (SELECT to_jsonb(r) FROM item_reviews r WHERE r.item_id=i.id) AS review,
            d.status AS decision,d.message AS reply,
            (SELECT r.message FROM recoveries r JOIN attempts a ON a.id=r.attempt_id
             WHERE a.item_id=i.id AND r.action='skip') AS skipped_because
        FROM items i LEFT JOIN decisions d ON d.item_id=i.id
        WHERE i.goal_id=g.id AND i.state IN ('completed','cancelled','blocked')
        ORDER BY i.id DESC LIMIT 8
    ) entry),'[]'::jsonb))) FROM goals g WHERE g.id=$1`

func (s service) claim(ctx context.Context, botID int64) (json.RawMessage, error) {
	if err := s.dispatchDue(ctx, botID); err != nil {
		return nil, err
	}
	return s.acquire(ctx, botID, nil)
}

// A connector request has an idempotency key and returns a projection of
// the assignment. Both entry points use the same locked, priced grant.
func (s service) acquire(ctx context.Context, botID int64, requestHash []byte) (json.RawMessage, error) {
	var job json.RawMessage
	err := s.withBotLock(ctx, botID, func(tx *sql.Tx) error {
		if err := lockPolicy(ctx, tx, botID, requestHash != nil); err != nil {
			return err
		}
		// A 204 is a successful poll. Commit this throttled observation even
		// when idle. It is advisory and never gates a grant or extension.
		if _, err := tx.ExecContext(ctx, `UPDATE bots SET last_poll_at=statement_timestamp()
            WHERE id=$1 AND status='ready'
              AND (last_poll_at IS NULL OR last_poll_at<statement_timestamp()-interval '15 seconds')`, botID); err != nil {
			return err
		}
		if requestHash != nil {
			var err error
			job, err = connectorAssignment(ctx, tx, botID, requestHash)
			if !errors.Is(err, sql.ErrNoRows) {
				return err
			}
		}
		var goalID int64
		var kind string
		err := tx.QueryRowContext(ctx, claimSQL, botID, s.lease.Milliseconds()).Scan(&goalID, &kind, &job)
		if errors.Is(err, sql.ErrNoRows) {
			return nil
		}
		if err != nil {
			return err
		}
		if requestHash != nil {
			if _, err = tx.ExecContext(ctx, `INSERT INTO connector_claims(attempt_id,bot_id,request_hash,finish_by)
				SELECT id,bot_id,$3,claimed_at+interval '5 minutes' FROM attempts
				WHERE id=($1::jsonb->>'attempt_id')::bigint AND bot_id=$2`, string(job), botID, requestHash); err != nil {
				return err
			}
			// Do not attach or acknowledge private mail, memory or files.
			job, err = connectorAssignment(ctx, tx, botID, requestHash)
			return err
		}
		if kind == "coordination" {
			if err = tx.QueryRowContext(ctx, briefSQL, goalID, string(job), s.admin != "").Scan(&job); err != nil {
				return err
			}
		}
		return tx.QueryRowContext(ctx, deliverySQL, goalID, botID, string(job)).Scan(&job)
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

func (p proposal) assignments() []proposal {
	if p.Action == "parallel" {
		return p.Tasks
	}
	return []proposal{p}
}

func delegate(ctx context.Context, tx *sql.Tx, goalID, source int64, p proposal, attempts int) error {
	for idx, task := range p.assignments() {
		branch := 0
		if p.Action == "parallel" {
			branch = idx + 1
		}
		_, err := tx.ExecContext(ctx, `INSERT INTO items(goal_id,source_item_id,capability,instruction,reason,max_attempts,approved,branch_index)
			VALUES($1,$2,$3,$4,$5,$6,$7,$8)`, goalID, source, task.Capability, task.Instruction, task.Reason, attempts, attempts == 1, branch)
		if err != nil {
			return err
		}
	}
	return nil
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
	case "delegate", "parallel":
		kind, reason = "approval", ""
		for _, task := range p.assignments() {
			if reason = task.reviewReason(g); reason != "" {
				break
			}
			var guarded bool
			if err := tx.QueryRowContext(ctx, "SELECT $1=ANY(review_capabilities) FROM workspace_policy", task.Capability).Scan(&guarded); err != nil {
				return err
			}
			if guarded {
				reason = "Approval required by workspace policy"
				break
			}
		}
		n := len(p.assignments())
		if reason == "" && g.Used+n > g.Limit {
			reason = "Automatic step limit reached"
		}
		if reason == "" {
			if _, err := tx.ExecContext(ctx, "UPDATE goals SET auto_used=auto_used+$2 WHERE id=$1", g.ID, n); err != nil {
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
		if err != nil {
			return err
		}
		if c.Handoff != nil {
			if kind != "work" || state != "completed" {
				return requestError{400, "only successful specialist work may include a handoff"}
			}
			if err = s.saveHandoff(ctx, tx, g, id, c.BotID, *c.Handoff); err != nil {
				return err
			}
		}
		if err = ackDelivered(ctx, tx, id, c.BotID); err != nil || !g.Coordinator.Valid {
			return err
		}
		if kind == "coordination" {
			return applyProposal(ctx, tx, g, id, p)
		}
		if state == "blocked" {
			return afterWork(ctx, tx, g.ID, id,
				"Review the specialist's blocker. Check for prior effects before proposing further work. Ask the owner if a decision is needed.",
				"Specialist reported a blocker")
		}
		return afterWork(ctx, tx, g.ID, id, "Review the specialist's result and choose the next action.", "Specialist completed work")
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
