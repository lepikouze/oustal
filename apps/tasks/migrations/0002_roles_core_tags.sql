-- 1.3.0: a shared list's member reads only ('read') or reads and writes ('write', the default: existing shares keep
-- writing); tags move to the core's tags (decision 13), personal to each account like Notes' labels: task_tags keeps
-- which of a person's tags a task carries. The old text tags (tasks.tags) are turned into core tags the first time each
-- person opens the app (tag_migration), then that column is no longer read.
ALTER TABLE list_members ADD COLUMN role TEXT NOT NULL DEFAULT 'write' CHECK (role IN ('read', 'write'));
CREATE TABLE task_tags (
    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    tag_id INTEGER NOT NULL,
    PRIMARY KEY (task_id, user_id, tag_id)
);
CREATE INDEX task_tags_user ON task_tags(user_id, tag_id);
CREATE TABLE tag_migration (
    user_id INTEGER PRIMARY KEY,
    done_at REAL NOT NULL
);
