-- Trips 1.0.0. A trip belongs to the account that creates it (owner_id) and can be shared with other accounts to read
-- or to read and write (trip_members). Everything else hangs from a trip. Booking times are wall-clock local times
-- (YYYY-MM-DDTHH:MM) with the IANA zone of that place beside them; amounts are integers in the minor unit of their own
-- currency (cents), with the currency's ISO code.
CREATE TABLE trips (
    id INTEGER PRIMARY KEY,
    owner_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    emoji TEXT NOT NULL DEFAULT '✈️',
    color INTEGER NOT NULL DEFAULT 0,
    start_date TEXT,                           -- YYYY-MM-DD
    end_date TEXT,
    status TEXT NOT NULL DEFAULT 'planning',   -- planning, booked, done (in progress comes from the dates)
    notes TEXT NOT NULL DEFAULT '',
    currency TEXT NOT NULL DEFAULT 'EUR',
    budget TEXT NOT NULL DEFAULT '{}',         -- JSON {category: minor units of the trip's currency}
    passport_months INTEGER NOT NULL DEFAULT 6,
    cal_user_id INTEGER,                       -- whose calendar receives the trip's events (NULL: none)
    cal_calendar_id INTEGER,
    cal_journeys INTEGER NOT NULL DEFAULT 0,   -- also one event per flight or train
    cal_dirty INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX trips_owner ON trips(owner_id);
CREATE INDEX trips_dates ON trips(start_date, end_date);

CREATE TABLE trip_members (
    trip_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    role TEXT NOT NULL DEFAULT 'write',        -- read, write
    added_at REAL NOT NULL,
    PRIMARY KEY (trip_id, user_id)
);
CREATE INDEX trip_members_user ON trip_members(user_id);

CREATE TABLE destinations (
    id INTEGER PRIMARY KEY,
    trip_id INTEGER NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    name TEXT NOT NULL,
    country TEXT NOT NULL DEFAULT '',
    tz TEXT NOT NULL DEFAULT '',
    start_date TEXT,
    end_date TEXT,
    notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX destinations_trip ON destinations(trip_id, position);

CREATE TABLE travellers (
    id INTEGER PRIMARY KEY,
    trip_id INTEGER NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    name TEXT NOT NULL,
    user_id INTEGER,                           -- the Oustal account this traveller is ("c'est moi")
    kind TEXT NOT NULL DEFAULT 'adult',        -- adult, child, baby
    passport_country TEXT NOT NULL DEFAULT ''
);
CREATE INDEX travellers_trip ON travellers(trip_id, position);

CREATE TABLE bookings (
    id INTEGER PRIMARY KEY,
    trip_id INTEGER NOT NULL,
    type TEXT NOT NULL DEFAULT 'other',        -- flight, stay, car, train, bus, ferry, tour, ticket, insurance, other
    title TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'confirmed',  -- confirmed, pending, cancelled
    start_local TEXT NOT NULL DEFAULT '',      -- YYYY-MM-DDTHH:MM, local wall time
    start_tz TEXT NOT NULL DEFAULT '',
    end_local TEXT NOT NULL DEFAULT '',
    end_tz TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL DEFAULT '',         -- airline, hotel, company
    number TEXT NOT NULL DEFAULT '',           -- flight or train number
    from_code TEXT NOT NULL DEFAULT '',        -- IATA codes of a flight
    to_code TEXT NOT NULL DEFAULT '',
    from_place TEXT NOT NULL DEFAULT '',       -- stations, ports, pick-up places
    to_place TEXT NOT NULL DEFAULT '',
    terminal TEXT NOT NULL DEFAULT '',
    seat TEXT NOT NULL DEFAULT '',
    cabin TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    confirmation TEXT NOT NULL DEFAULT '',
    cost INTEGER,                              -- minor units of currency
    currency TEXT NOT NULL DEFAULT 'EUR',
    paid INTEGER NOT NULL DEFAULT 0,
    travellers TEXT NOT NULL DEFAULT '[]',     -- JSON traveller ids ([] = everyone)
    url TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'manual',     -- manual, pasted, ai
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX bookings_trip ON bookings(trip_id, start_local);

CREATE TABLE days (
    trip_id INTEGER NOT NULL,
    day TEXT NOT NULL,
    theme TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    tz TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (trip_id, day)
);

-- Activities of a day (day set) and ideas (day NULL): placing an idea on a day only sets its day.
CREATE TABLE items (
    id INTEGER PRIMARY KEY,
    trip_id INTEGER NOT NULL,
    day TEXT,
    position REAL NOT NULL DEFAULT 0,
    time TEXT NOT NULL DEFAULT '',             -- HH:MM, "" = any time
    duration_min INTEGER,
    type TEXT NOT NULL DEFAULT 'activity',     -- activity, food, transport, stay, flight, note
    title TEXT NOT NULL,
    place TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    area TEXT NOT NULL DEFAULT '',
    cost INTEGER,
    currency TEXT NOT NULL DEFAULT 'EUR',
    url TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'planned',    -- idea, planned, booked, done
    travel_after TEXT NOT NULL DEFAULT '',
    booking_id INTEGER,
    priority TEXT NOT NULL DEFAULT '',         -- must, want, maybe (ideas)
    hours TEXT NOT NULL DEFAULT '',            -- opening hours, as typed
    book_ahead INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX items_trip ON items(trip_id, day, position);

CREATE TABLE packing (
    id INTEGER PRIMARY KEY,
    trip_id INTEGER NOT NULL,
    position REAL NOT NULL DEFAULT 0,
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'other',
    traveller_id INTEGER,                      -- NULL = common
    qty INTEGER NOT NULL DEFAULT 1,
    packed INTEGER NOT NULL DEFAULT 0,
    essential INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX packing_trip ON packing(trip_id, category, position);

CREATE TABLE expenses (
    id INTEGER PRIMARY KEY,
    trip_id INTEGER NOT NULL,
    day TEXT NOT NULL,
    label TEXT NOT NULL,
    amount INTEGER NOT NULL,                   -- minor units of currency
    currency TEXT NOT NULL DEFAULT 'EUR',
    rate REAL,                                 -- units of currency for 1 unit of the trip's, kept from the day it was noted
    category TEXT NOT NULL DEFAULT 'other',
    paid_by INTEGER,                           -- traveller id
    split TEXT NOT NULL DEFAULT 'equal',       -- equal, exact
    shares TEXT NOT NULL DEFAULT '{}',         -- JSON {traveller id: minor units} (exact) or {traveller id: 1} (equal among them)
    booking_id INTEGER,
    created_by INTEGER,
    created_at REAL NOT NULL
);
CREATE INDEX expenses_trip ON expenses(trip_id, day);

CREATE TABLE settlements (
    id INTEGER PRIMARY KEY,
    trip_id INTEGER NOT NULL,
    day TEXT NOT NULL,
    from_id INTEGER NOT NULL,
    to_id INTEGER NOT NULL,
    amount INTEGER NOT NULL,                   -- minor units of the trip's currency
    created_at REAL NOT NULL
);

CREATE TABLE documents (
    id INTEGER PRIMARY KEY,
    trip_id INTEGER NOT NULL,
    traveller_id INTEGER,
    type TEXT NOT NULL DEFAULT 'other',        -- passport, id_card, visa, eta, insurance, vaccination, driving_permit, other
    title TEXT NOT NULL DEFAULT '',
    country TEXT NOT NULL DEFAULT '',
    number_end TEXT NOT NULL DEFAULT '',       -- the last 4 characters of the number, never more
    issued TEXT,
    expires TEXT,
    status TEXT NOT NULL DEFAULT 'done',       -- todo, applied, done
    remind_on TEXT,
    url TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX documents_trip ON documents(trip_id);

CREATE TABLE rates (
    trip_id INTEGER NOT NULL,
    currency TEXT NOT NULL,
    per_home REAL NOT NULL,                    -- units of currency for 1 unit of the trip's currency
    updated TEXT NOT NULL,
    PRIMARY KEY (trip_id, currency)
);

-- The core's tags (personal to each account) on a trip or an idea.
CREATE TABLE tags (
    kind TEXT NOT NULL,                        -- trip, item
    ref_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    tag_id INTEGER NOT NULL,
    PRIMARY KEY (kind, ref_id, user_id, tag_id)
);
CREATE INDEX tags_user ON tags(user_id, tag_id);

-- "Envoyer en tâches": which task of the person stands for which thing to do, so that sending again updates.
CREATE TABLE task_links (
    trip_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    key TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    sig TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (trip_id, user_id, key)
);

-- "Créer une note du voyage": the person's note in Notes.
CREATE TABLE trip_notes (
    trip_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    note_id TEXT NOT NULL,
    PRIMARY KEY (trip_id, user_id)
);

-- Events written in the Calendar (ref: "trip" or "b<booking id>"), with what was sent last time.
CREATE TABLE cal_events (
    trip_id INTEGER NOT NULL,
    ref TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    calendar_id INTEGER,
    event_id INTEGER NOT NULL,
    sig TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (trip_id, ref)
);

-- What "Undo" puts back: rows as they were before a change, and the rows it created.
CREATE TABLE undo (
    token TEXT PRIMARY KEY,
    user_id INTEGER,
    trip_id INTEGER,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at REAL NOT NULL
);
