package main

import (
	"context"
	"database/sql"
	"errors"
	"net/http"
	"slices"
	"strings"
	"time"

	"github.com/lib/pq"
)

// Every transition that can create a successor, resolve a decision or close
// a goal takes this lock first. Workers never hold it while doing their work.
type goalState struct {
	ID          int64
	Status      string
	Coordinator sql.NullInt64
	Backup      sql.NullInt64
	Readers     pq.Int64Array
	Auto        pq.StringArray
	Used, Limit int
}

func lockGoal(ctx context.Context, tx *sql.Tx, id int64) (goalState, error) {
	var g goalState
	err := tx.QueryRowContext(ctx, `SELECT id,status,coordinator_id,backup_coordinator_id,auto_capabilities,auto_used,auto_limit,artifact_readers
        FROM goals WHERE id=$1 FOR UPDATE`, id).Scan(&g.ID, &g.Status, &g.Coordinator, &g.Backup, &g.Auto, &g.Used, &g.Limit, &g.Readers)
	return g, err
}

func validText(value string, limit int) bool {
	return strings.TrimSpace(value) != "" && len(value) <= limit && !strings.ContainsRune(value, 0)
}

func validAutomation(capabilities []string, limit int) bool {
	if limit < 0 || limit > 100 || (len(capabilities) != 0 && limit == 0) {
		return false
	}
	for _, capability := range capabilities {
		if !validText(capability, 128) || capability == "coordinate" {
			return false
		}
	}
	return true
}

func (s service) createGoal(w http.ResponseWriter, r *http.Request) {
	var g Goal
	if !decode(r, w, &g) || !validLimit(g.BudgetUnits) || len(g.WorkerIDs) > 128 || (g.Kind != "work" && g.Kind != "life") || !validText(g.Title, 65536) ||
		len(g.Constraints) > 4096 || strings.ContainsRune(g.Constraints, 0) || len(g.SuccessCriteria) > 2048 || strings.ContainsRune(g.SuccessCriteria, 0) || !validAutomation(g.AutoCapabilities, g.AutoLimit) ||
		(g.CoordinatorID == nil && (g.AutoLimit != 0 || len(g.AutoCapabilities) > 0)) ||
		(g.BackupCoordinatorID != nil && (g.CoordinatorID == nil || *g.BackupCoordinatorID <= 0 || *g.BackupCoordinatorID == *g.CoordinatorID)) ||
		(g.CoordinatorID != nil && (*g.CoordinatorID <= 0 || len(g.Title) > 4096)) {
		bad(w)
		return
	}
	for i, bot := range g.ArtifactReaders {
		if !slices.Contains(g.WorkerIDs, bot) || slices.Contains(g.ArtifactReaders[:i], bot) {
			bad(w)
			return
		}
	}
	if g.InitialRequest != "" && (g.CoordinatorID == nil || !validText(g.InitialRequest, 4096)) {
		bad(w)
		return
	}
	ctx := r.Context()
	var id int64
	err := s.transaction(ctx, func(tx *sql.Tx) error {
		if len(g.WorkerIDs) > 0 {
			var n int
			if err := tx.QueryRowContext(ctx, `SELECT count(*) FROM bots WHERE id=ANY($1) AND status='ready' AND (NOT $2 OR credential_hash IS NOT NULL)`, g.WorkerIDs, s.admin != "").Scan(&n); err != nil {
				return err
			}
			if n != len(g.WorkerIDs) {
				return requestError{409, "expected distinct ready specialist IDs"}
			}
		}
		for _, id := range []*int64{g.CoordinatorID, g.BackupCoordinatorID} {
			if id == nil {
				continue
			}
			var eligible bool
			err := tx.QueryRowContext(ctx, `SELECT EXISTS(SELECT FROM bots
                WHERE id=$1 AND status='ready' AND 'coordinate'=ANY(capabilities)
                AND (NOT $2 OR credential_hash IS NOT NULL))`, *id, s.admin != "").Scan(&eligible)
			if err != nil {
				return err
			}
			if !eligible {
				return requestError{409, "coordinator must be a ready bot with the coordinate capability"}
			}
		}
		err := tx.QueryRowContext(ctx, `INSERT INTO goals(kind,title,priority,constraints,coordinator_id,auto_capabilities,auto_limit,backup_coordinator_id,budget_units,worker_ids,target_at,adaptive,success_criteria,artifact_readers)
            VALUES($1,$2,$3,$4,$5,coalesce($6::text[],'{}'),$7,$8,$9,coalesce($10::bigint[],'{}'),$11,$12,$13,coalesce($14::bigint[],'{}')) RETURNING id`,
			g.Kind, g.Title, g.Priority, g.Constraints, g.CoordinatorID, g.AutoCapabilities, g.AutoLimit, g.BackupCoordinatorID, g.BudgetUnits, g.WorkerIDs, g.TargetAt, g.Adaptive, g.SuccessCriteria, g.ArtifactReaders).Scan(&id)
		if err != nil || g.CoordinatorID == nil {
			return err
		}
		first := g.InitialRequest
		if first == "" {
			first = g.Title
		}
		return queueTurn(ctx, tx, id, nil, first, "New goal")
	})
	if !failure(w, err) {
		respond(w, 201, map[string]int64{"id": id})
	}
}

