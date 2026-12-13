package main

import (
	"database/sql"
	"net/http"
	"slices"

	"github.com/lib/pq"
)

// A replacement is an explicit, goal-local grant after permanent revocation.
// It never reissues the old credential or changes past attempts and recipients.
func (s service) replaceBot(w http.ResponseWriter, r *http.Request) {
	gid, ok := pathID(w, r)
	if !ok {
		return
	}
	var change struct {
		From  int64         `json:"from_bot_id"`
		To    int64         `json:"to_bot_id"`
		Items pq.Int64Array `json:"unfinished_items"`
	}
	if !decode(r, w, &change) || change.From <= 0 || change.To <= 0 ||
		change.From == change.To || change.Items == nil {
		bad(w)
		return
	}
	slices.Sort(change.Items)
	ctx := r.Context()
	err := s.transaction(ctx, func(tx *sql.Tx) error {
		var eligible bool
		err := tx.QueryRowContext(ctx, `SELECT old.revoked_at IS NOT NULL AND fresh.status='ready'
			AND fresh.credential_hash IS NOT NULL AND fresh.cost_units<=old.cost_units
			AND old.capabilities <@ fresh.capabilities AND fresh.capabilities <@ old.capabilities
			FROM bots old CROSS JOIN bots fresh WHERE old.id=$1 AND fresh.id=$2
			FOR SHARE OF fresh`, change.From, change.To).Scan(&eligible)
		if err != nil {
			return err
		}
		if !eligible {
			return requestError{409, "expected a revoked identity and a ready replacement with the same skills and no higher cost"}
		}
		g, err := lockGoal(ctx, tx, gid)
		if err != nil {
			return err
		}
		if g.Status != "paused" {
			return requestError{409, "pause this goal before replacing a bot"}
		}
		var live bool
		var pending pq.Int64Array
		if err := tx.QueryRowContext(ctx, `SELECT coalesce(array_agg(id ORDER BY id),'{}'),
			coalesce(bool_or(state='leased' AND expires_at>clock_timestamp()),false)
			FROM items WHERE goal_id=$1 AND state IN ('queued','leased')`, gid).Scan(&pending, &live); err != nil {
			return err
		}
		if live || !slices.Equal(pending, change.Items) {
			return requestError{409, "wait for live leases and confirm the current unfinished items"}
		}
		// A trusted standby can become the primary. A replacement never
		// inherits the previous bot's grants for new completion artifacts.
		res, err := tx.ExecContext(ctx, `UPDATE goals SET
			coordinator_id=CASE WHEN coordinator_id=$2 THEN $3 ELSE coordinator_id END,
			backup_coordinator_id=CASE
				WHEN coordinator_id=$2 AND backup_coordinator_id=$3 THEN NULL
				WHEN backup_coordinator_id=$2 THEN $3 ELSE backup_coordinator_id END,
			worker_ids=CASE WHEN $3=ANY(worker_ids) THEN array_remove(worker_ids,$2)
				ELSE array_replace(worker_ids,$2,$3) END,
			artifact_readers=array_remove(artifact_readers,$2)
			WHERE id=$1 AND (coordinator_id=$2 OR backup_coordinator_id=$2 OR $2=ANY(worker_ids))
			AND NOT coalesce(backup_coordinator_id=$2 AND coordinator_id=$3,false)`, gid, change.From, change.To)
		if err != nil {
			return err
		}
		if n, _ := res.RowsAffected(); n != 1 {
			return requestError{409, "no compatible assignment for this replacement"}
		}
		return audit(ctx, tx, "goal.replacement", gid, change)
	})
	if !failure(w, err) {
		w.WriteHeader(204)
	}
}
