-- Daily 1.0.0. Feeds, items and stories are shared by the household (a feed followed by several people is fetched
-- once, an article is stored once); sources, topics, profile, reactions, saves, read state, selections and digests
-- belong to one person (owner_id).

CREATE TABLE feeds (
  id INTEGER PRIMARY KEY,
  url TEXT NOT NULL,                       -- the address fetched
  norm TEXT NOT NULL UNIQUE,               -- normalised address: the household's key
  kind TEXT NOT NULL DEFAULT 'rss',        -- rss (RSS / Atom) | github (releases); collect.KINDS lists them
  title TEXT NOT NULL DEFAULT '',
  site TEXT NOT NULL DEFAULT '',
  etag TEXT NOT NULL DEFAULT '',
  modified TEXT NOT NULL DEFAULT '',
  last_try REAL,
  last_ok REAL,
  last_error REAL,
  error TEXT NOT NULL DEFAULT '',
  fails INTEGER NOT NULL DEFAULT 0,
  entries INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL
);

CREATE TABLE topics (
  id INTEGER PRIMARY KEY,
  owner_id INTEGER NOT NULL,
  name TEXT NOT NULL,
  weight REAL NOT NULL DEFAULT 1.0,
  keywords TEXT NOT NULL DEFAULT '',       -- comma separated
  position INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL
);
CREATE INDEX topics_owner ON topics(owner_id, position);

CREATE TABLE sources (
  id INTEGER PRIMARY KEY,
  owner_id INTEGER NOT NULL,
  feed_id INTEGER NOT NULL REFERENCES feeds(id),
  name TEXT NOT NULL DEFAULT '',
  topic_id INTEGER REFERENCES topics(id) ON DELETE SET NULL,
  weight REAL NOT NULL DEFAULT 1.0,
  active INTEGER NOT NULL DEFAULT 1,
  created_at REAL NOT NULL,
  UNIQUE(owner_id, feed_id)
);
CREATE INDEX sources_feed ON sources(feed_id, active);

CREATE TABLE profiles (
  owner_id INTEGER PRIMARY KEY,
  excluded TEXT NOT NULL DEFAULT '',       -- comma separated words
  morning TEXT NOT NULL DEFAULT '06:45',
  evening TEXT NOT NULL DEFAULT '17:45',
  urgent_topic_id INTEGER,
  refresh_asked REAL,                      -- "Actualiser": rank again after the next collection
  created_at REAL NOT NULL
);

CREATE TABLE stories (
  id INTEGER PRIMARY KEY,
  tokens TEXT NOT NULL DEFAULT '',         -- words of the titles, for grouping
  first_seen REAL NOT NULL,
  latest REAL NOT NULL,
  summary TEXT NOT NULL DEFAULT '',
  points TEXT NOT NULL DEFAULT '[]',
  summary_n INTEGER NOT NULL DEFAULT 0,    -- items it was written from (written again when more join)
  summary_full INTEGER NOT NULL DEFAULT 0, -- 1 when every article was read in full
  summary_at REAL,
  summary_lang TEXT NOT NULL DEFAULT ''
);
CREATE INDEX stories_latest ON stories(latest);

CREATE TABLE items (
  id INTEGER PRIMARY KEY,
  feed_id INTEGER NOT NULL REFERENCES feeds(id),
  story_id INTEGER REFERENCES stories(id),
  norm TEXT NOT NULL UNIQUE,
  alt_norm TEXT NOT NULL DEFAULT '',       -- the article an aggregator's entry points to (groups it with that article)
  link TEXT NOT NULL,
  title TEXT NOT NULL,
  author TEXT NOT NULL DEFAULT '',
  published REAL NOT NULL,
  seen_at REAL NOT NULL,
  extract TEXT NOT NULL DEFAULT '',        -- the feed's summary, as text
  feed_html TEXT NOT NULL DEFAULT '',      -- the feed's content, sanitised
  body_html TEXT NOT NULL DEFAULT '',      -- the article read in full, sanitised
  body_text TEXT NOT NULL DEFAULT '',
  read_state TEXT NOT NULL DEFAULT ''      -- '' not tried | full | partial (only the feed's text) | failed
);
CREATE INDEX items_story ON items(story_id);
CREATE INDEX items_seen ON items(seen_at);
CREATE INDEX items_alt ON items(alt_norm);

CREATE TABLE item_feeds (                  -- every feed an article appeared in
  item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  feed_id INTEGER NOT NULL REFERENCES feeds(id),
  PRIMARY KEY(item_id, feed_id)
);
CREATE INDEX item_feeds_feed ON item_feeds(feed_id);

CREATE TABLE marks (                       -- one person's state of a story
  owner_id INTEGER NOT NULL,
  story_id INTEGER NOT NULL,
  read INTEGER NOT NULL DEFAULT 0,
  saved REAL,                              -- when saved for later
  reaction INTEGER NOT NULL DEFAULT 0,     -- 1 thumbs up, -1 thumbs down
  reacted_at REAL,
  PRIMARY KEY(owner_id, story_id)
);
CREATE INDEX marks_story ON marks(story_id);

CREATE TABLE story_tags (                  -- the person's core tags on a story
  owner_id INTEGER NOT NULL,
  story_id INTEGER NOT NULL,
  tag_id INTEGER NOT NULL,
  PRIMARY KEY(owner_id, story_id, tag_id)
);
CREATE INDEX story_tags_story ON story_tags(story_id);

CREATE TABLE selections (                  -- "À la une" of one summary window
  owner_id INTEGER NOT NULL,
  window TEXT NOT NULL,                    -- 2026-11-30-am / 2026-11-30-pm
  story_id INTEGER NOT NULL,
  rank INTEGER NOT NULL,
  score REAL NOT NULL,
  topic_id INTEGER,
  words TEXT NOT NULL DEFAULT '[]',
  PRIMARY KEY(owner_id, window, story_id)
);

CREATE TABLE digests (
  owner_id INTEGER NOT NULL,
  window TEXT NOT NULL,
  created_at REAL NOT NULL,
  bullets TEXT NOT NULL DEFAULT '[]',      -- [{"text": "...", "stories": [ids]}]
  ai INTEGER NOT NULL DEFAULT 0,           -- 0: the model was not available, the bullets are the titles
  PRIMARY KEY(owner_id, window)
);

CREATE TABLE notified (                    -- "urgent" notifications sent, once per story and person
  owner_id INTEGER NOT NULL,
  story_id INTEGER NOT NULL,
  sent_at REAL NOT NULL,
  PRIMARY KEY(owner_id, story_id)
);

CREATE TABLE proposals (                   -- profile changes suggested by the reactions, never applied silently
  id INTEGER PRIMARY KEY,
  owner_id INTEGER NOT NULL,
  kind TEXT NOT NULL,                      -- source_up | source_down | topic_up | topic_down
  target_id INTEGER NOT NULL,
  value REAL NOT NULL,
  state TEXT NOT NULL DEFAULT 'open',      -- open | applied | dismissed
  created_at REAL NOT NULL
);
CREATE INDEX proposals_owner ON proposals(owner_id, state);

CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
