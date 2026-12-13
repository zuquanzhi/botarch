-- A specialist can end an attempt without claiming it achieved the work.
-- The coordinator receives a fresh turn. The original item stays historical.
ALTER TABLE items DROP CONSTRAINT items_state_check,
    ADD CONSTRAINT items_state_check CHECK (state IN ('queued','leased','completed','cancelled','blocked'));
