package main

import (
	"context"
	"database/sql"
	"errors"
	"net/http"
	"time"
)

func (s service) agendaRoutes(m *http.ServeMux) {
	m.HandleFunc("GET /v1/overview", s.list(`SELECT coalesce(jsonb_agg(to_jsonb(d) ORDER BY priority DESC,target_at NULLS LAST,id),'[]'::jsonb) FROM goal_digest d`))
	m.HandleFunc("GET /v1/goals/{id}/agenda", s.agenda)
	m.HandleFunc("PUT /v1/goals/{id}/schedule", s.setSchedule)
	m.HandleFunc("DELETE /v1/goals/{id}/schedule", s.setSchedule)
	m.HandleFunc("POST /v1/goals/{id}/events", s.recordEvent)
}

func (s service) agenda(w http.ResponseWriter, r *http.Request) {
	id, ok := pathID(w, r)
	if !ok {
		return
	}
	s.list(`SELECT jsonb_build_object('schedule',(SELECT to_jsonb(s) FROM goal_schedules s WHERE goal_id=$1),
    'events',coalesce((SELECT jsonb_agg(to_jsonb(e) ORDER BY id DESC) FROM (
    SELECT * FROM goal_events WHERE goal_id=$1 ORDER BY id DESC LIMIT 50)e),'[]'::jsonb)) FROM goals WHERE id=$1`, id)(w, r)
}
func (s service) setSchedule(w http.ResponseWriter, r *http.Request) {
	id, ok := pathID(w, r)
	if !ok {
		return
	}
	var in struct {
		Next        time.Time `json:"next_at"`
		Every       int       `json:"every_seconds"`
		Remaining   int       `json:"remaining"`
		Instruction string    `json:"instruction"`
	}
	remove := r.Method == http.MethodDelete
	if !remove && (!decode(r, w, &in) || in.Next.IsZero() || in.Remaining < 1 || in.Remaining > 100 ||
		(in.Every != 0 && (in.Every < 60 || in.Every > 31536000)) || (in.Every == 0 && in.Remaining != 1) || !validText(in.Instruction, 4096)) {
		bad(w)
		return
	}
	ctx := r.Context()
	err := s.transaction(ctx, func(tx *sql.Tx) error {
		g, err := lockGoal(ctx, tx, id)
		if err != nil {
			return err
		}
		if remove {
			if _, err = tx.ExecContext(ctx, "DELETE FROM goal_schedules WHERE goal_id=$1", id); err != nil {
				return err
			}
			return audit(ctx, tx, "schedule.cancelled", id, nil)
		}
		if !g.Coordinator.Valid || g.Status == "closed" {
			return requestError{409, "open coordinated goal required"}
		}
		_, err = tx.ExecContext(ctx, `INSERT INTO goal_schedules(goal_id,next_at,every_seconds,remaining,instruction)
        VALUES($1,$2,$3,$4,$5) ON CONFLICT(goal_id) DO UPDATE SET next_at=$2,every_seconds=$3,remaining=$4,instruction=$5`,
			id, in.Next, in.Every, in.Remaining, in.Instruction)
		if err != nil {
			return err
		}
		return audit(ctx, tx, "schedule.set", id, map[string]any{"next_at": in.Next, "every_seconds": in.Every, "remaining": in.Remaining})
	})
	if !failure(w, err) {
		w.WriteHeader(204)
	}
}

type goalEvent struct {
	Key     string `json:"event_key"`
	Message string `json:"message"`
}

func (in goalEvent) valid() bool {
	return validText(in.Key, 128) && validText(in.Message, 4096)
}

func appendEvent(ctx context.Context, tx *sql.Tx, id int64, in goalEvent) (int64, error) {
	g, err := lockGoal(ctx, tx, id)
	if err != nil {
		return 0, err
	}
	if !g.Coordinator.Valid || g.Status == "closed" {
		return 0, requestError{409, "open coordinated goal required"}
	}
	var eventID int64
	err = tx.QueryRowContext(ctx, `INSERT INTO goal_events(goal_id,event_key,message) VALUES($1,$2,$3)
        ON CONFLICT DO NOTHING RETURNING id`, id, in.Key, in.Message).Scan(&eventID)
	if errors.Is(err, sql.ErrNoRows) {
		return 0, requestError{409, "event already recorded"}
	}
	return eventID, err
}

