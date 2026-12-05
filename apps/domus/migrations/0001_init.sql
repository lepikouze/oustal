-- Domus 1.0.0. A place (a house, a flat, a second home, a cellar…) belongs to the account that creates it (owner_id)
-- and is shared with other accounts to read or to read and write (place_members). Everything else hangs from a place
-- and carries its place_id. Shapes are lists of points in centimetres; amounts are integers in cents (euros); files are
-- kept in the app's files folder under a random name (papers.stored).
CREATE TABLE places (
    id INTEGER PRIMARY KEY,
    owner_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'house',        -- house, flat, second_home, cellar, garage, box, other
    address TEXT NOT NULL DEFAULT '',
    emoji TEXT NOT NULL DEFAULT '🏠',
    color INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    cal_user_id INTEGER,                       -- whose calendar receives the upkeep (NULL: none)
    cal_calendar_id INTEGER,
    cal_dirty INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX places_owner ON places(owner_id);

CREATE TABLE place_members (
    place_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    role TEXT NOT NULL DEFAULT 'write',        -- read, write
    added_at REAL NOT NULL,
    PRIMARY KEY (place_id, user_id)
);
CREATE INDEX place_members_user ON place_members(user_id);

-- Levels of a place (basement, ground floor, first floor, outside…), with an optional background picture of the plan
-- and its scale: bg_scale centimetres per pixel of the picture, placed at (bg_x, bg_y) cm.
CREATE TABLE levels (
    id INTEGER PRIMARY KEY,
    place_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    bg_paper_id INTEGER,
    bg_scale REAL,
    bg_x REAL NOT NULL DEFAULT 0,
    bg_y REAL NOT NULL DEFAULT 0,
    bg_w INTEGER,
    bg_h INTEGER
);
CREATE INDEX levels_place ON levels(place_id);

-- Rooms: a shape (JSON [[x, y], …] in cm, empty until drawn), a typed area (m² × 100) when there is no shape.
CREATE TABLE rooms (
    id INTEGER PRIMARY KEY,
    place_id INTEGER NOT NULL,
    level_id INTEGER,
    name TEXT NOT NULL,
    points TEXT NOT NULL DEFAULT '[]',
    color INTEGER NOT NULL DEFAULT 0,
    area_typed INTEGER,                        -- hundredths of m² (1250 = 12,50 m²)
    notes TEXT NOT NULL DEFAULT '',
    position INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX rooms_place ON rooms(place_id);

-- Storage spots of a room (wardrobe, shelf, box no. 3): one level only. bulk = a catch-all box of loose things.
CREATE TABLE spots (
    id INTEGER PRIMARY KEY,
    place_id INTEGER NOT NULL,
    room_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    bulk INTEGER NOT NULL DEFAULT 0,
    position INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX spots_place ON spots(place_id);

-- Equipment and things. kind: "thing" (a full record) or "loose" (a loose thing in a spot: name, quantity, category).
-- Clothes are things of category "clothing" with a type, a colour and a style or season.
CREATE TABLE items (
    id INTEGER PRIMARY KEY,
    place_id INTEGER NOT NULL,
    room_id INTEGER,
    spot_id INTEGER,
    kind TEXT NOT NULL DEFAULT 'thing',
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    brand TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    serial TEXT NOT NULL DEFAULT '',
    bought_on TEXT,                            -- YYYY-MM-DD
    bought_at TEXT NOT NULL DEFAULT '',
    price INTEGER,                             -- cents
    warranty_months INTEGER,
    warranty_end TEXT,                         -- YYYY-MM-DD (computed from the purchase, or typed)
    qty INTEGER NOT NULL DEFAULT 1,
    state TEXT NOT NULL DEFAULT 'in_use',      -- in_use, broken, lent, given, thrown
    notes TEXT NOT NULL DEFAULT '',
    photo_paper_id INTEGER,
    pos_x REAL,                                -- position on the plan, cm (NULL: placed in its room automatically)
    pos_y REAL,
    clothing_type TEXT NOT NULL DEFAULT '',
    colour TEXT NOT NULL DEFAULT '',
    style TEXT NOT NULL DEFAULT '',
    created_by INTEGER,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX items_place ON items(place_id);
CREATE INDEX items_spot ON items(spot_id);

-- Papers: a file kept on disk (stored: its random name in the files folder), attached to an item, a room or the place.
-- pending = sent for reading by the AI and not yet saved with an item (removed after a day).
CREATE TABLE papers (
    id INTEGER PRIMARY KEY,
    place_id INTEGER NOT NULL,
    item_id INTEGER,
    room_id INTEGER,
    kind TEXT NOT NULL DEFAULT 'other',        -- invoice, warranty, manual, quote, contract, diagnostic, plan, photo, other
    title TEXT NOT NULL,
    doc_date TEXT,
    amount INTEGER,                            -- cents
    stored TEXT NOT NULL,
    orig_name TEXT NOT NULL DEFAULT '',
    mime TEXT NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    pending INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER,
    created_at REAL NOT NULL
);
CREATE INDEX papers_place ON papers(place_id);
CREATE INDEX papers_item ON papers(item_id);

-- Planned upkeep: every N months from the last time, or once a year on a date (month_day "MM-DD").
CREATE TABLE upkeep (
    id INTEGER PRIMARY KEY,
    place_id INTEGER NOT NULL,
    item_id INTEGER,
    room_id INTEGER,
    title TEXT NOT NULL,
    every_months INTEGER NOT NULL DEFAULT 12,
    month_day TEXT,
    last_done TEXT,
    next_due TEXT,
    remind_days INTEGER NOT NULL DEFAULT 0,
    required INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    notes TEXT NOT NULL DEFAULT '',
    template TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX upkeep_place ON upkeep(place_id);

-- What was done: upkeep or a repair, by us or a tradesperson, its cost and the paper that goes with it.
CREATE TABLE interventions (
    id INTEGER PRIMARY KEY,
    place_id INTEGER NOT NULL,
    upkeep_id INTEGER,
    item_id INTEGER,
    kind TEXT NOT NULL DEFAULT 'upkeep',       -- upkeep, repair, other
    day TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    who TEXT NOT NULL DEFAULT '',
    cost INTEGER,                              -- cents
    notes TEXT NOT NULL DEFAULT '',
    paper_id INTEGER,
    created_by INTEGER,
    created_at REAL NOT NULL
);
CREATE INDEX interventions_place ON interventions(place_id);

-- The core's tags (personal to each account) on an item.
CREATE TABLE item_tags (
    place_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    tag_id INTEGER NOT NULL,
    PRIMARY KEY (item_id, user_id, tag_id)
);
CREATE INDEX item_tags_user ON item_tags(user_id, tag_id);

-- Upkeep written in the Calendar (ref "u<upkeep id>"), with what was sent last time.
CREATE TABLE cal_events (
    place_id INTEGER NOT NULL,
    ref TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    calendar_id INTEGER,
    event_id INTEGER NOT NULL,
    sig TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (place_id, ref)
);

-- What "Undo" puts back: the place's rows (of the tables a change touches) as they were before it.
CREATE TABLE undo (
    token TEXT PRIMARY KEY,
    user_id INTEGER,
    place_id INTEGER,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at REAL NOT NULL
);