// Only the rules for subsequent proposals change. Existing approvals, pending
// decisions, issued leases and lifetime use are preserved. Compare the exact
// settings displayed to the owner under the same lock used for delegation.
func (s service) changeAutomation(w http.ResponseWriter, r *http.Request) {
	id, ok := pathID(w, r)
	if !ok {
		return
	}
	type settings struct {
		Caps  pq.StringArray `json:"auto_capabilities"`
		Limit *int           `json:"auto_limit"`
	}
	var in struct {
		Previous settings `json:"previous"`
		Next     settings `json:"next"`
		Used     *int     `json:"auto_used"`
	}
	if !decode(r, w, &in) || in.Used == nil || in.Previous.Limit == nil || in.Previous.Caps == nil ||
		in.Next.Limit == nil || in.Next.Caps == nil || !validAutomation(in.Next.Caps, *in.Next.Limit) {
		bad(w)
		return
	}
	ctx := r.Context()
	err := s.transaction(ctx, func(tx *sql.Tx) error {
		g, err := lockGoal(ctx, tx, id)
		if err != nil {
			return err
		}
		if !g.Coordinator.Valid || g.Status == "closed" {
			return requestError{409, "expected an open coordinated goal"}
		}
		if g.Used != *in.Used || g.Limit != *in.Previous.Limit || !slices.Equal(g.Auto, in.Previous.Caps) {
			return requestError{409, "automatic permissions changed. Refresh and review again"}
		}
		if *in.Next.Limit < g.Used {
			return requestError{409, "the limit cannot be below the number of steps already used"}
		}
		if _, err = tx.ExecContext(ctx, "UPDATE goals SET auto_limit=$2,auto_capabilities=$3 WHERE id=$1",
			id, *in.Next.Limit, in.Next.Caps); err != nil {
			return err
		}
		return audit(ctx, tx, "goal.automation", id, in)
	})
	if !failure(w, err) {
		w.WriteHeader(204)
	}
}

func (s service) addItem(w http.ResponseWriter, r *http.Request) {
	id, ok := pathID(w, r)
	if !ok {
		return
	}
	var item Work
	if !decode(r, w, &item) || !validText(item.Capability, 65536) || !validText(item.Instruction, 65536) {
		bad(w)
		return
	}
	ctx := r.Context()
	var itemID int64
	err := s.transaction(ctx, func(tx *sql.Tx) error {
		g, err := lockGoal(ctx, tx, id)
		if err != nil {
			return err
		}
		if g.Status == "closed" {
			return requestError{409, "goal is closed"}
		}
		if g.Coordinator.Valid {
			return requestError{409, "send a message to the coordinator instead of adding manual work"}
		}
		return tx.QueryRowContext(ctx, `INSERT INTO items(goal_id,capability,instruction) VALUES($1,$2,$3) RETURNING id`,
			id, item.Capability, item.Instruction).Scan(&itemID)
	})
	if !failure(w, err) {
		respond(w, 201, map[string]int64{"id": itemID})
	}
}