func (s service) recordEvent(w http.ResponseWriter, r *http.Request) {
	id, ok := pathID(w, r)
	if !ok {
		return
	}
	var in goalEvent
	if !decode(r, w, &in) || !in.valid() {
		bad(w)
		return
	}
	var eventID int64
	ctx := r.Context()
	err := s.transaction(ctx, func(tx *sql.Tx) error {
		var err error
		eventID, err = appendEvent(ctx, tx, id, in)
		return err
	})
	if !failure(w, err) {
		respond(w, 201, map[string]int64{"id": eventID})
	}
}

// A poll can wake an idle goal after a report. Both manual follow-ups and
// event deliveries take the same goal lock and consume the same report ID.
// An owner has to opt in. Missed intervals coalesce into a single review.
func (s service) dispatchDue(ctx context.Context, botID int64) error {
	return s.transaction(ctx, func(tx *sql.Tx) error {
		var gid int64
		err := tx.QueryRowContext(ctx, `SELECT g.id FROM goals g JOIN bots b ON b.id=$1
        WHERE b.status='ready' AND g.status='active' AND b.id IN (g.coordinator_id,g.backup_coordinator_id)
        AND NOT (SELECT stopped FROM workspace_policy)
        AND (EXISTS(SELECT FROM goal_schedules s WHERE s.goal_id=g.id AND s.next_at<=statement_timestamp() AND remaining>0)
           OR EXISTS(SELECT FROM goal_events e WHERE e.goal_id=g.id AND e.turn_id IS NULL))
        AND (SELECT kind='coordination' AND result->>'action'='report' FROM items WHERE goal_id=g.id ORDER BY id DESC LIMIT 1)
        ORDER BY g.priority DESC,g.id FOR UPDATE OF g SKIP LOCKED LIMIT 1`, botID).Scan(&gid)
		if errors.Is(err, sql.ErrNoRows) {
			return nil
		}
		if err != nil {
			return err
		}
		var reportID int64
		err = tx.QueryRowContext(ctx, `SELECT id FROM items WHERE goal_id=$1 AND kind='coordination'
       AND result->>'action'='report' AND id=(SELECT max(id) FROM items WHERE goal_id=$1)`, gid).Scan(&reportID)
		if errors.Is(err, sql.ErrNoRows) {
			return nil
		}
		if err != nil {
			return err
		}
		var eventID int64
		var instruction string
		err = tx.QueryRowContext(ctx, `SELECT id,message FROM goal_events WHERE goal_id=$1 AND turn_id IS NULL
       ORDER BY id LIMIT 1`, gid).Scan(&eventID, &instruction)
		if errors.Is(err, sql.ErrNoRows) {
			err = tx.QueryRowContext(ctx, `UPDATE goal_schedules SET remaining=remaining-1,
          next_at=clock_timestamp()+every_seconds*interval '1 second'
          WHERE goal_id=$1 AND remaining>0 AND next_at<=clock_timestamp() RETURNING instruction`, gid).Scan(&instruction)
			if errors.Is(err, sql.ErrNoRows) {
				return nil
			}
			if err != nil {
				return err
			}
			if err = queueTurn(ctx, tx, gid, reportID, instruction, "Scheduled review"); err != nil {
				return err
			}
			return audit(ctx, tx, "schedule.queued", gid, map[string]int64{"report_id": reportID})
		}
		if err != nil {
			return err
		}
		if err = queueTurn(ctx, tx, gid, reportID, instruction, "Owner event"); err != nil {
			return err
		}
		_, err = tx.ExecContext(ctx, `UPDATE goal_events SET turn_id=(SELECT id FROM items WHERE source_item_id=$1 AND branch_index=0)
       WHERE id=$2`, reportID, eventID)
		return err
	})
}
