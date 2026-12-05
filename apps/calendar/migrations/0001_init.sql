-- Calendar 1.0.0: calendars (own, shared, synced), their members, events (series, overrides, sync state), labels from
-- the core's tags, connected accounts (CalDAV / iCloud / Google, secrets sealed by the core), subscribe links.

CREATE TABLE accounts (
    id INTEGER PRIMARY KEY,
    owner_id INTEGER NOT NULL,
    kind TEXT NOT NULL,                       -- caldav | icloud | google
    name TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',             -- CalDAV address (discovery starts there)
    username TEXT NOT NULL DEFAULT '',
    secret TEXT NOT NULL DEFAULT '',          -- sealed: password, or Google tokens (JSON)
    status TEXT NOT NULL DEFAULT 'new',       -- new | ok | error | auth
    last_sync REAL,
    last_error TEXT NOT NULL DEFAULT '',
    discovered TEXT NOT NULL DEFAULT '[]',    -- calendars found on the server: [{url, name, color, read_only}]
    created_at REAL NOT NULL
);
CREATE INDEX accounts_owner ON accounts(owner_id);

CREATE TABLE calendars (
    id INTEGER PRIMARY KEY,
    owner_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    color TEXT NOT NULL DEFAULT '#4F7FE0',
    kind TEXT NOT NULL DEFAULT 'local',       -- local | caldav | google | ics
    is_default INTEGER NOT NULL DEFAULT 0,    -- the person's own calendar, made on first visit
    is_group INTEGER NOT NULL DEFAULT 0,      -- a "shared calendar" (Family): every member gets its reminders
    account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    remote_url TEXT NOT NULL DEFAULT '',      -- CalDAV collection, Google calendar id or ICS address
    sync_token TEXT NOT NULL DEFAULT '',
    ctag TEXT NOT NULL DEFAULT '',
    read_only INTEGER NOT NULL DEFAULT 0,
    last_sync REAL,
    last_error TEXT NOT NULL DEFAULT '',
    position INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX calendars_owner ON calendars(owner_id);

CREATE TABLE members (
    calendar_id INTEGER NOT NULL REFERENCES calendars(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    role TEXT NOT NULL DEFAULT 'read',        -- busy (free/busy only) | read (all details) | edit (make changes)
    added_at REAL NOT NULL,
    PRIMARY KEY (calendar_id, user_id)
);
CREATE INDEX members_user ON members(user_id);

CREATE TABLE calendar_prefs (
    calendar_id INTEGER NOT NULL REFERENCES calendars(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    hidden INTEGER NOT NULL DEFAULT 0,        -- unticked in the side list
    PRIMARY KEY (calendar_id, user_id)
);

CREATE TABLE events (
    id INTEGER PRIMARY KEY,
    calendar_id INTEGER NOT NULL REFERENCES calendars(id) ON DELETE CASCADE,
    uid TEXT NOT NULL,
    parent_id INTEGER REFERENCES events(id) ON DELETE CASCADE,   -- set on an override of one occurrence
    recurrence_id TEXT NOT NULL DEFAULT '',   -- the stamp of the occurrence an override replaces
    title TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    all_day INTEGER NOT NULL DEFAULT 0,
    start_at TEXT NOT NULL,                   -- UTC instant 2026-12-01T08:00:00Z, or a date for all-day events
    end_at TEXT NOT NULL,                     -- exclusive (the day after the last one for all-day events)
    tz TEXT NOT NULL DEFAULT 'Europe/Paris',
    rrule TEXT NOT NULL DEFAULT '',
    exdates TEXT NOT NULL DEFAULT '[]',
    reminders TEXT NOT NULL DEFAULT '[]',     -- minutes before the start
    span_start TEXT NOT NULL,                 -- UTC bounds of every occurrence, for range queries
    span_end TEXT NOT NULL,
    created_by INTEGER,
    updated_by INTEGER,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    remote_href TEXT NOT NULL DEFAULT '',     -- CalDAV resource, or Google event id
    etag TEXT NOT NULL DEFAULT '',
    dirty INTEGER NOT NULL DEFAULT 0,         -- changed here, not yet sent to the server
    deleted INTEGER NOT NULL DEFAULT 0,       -- deleted here, the server still has to be told
    remote_updated TEXT NOT NULL DEFAULT ''   -- LAST-MODIFIED / Google "updated" seen at the last sync
);
CREATE UNIQUE INDEX events_uid ON events(calendar_id, uid, recurrence_id);
CREATE INDEX events_span ON events(calendar_id, span_start, span_end);
CREATE INDEX events_parent ON events(parent_id);

CREATE TABLE event_labels (
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    tag_id INTEGER NOT NULL,                  -- one of the person's core tags (decision 13)
    PRIMARY KEY (event_id, user_id)
);

CREATE TABLE feeds (
    user_id INTEGER PRIMARY KEY,
    token TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL
);
