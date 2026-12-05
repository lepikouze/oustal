-- 1.2.0: a greeting can be planned for a day (and a time) and ticked off when said.
ALTER TABLE greetings ADD COLUMN due_on TEXT NOT NULL DEFAULT '';
ALTER TABLE greetings ADD COLUMN due_time TEXT NOT NULL DEFAULT '';
ALTER TABLE greetings ADD COLUMN done_at REAL;
CREATE INDEX greetings_due ON greetings(owner_id, due_on);
