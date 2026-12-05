-- 1.2.0: a member of a shared note reads only ('read') or reads and writes ('write', the default: existing shares keep
-- writing); a person's own reminders on notes ("Remind me", delivered by the core's reminders, once per occurrence);
-- pictures of a note, kept in this database (deleted with the note).
ALTER TABLE note_members ADD COLUMN role TEXT NOT NULL DEFAULT 'write' CHECK (role IN ('read', 'write'));
CREATE TABLE note_reminders (
    note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    due TEXT NOT NULL,                       -- YYYY-MM-DD, the person's local day
    time TEXT,                               -- HH:MM, or NULL for all day (09:00)
    repeat TEXT,                             -- daily | weekly | monthly | yearly | NULL
    created_at REAL NOT NULL,
    PRIMARY KEY (note_id, user_id)
);
CREATE INDEX note_reminders_user ON note_reminders(user_id);
CREATE TABLE note_images (
    id TEXT PRIMARY KEY,
    note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    added_by INTEGER NOT NULL,
    mime TEXT NOT NULL,
    size INTEGER NOT NULL,
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    data BLOB NOT NULL,
    position REAL NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX note_images_note ON note_images(note_id, position);
