package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"net/http"
	"strings"

	"github.com/lib/pq"
)

type publication struct {
	workerLease
	Title      string        `json:"title"`
	Kind       string        `json:"kind"`
	Content    string        `json:"content"`
	Source     string        `json:"source"`
	SourceItem *int64        `json:"source_item_id"`
	Visible    pq.Int64Array `json:"visible_to"`
	Shared     pq.Int64Array `json:"shared_goals"`
}

func validContent(kind, body string) bool {
	return (kind == "memory" && validText(body, 4096)) || (kind == "artifact" && validText(body, 32768))
}

func saveVersion(ctx context.Context, tx *sql.Tx, id int64, version int, content string, visible, goals pq.Int64Array, revoke bool) error {
	if len(visible) > 128 || len(goals) > 64 {
		return requestError{400, "visibility list too large"}
	}
	if revoke {
		visible = nil
		goals = nil
		content = ""
	}
	if len(visible)+len(goals) > 0 {
		var ok bool
		if err := tx.QueryRowContext(ctx, `SELECT
     (SELECT count(*) FROM bots WHERE id=ANY($1) AND revoked_at IS NULL)=$2 AND
     (SELECT count(*) FROM goals WHERE id=ANY($3) AND status<>'closed')=$4`, visible, len(visible), goals, len(goals)).Scan(&ok); err != nil {
			return err
		}
		if !ok {
			return requestError{409, "unknown, duplicated or revoked visibility target"}
		}
	}
	_, err := tx.ExecContext(ctx, `INSERT INTO knowledge_versions(knowledge_id,version,content,visible_to,shared_goals,revoked)
  VALUES($1,$2,$3,coalesce($4::bigint[],'{}'),coalesce($5::bigint[],'{}'),$6)`, id, version, content, visible, goals, revoke)
	if err != nil {
		return err
	}
	return audit(ctx, tx, "knowledge.version", id, map[string]any{"version": version, "revoked": revoke, "visible_to": visible, "shared_goals": goals})
}

func insertPublication(ctx context.Context, tx *sql.Tx, goalID int64, bot any, in publication) (int64, error) {
	var noteID int64
	if err := tx.QueryRowContext(ctx, `INSERT INTO knowledge(goal_id,kind,title,source,source_item_id,source_bot_id)
        VALUES($1,$2,$3,$4,$5,$6) RETURNING id`, goalID, in.Kind, in.Title, in.Source, in.SourceItem, bot).Scan(&noteID); err != nil {
		return 0, err
	}
	return noteID, saveVersion(ctx, tx, noteID, 1, in.Content, in.Visible, in.Shared, false)
}

func (s service) createNote(worker bool) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		id, ok := pathID(w, r)
		if !ok {
			return
		}
		var in publication
		if !decode(r, w, &in) || !validText(in.Title, 160) || !validContent(in.Kind, in.Content) ||
			(!worker && (!validText(in.Source, 512) || in.BotID != 0 || in.Token != "")) ||
			(worker && (in.Kind != "artifact" || in.Source != "" || in.SourceItem != nil || len(in.Shared) > 0 || len(in.Visible) > 0)) {
			bad(w)
			return
		}
		if worker && !in.valid(s, w, r) {
			return
		}
		var noteID int64
		ctx := r.Context()
		err := s.transaction(ctx, func(tx *sql.Tx) error {
			goalID := id
			var bot any
			if worker {
				var err error
				goalID, err = in.goal(ctx, tx, id)
				if err != nil {
					return err
				}
				in.Source = "worker submission"
				in.SourceItem = &id
				bot = in.BotID
				// A worker can attach a file for owner review. Only an owner can
				// publish it to another worker or authorize use on another goal.
			}
			var valid bool
			if err := tx.QueryRowContext(ctx, `SELECT EXISTS(SELECT FROM goals WHERE id=$1 AND status<>'closed')
        AND ($2::bigint IS NULL OR EXISTS(SELECT FROM items WHERE id=$2 AND goal_id=$1))`, goalID, in.SourceItem).Scan(&valid); err != nil {
				return err
			}
			if !valid {
				return requestError{409, "expected a source in this open goal"}
			}
			var err error
			noteID, err = insertPublication(ctx, tx, goalID, bot, in)
			return err
		})
		if !failure(w, err) {
			respond(w, 201, map[string]int64{"id": noteID, "version": 1})
		}
	}
}

