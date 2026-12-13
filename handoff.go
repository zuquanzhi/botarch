package main

import (
	"context"
	"database/sql"
)

type attachment struct {
	Title   string `json:"title"`
	Content string `json:"content"`
}

type handoff struct {
	Artifacts []attachment `json:"artifacts"`
	Messages  []mailDraft  `json:"messages"`
}

// Completion owns the goal and item locks. Persist output, receipts and
// the next turn together or leave the original lease available for repair.
func (s service) saveHandoff(ctx context.Context, tx *sql.Tx, g goalState, item, bot int64, out handoff) error {
	if len(out.Artifacts) > 3 || len(out.Messages) > 4 || len(out.Artifacts)+len(out.Messages) == 0 {
		return requestError{400, "expected up to three files and four messages"}
	}
	for _, file := range out.Artifacts {
		if !validText(file.Title, 160) || !validContent("artifact", file.Content) {
			return requestError{400, "invalid attachment"}
		}
		// The owner alone sets the recipient list when creating this goal.
		// A worker cannot extend it, even to another participant.
		_, err := insertPublication(ctx, tx, g.ID, bot, publication{
			Title: file.Title, Kind: "artifact", Content: file.Content, Source: "completed work",
			SourceItem: &item, Visible: g.Readers,
		})
		if err != nil {
			return err
		}
	}
	for _, message := range out.Messages {
		if _, err := s.insertMail(ctx, tx, g.ID, item, bot, message); err != nil {
			return err
		}
	}
	return nil
}
