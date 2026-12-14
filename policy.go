package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"net/http"

	"github.com/lib/pq"
)

func validLimit(v int64) bool { return v >= 0 && v <= 1_000_000_000_000 }

func audit(ctx context.Context, tx *sql.Tx, event string, id any, detail any) error {
	raw, err := json.Marshal(detail)
	if err != nil {
		return err
	}
	_, err = tx.ExecContext(ctx, "INSERT INTO audit_events(event,subject_id,detail) VALUES($1,$2,$3::jsonb)", event, id, string(raw))
	return err
}

// Free claims need a shared lock against an emergency stop. Paid claims
// serialize before the next statement reads the committed daily ledger.
func lockPolicy(ctx context.Context, tx *sql.Tx, botID int64, connector bool) error {
	var price int32
	// Recheck the role under the bot lock even on an idempotent replay.
	if err := tx.QueryRowContext(ctx, `SELECT cost_units FROM bots WHERE id=$1 AND connector=$2
		AND (NOT connector OR status='ready')`, botID, connector).Scan(&price); err != nil {
		return err
	}
	q := "SELECT id FROM workspace_policy WHERE id=1 FOR SHARE"
	if price > 0 {
		q = "SELECT id FROM workspace_policy WHERE id=1 FOR NO KEY UPDATE"
	}
	_, err := tx.ExecContext(ctx, q)
	return err
}

// Preserve the attempt and its acquisition charge. Cutting a lease short
// cannot reverse effects outside the service.
func fenceLeases(ctx context.Context, tx *sql.Tx, bot any) error {
	_, err := tx.ExecContext(ctx, `WITH stopped AS (
        UPDATE items SET token=NULL,expires_at=clock_timestamp()
        WHERE state='leased' AND expires_at>clock_timestamp() AND ($1::bigint IS NULL OR bot_id=$1)
        RETURNING id,expires_at
    ) UPDATE attempts a SET expires_at=s.expires_at FROM stopped s
      WHERE a.id=(SELECT max(id) FROM attempts WHERE item_id=s.id)`, bot)
	return err
}

func (s service) editPolicy(w http.ResponseWriter, r *http.Request) {
	var in struct {
		Stop   *bool           `json:"stopped,omitempty"`
		Limit  *int64          `json:"daily_limit_units,omitempty"`
		Review *pq.StringArray `json:"review_capabilities,omitempty"`
	}
	if !decode(r, w, &in) || (in.Stop == nil && in.Limit == nil && in.Review == nil) ||
		(in.Limit != nil && !validLimit(*in.Limit)) {
		bad(w)
		return
	}
	if in.Review != nil {
		for _, cap := range *in.Review {
			if cap == "coordinate" || !validText(cap, 128) {
				bad(w)
				return
			}
		}
	}
	ctx := r.Context()
	err := s.transaction(ctx, func(tx *sql.Tx) error {
		_, err := tx.ExecContext(ctx, `UPDATE workspace_policy SET stopped=coalesce($1,stopped),
            daily_limit_units=coalesce($2,daily_limit_units),review_capabilities=coalesce($3::text[],review_capabilities)
            WHERE id=1`, in.Stop, in.Limit, in.Review)
		if err != nil {
			return err
		}
		if in.Stop != nil && *in.Stop {
			if err = fenceLeases(ctx, tx, nil); err != nil {
				return err
			}
		}
		return audit(ctx, tx, "policy.changed", nil, in)
	})
	if !failure(w, err) {
		w.WriteHeader(204)
	}
}

func (s service) editBot(w http.ResponseWriter, r *http.Request) {
	id, ok := pathID(w, r)
	if !ok {
		return
	}
	var in struct {
		Revoke bool   `json:"revoke,omitempty"`
		Cost   *int32 `json:"cost_units,omitempty"`
		Status string `json:"status,omitempty"`
	}
	if !decode(r, w, &in) || (!in.Revoke && in.Cost == nil && in.Status == "") ||
		(in.Cost != nil && *in.Cost < 0) || (in.Status != "" && in.Status != "ready" && in.Status != "offline") ||
		(in.Revoke && (in.Cost != nil || in.Status != "")) {
		bad(w)
		return
	}
	ctx := r.Context()
	err := s.withBotLock(ctx, id, func(tx *sql.Tx) error {
		res, err := tx.ExecContext(ctx, `UPDATE bots SET cost_units=coalesce($2,cost_units),
            status=CASE WHEN $4 THEN 'offline' ELSE coalesce(nullif($3,''),status) END,
            revoked_at=CASE WHEN $4 THEN clock_timestamp() ELSE revoked_at END,
            credential_hash=CASE WHEN $4 THEN NULL ELSE credential_hash END
            WHERE id=$1 AND revoked_at IS NULL`, id, in.Cost, in.Status, in.Revoke)
		if err != nil {
			return err
		}
		if n, _ := res.RowsAffected(); n == 0 {
			return requestError{409, "bot credential permanently revoked"}
		}
		if in.Revoke || in.Status == "offline" {
			if err = fenceLeases(ctx, tx, id); err != nil {
				return err
			}
		}
		return audit(ctx, tx, "bot.settings", id, in)
	})
	if !failure(w, err) {
		w.WriteHeader(204)
	}
}

// An owner can authorize a held item once, including an older queued step
// that became protected after it was created.
func (s service) authorizeItem(w http.ResponseWriter, r *http.Request) {
	id, ok := pathID(w, r)
	if !ok {
		return
	}
	var in struct {
		Action string `json:"action"`
	}
	if !decode(r, w, &in) || in.Action != "approve" {
		bad(w)
		return
	}
	ctx := r.Context()
	err := s.transaction(ctx, func(tx *sql.Tx) error {
		var gid int64
		if err := tx.QueryRowContext(ctx, "SELECT goal_id FROM items WHERE id=$1", id).Scan(&gid); err != nil {
			return err
		}
		g, err := lockGoal(ctx, tx, gid)
		if err != nil {
			return err
		}
		if g.Status != "active" {
			return requestError{409, "active goal required"}
		}
		res, err := tx.ExecContext(ctx, `UPDATE items i SET approved=true,max_attempts=1+(SELECT count(*) FROM attempts WHERE item_id=i.id)
            WHERE id=$1 AND NOT approved AND EXISTS(SELECT FROM eligible_workers e WHERE e.item_id=i.id AND e.hold='approval')`, id)
		if err != nil {
			return err
		}
		if n, _ := res.RowsAffected(); n == 0 {
			return requestError{409, "item is not awaiting authorization"}
		}
		return audit(ctx, tx, "item.authorized", id, in)
	})
	if !failure(w, err) {
		w.WriteHeader(204)
	}
}
