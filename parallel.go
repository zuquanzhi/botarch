package main

import (
	"context"
	"database/sql"
	"fmt"
	"net/http"
)

// The caller holds the goal lock. Only the final sibling can enqueue a
// coordinator turn, even if completions or skip decisions race.
func afterWork(ctx context.Context, tx *sql.Tx, goalID, itemID int64, instruction, reason string) error {
	var parent sql.NullInt64
	var branch int
	if err := tx.QueryRowContext(ctx, "SELECT source_item_id,branch_index FROM items WHERE id=$1", itemID).Scan(&parent, &branch); err != nil {
		return err
	}
	if branch == 0 {
		return queueTurn(ctx, tx, goalID, itemID, instruction, reason)
	}
	var pending bool
	if err := tx.QueryRowContext(ctx, `SELECT EXISTS(SELECT FROM items WHERE source_item_id=$1
    AND branch_index>0 AND state IN ('queued','leased'))`, parent.Int64).Scan(&pending); err != nil {
		return err
	}
	if pending {
		return nil
	}
	return queueTurn(ctx, tx, goalID, parent.Int64, "Check every parallel result, blocker and skipped step against the goal criteria. Reconcile conflicting findings before choosing the next action.", "Parallel work returned")
}

func (s service) reviewItem(w http.ResponseWriter, r *http.Request) {
	id, ok := pathID(w, r)
	if !ok {
		return
	}
	var in struct {
		Rating   int    `json:"rating"`
		Comment  string `json:"comment"`
		ReportID int64  `json:"report_id"`
	}
	if !decode(r, w, &in) || in.Rating < 1 || in.Rating > 5 || !validText(in.Comment, 2048) || in.ReportID < 0 {
		bad(w)
		return
	}
	ctx := r.Context()
	err := s.transaction(ctx, func(tx *sql.Tx) error {
		var goalID int64
		if err := tx.QueryRowContext(ctx, "SELECT goal_id FROM items WHERE id=$1", id).Scan(&goalID); err != nil {
			return err
		}
		g, err := lockGoal(ctx, tx, goalID)
		if err != nil {
			return err
		}
		res, err := tx.ExecContext(ctx, `INSERT INTO item_reviews(item_id,rating,comment)
        SELECT id,$2,$3 FROM items WHERE id=$1 AND kind='work' AND state='completed'
        ON CONFLICT DO NOTHING`, id, in.Rating, in.Comment)
		if err != nil {
			return err
		}
		if n, _ := res.RowsAffected(); n != 1 {
			return requestError{409, "expected an unreviewed specialist result"}
		}
		if in.ReportID > 0 {
			var open bool
			if err = tx.QueryRowContext(ctx, `SELECT EXISTS(SELECT FROM items WHERE id=$1 AND goal_id=$2 AND state='completed'
            AND kind='coordination' AND result->>'action'='report' AND NOT EXISTS(SELECT FROM items WHERE source_item_id=$1))`, in.ReportID, goalID).Scan(&open); err != nil {
				return err
			}
			if !open || g.Status != "active" {
				return requestError{409, "expected an active goal and its latest report"}
			}
			if err = queueTurn(ctx, tx, goalID, in.ReportID, fmt.Sprintf("Review item #%d with this owner feedback: %s", id, in.Comment), "Owner requested a revision"); err != nil {
				return err
			}
		}
		return audit(ctx, tx, "item.review", id, map[string]int{"rating": in.Rating})
	})
	if !failure(w, err) {
		w.WriteHeader(204)
	}
}
