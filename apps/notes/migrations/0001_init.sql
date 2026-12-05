-- Notes, schema 1. A note belongs to one account (owner_id = Oustal user id) and can be shared with other accounts
-- (note_members, the owner is not in it). Pinning, archiving, the manual order and "seen" are personal
-- (note_user_state); so are labels (note_labels: ids of the core's tags, decision 13). A list note keeps one row per
-- item, so ticking or adding at the same time never conflicts.
CREATE TABLE notes (
    id TEXT PRIMARY KEY,
    owner_id INTEGER NOT NULL,
    kind TEXT NOT NULL DEFAULT 'text' CHECK (kind IN ('text', 'list')),
    title TEXT NOT NULL DEFAULT '',
    body_html TEXT NOT NULL DEFAULT '',
    body_text TEXT NOT NULL DEFAULT '',
    color TEXT NOT NULL DEFAULT 'default',
    ticked_open INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 1,
    change_seq INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL DEFAULT 'web',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    edited_by INTEGER,
    trashed_at REAL,
    trashed_by INTEGER
);
CREATE INDEX notes_owner ON notes(owner_id, trashed_at);

CREATE TABLE note_items (
    id TEXT PRIMARY KEY,
    note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    parent_id TEXT,
    text TEXT NOT NULL DEFAULT '',
    checked INTEGER NOT NULL DEFAULT 0,
    checked_at REAL,
    checked_by INTEGER,
    position REAL NOT NULL DEFAULT 0,
    created_by INTEGER NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX note_items_note ON note_items(note_id, position);

CREATE TABLE note_members (
    note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    added_by INTEGER NOT NULL,
    added_at REAL NOT NULL,
    PRIMARY KEY (note_id, user_id)
);
CREATE INDEX note_members_user ON note_members(user_id);

CREATE TABLE note_user_state (
    note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0,
    archived_at REAL,
    position REAL NOT NULL DEFAULT 0,
    seen_seq INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (note_id, user_id)
);
CREATE INDEX note_user_state_user ON note_user_state(user_id);

CREATE TABLE note_labels (
    note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    tag_id INTEGER NOT NULL,
    PRIMARY KEY (note_id, user_id, tag_id)
);
CREATE INDEX note_labels_user ON note_labels(user_id, tag_id);

CREATE TABLE prefs (
    user_id INTEGER PRIMARY KEY,
    data TEXT NOT NULL DEFAULT '{}'
);
