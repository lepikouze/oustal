-- Tasks & reminders, schema 1. Lists belong to one account (owner_id = Oustal user id) and can be shared with other
-- accounts (list_members); a task lives in one list and is visible to everyone who can see that list.
CREATE TABLE lists (
    id INTEGER PRIMARY KEY,
    owner_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    emoji TEXT NOT NULL DEFAULT '',
    color TEXT NOT NULL DEFAULT '#8A6F5A',
    position REAL NOT NULL DEFAULT 0,
    is_inbox INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX lists_owner ON lists(owner_id, position);
CREATE UNIQUE INDEX lists_one_inbox ON lists(owner_id) WHERE is_inbox = 1;

CREATE TABLE list_members (
    list_id INTEGER NOT NULL REFERENCES lists(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    position REAL NOT NULL DEFAULT 0,
    added_at REAL NOT NULL,
    PRIMARY KEY (list_id, user_id)
);
CREATE INDEX list_members_user ON list_members(user_id);

CREATE TABLE tasks (
    id INTEGER PRIMARY KEY,
    list_id INTEGER NOT NULL REFERENCES lists(id) ON DELETE CASCADE,
    created_by INTEGER NOT NULL,
    title TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    due TEXT,                                  -- YYYY-MM-DD, the person's local day
    time TEXT,                                 -- HH:MM (24 h), NULL = all day
    alerts TEXT NOT NULL DEFAULT '[]',         -- JSON list of minutes before the due moment
    repeat TEXT,                               -- JSON repeat rule or NULL
    priority INTEGER NOT NULL DEFAULT 0,       -- 0 none, 1 low, 2 medium, 3 high
    tags TEXT NOT NULL DEFAULT '[]',
    done INTEGER NOT NULL DEFAULT 0,
    done_at REAL,
    done_by INTEGER,
    position REAL NOT NULL DEFAULT 0,          -- manual order inside the list (lower first)
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    scheduled_at REAL NOT NULL                 -- when the due moment or the alerts last changed
);
CREATE INDEX tasks_list ON tasks(list_id, done, due);
CREATE INDEX tasks_due ON tasks(due, done);

CREATE TABLE steps (
    id INTEGER PRIMARY KEY,
    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0,
    position REAL NOT NULL DEFAULT 0
);
CREATE INDEX steps_task ON steps(task_id, position);

-- One row per completion (repeats included): "Done today", the Completed view, the progress ring.
CREATE TABLE log (
    id INTEGER PRIMARY KEY,
    task_id INTEGER NOT NULL,
    list_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    at REAL NOT NULL,
    due TEXT,
    repeat INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX log_task ON log(task_id, at);
CREATE INDEX log_at ON log(at);

CREATE TABLE prefs (
    user_id INTEGER PRIMARY KEY,
    data TEXT NOT NULL DEFAULT '{}'
);

-- What the toast's Undo puts back: a snapshot of the rows an action changed, for its author only.
CREATE TABLE undo (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    created_at REAL NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX undo_user ON undo(user_id, created_at);
