-- A proposal whose price equals the current price is a "hold": the agent looked
-- and chose not to move. It is recorded (audit trail, run counts, explanation)
-- but it is not a decision for a manager, so it never sits in the inbox as
-- pending. A card whose answer changes nothing is noise.
ALTER TABLE proposals DROP CONSTRAINT IF EXISTS proposals_status_check;
ALTER TABLE proposals ADD CONSTRAINT proposals_status_check
  CHECK (status IN ('pending','auto_approved','approved','overridden','rejected','expired','superseded','hold'));