func (s service) editGoal(w http.ResponseWriter, r *http.Request) {
	id, ok := pathID(w, r)
	if !ok {
		return
	}
	var change struct {
		Status   string         `json:"status"`
		Priority *int32         `json:"priority"`
		Budget   *int64         `json:"budget_units"`
		Adaptive *bool          `json:"adaptive"`
		Target   *string        `json:"target_at"`
		Readers  *pq.Int64Array `json:"artifact_readers,omitempty"`
	}
	if !decode(r, w, &change) || (change.Status == "" && change.Priority == nil && change.Budget == nil && change.Adaptive == nil && change.Target == nil && change.Readers == nil) ||
		(change.Budget != nil && !validLimit(*change.Budget)) ||
		(change.Status != "" && change.Status != "active" && change.Status != "paused" && change.Status != "closed") {
		bad(w)
		return
	}
	if change.Target != nil && *change.Target != "" {
		if _, err := time.Parse(time.RFC3339, *change.Target); err != nil {
			bad(w)
			return
		}
	}
	ctx := r.Context()
	err := s.transaction(ctx, func(tx *sql.Tx) error {
		// A priced claim reads the goal limit and the ledger in the same
		// snapshot. Serialize a limit change with that read and grant.
		if change.Budget != nil {
			if _, err := tx.ExecContext(ctx, "SELECT id FROM workspace_policy WHERE id=1 FOR SHARE"); err != nil {
				return err
			}
		}
		g, err := lockGoal(ctx, tx, id)
		if err != nil {
			return err
		}
		if g.Status == "closed" {
			if change.Status == "closed" && change.Priority == nil && change.Budget == nil && change.Adaptive == nil && change.Target == nil && change.Readers == nil {
				return nil
			}
			return requestError{409, "goal is closed"}
		}
		if change.Readers != nil {
			var valid bool
			if err := tx.QueryRowContext(ctx, `SELECT $2::bigint[] <@ worker_ids AND cardinality($2)=(
				SELECT count(*) FROM bots WHERE id=ANY($2) AND revoked_at IS NULL)
				FROM goals WHERE id=$1`, id, change.Readers).Scan(&valid); err != nil {
				return err
			}
			if !valid {
				return requestError{409, "select artifact readers from the goal's allowed specialists"}
			}
		}
		if err := audit(ctx, tx, "goal.settings", id, change); err != nil {
			return err
		}
		_, err = tx.ExecContext(ctx, `UPDATE goals SET status=coalesce(nullif($2,''),status),
            priority=coalesce($3,priority),budget_units=coalesce($4,budget_units),adaptive=coalesce($5,adaptive),
            target_at=CASE WHEN $6::text IS NULL THEN target_at ELSE nullif($6,'')::timestamptz END,
            artifact_readers=coalesce($7::bigint[],artifact_readers) WHERE id=$1`,
			id, change.Status, change.Priority, change.Budget, change.Adaptive, change.Target, change.Readers)
		if err != nil || change.Status != "closed" {
			return err
		}
		if _, err = tx.ExecContext(ctx, "DELETE FROM goal_schedules WHERE goal_id=$1", id); err != nil {
			return err
		}
		_, err = tx.ExecContext(ctx, `UPDATE items SET state='cancelled',token=NULL,expires_at=NULL
            WHERE goal_id=$1 AND state IN ('queued','leased')`, id)
		if err != nil {
			return err
		}
		_, err = tx.ExecContext(ctx, `UPDATE decisions d SET status='cancelled',resolved_at=clock_timestamp()
            FROM items i WHERE d.item_id=i.id AND i.goal_id=$1 AND d.status='pending'`, id)
		return err
	})
	if !failure(w, err) {
		w.WriteHeader(204)
	}
}

// A report ends a round. User follow-ups and authorized reviews consume
// the same report ID so competing coordinator branches cannot start.
func (s service) followUp(w http.ResponseWriter, r *http.Request) {
	id, ok := pathID(w, r)
	if !ok {
		return
	}
	var input struct {
		Message  string `json:"message"`
		ReportID int64  `json:"report_id"`
	}
	if !decode(r, w, &input) || !validText(input.Message, 4096) || input.ReportID <= 0 {
		bad(w)
		return
	}
	ctx := r.Context()
	err := s.transaction(ctx, func(tx *sql.Tx) error {
		g, err := lockGoal(ctx, tx, id)
		if err != nil {
			return err
		}
		if !g.Coordinator.Valid || g.Status != "active" {
			return requestError{409, "active coordinated goal required"}
		}
		var report int64
		err = tx.QueryRowContext(ctx, `SELECT id FROM items WHERE goal_id=$1 AND id=$2
            AND kind='coordination' AND state='completed' AND result->>'action'='report'
            AND NOT EXISTS (SELECT FROM items WHERE source_item_id=$2)`, id, input.ReportID).Scan(&report)
		if errors.Is(err, sql.ErrNoRows) {
			return requestError{409, "expected the latest unanswered report"}
		}
		if err != nil {
			return err
		}
		return queueTurn(ctx, tx, id, report, input.Message, "User follow-up")
	})
	if !failure(w, err) {
		w.WriteHeader(204)
	}
}
