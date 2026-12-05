-- Greetings of each person (owner_id = Oustal user id).
CREATE TABLE greetings (
    id INTEGER PRIMARY KEY,
    owner_id INTEGER NOT NULL,
    text TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX greetings_owner ON greetings(owner_id, created_at);