func (s service) editNote(w http.ResponseWriter, r *http.Request) {
	id, ok := pathID(w, r)
	if !ok {
		return
	}
	var in struct {
		Version int            `json:"version"`
		Content *string        `json:"content"`
		Visible *pq.Int64Array `json:"visible_to"`
		Shared  *pq.Int64Array `json:"shared_goals"`
		Revoke  bool           `json:"revoke"`
	}
	if !decode(r, w, &in) || in.Version < 1 || in.Revoke == (in.Content != nil || in.Visible != nil || in.Shared != nil) {
		bad(w)
		return
	}
	ctx := r.Context()
	err := s.transaction(ctx, func(tx *sql.Tx) error {
		var current int
		var note publication
		var revoked bool
		if err := tx.QueryRowContext(ctx, "SELECT kind FROM knowledge WHERE id=$1 FOR UPDATE", id).Scan(&note.Kind); err != nil {
			return err
		}
		if err := tx.QueryRowContext(ctx, `SELECT version,content,visible_to,shared_goals,revoked
        FROM current_knowledge WHERE id=$1`, id).Scan(&current, &note.Content, &note.Visible, &note.Shared, &revoked); err != nil {
			return err
		}
		if current != in.Version || revoked {
			return requestError{409, "expected the current non-revoked version"}
		}
		if in.Content != nil {
			note.Content = *in.Content
		}
		if in.Visible != nil {
			note.Visible = *in.Visible
		}
		if in.Shared != nil {
			note.Shared = *in.Shared
		}
		if !validContent(note.Kind, note.Content) {
			return requestError{400, "invalid content"}
		}
		return saveVersion(ctx, tx, id, current+1, note.Content, note.Visible, note.Shared, in.Revoke)
	})
	if !failure(w, err) {
		respond(w, 200, map[string]int{"version": in.Version + 1})
	}
}

func (s service) listNotes(w http.ResponseWriter, r *http.Request) {
	id, ok := pathID(w, r)
	if !ok {
		return
	}
	term := strings.TrimSpace(r.URL.Query().Get("q"))
	if len(term) > 256 || strings.ContainsRune(term, 0) {
		bad(w)
		return
	}
	s.list(`SELECT coalesce(jsonb_agg(to_jsonb(n) ORDER BY updated_at DESC),'[]'::jsonb) FROM (
 SELECT * FROM current_knowledge WHERE (goal_id=$1 OR $1=ANY(shared_goals)) AND NOT revoked
 AND ($2='' OR strpos(lower(title||' '||content),lower($2))>0)
 ORDER BY updated_at DESC,id DESC LIMIT 100) n`, id, term)(w, r)
}

func (s service) versions(w http.ResponseWriter, r *http.Request) {
	id, ok := pathID(w, r)
	if !ok {
		return
	}
	s.list(`SELECT coalesce(jsonb_agg(to_jsonb(v) ORDER BY version DESC),'[]'::jsonb)
     FROM knowledge_versions v WHERE knowledge_id=$1`, id)(w, r)
}

func (s service) readNote(w http.ResponseWriter, r *http.Request) {
	id, ok := pathID(w, r)
	if !ok {
		return
	}
	var in struct {
		workerLease
		NoteID  int64 `json:"knowledge_id"`
		Version int   `json:"version"`
	}
	if !decode(r, w, &in) || in.NoteID <= 0 || in.Version < 1 {
		bad(w)
		return
	}
	if !in.valid(s, w, r) {
		return
	}
	var out json.RawMessage
	ctx := r.Context()
	err := s.transaction(ctx, func(tx *sql.Tx) error {
		gid, err := in.goal(ctx, tx, id)
		if err != nil {
			return err
		}
		return tx.QueryRowContext(ctx, `SELECT jsonb_build_object('id',id,'title',title,'kind',kind,'version',version,
        'source',source,'content',content) FROM current_knowledge WHERE id=$1 AND version=$2 AND NOT revoked
        AND $3=ANY(visible_to) AND (goal_id=$4 OR $4=ANY(shared_goals))`, in.NoteID, in.Version, in.BotID, gid).Scan(&out)
	})
	if !failure(w, err) {
		respond(w, 200, out)
	}
}
