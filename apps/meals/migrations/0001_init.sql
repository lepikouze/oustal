-- Meals 1.0.0. Everything here is shared by the household (recipes, the week's menu, the shopping list, the aisle
-- table); only favourites and the core's tags on a recipe belong to one person (user_id).
CREATE TABLE recipes (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    servings INTEGER NOT NULL DEFAULT 4,
    yield_text TEXT NOT NULL DEFAULT '',
    prep_min INTEGER,
    cook_min INTEGER,
    total_min INTEGER,
    steps TEXT NOT NULL DEFAULT '[]',          -- JSON [{"section": "", "text": ""}]
    keywords TEXT NOT NULL DEFAULT '',         -- categories / cuisine / keywords of an imported page (searched)
    source_url TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    origin TEXT NOT NULL DEFAULT 'manual',     -- manual, import, ai, copy
    photo BLOB,
    photo_rev INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER,
    updated_by INTEGER,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    deleted_at REAL                            -- deleted, kept a while for "Undo"
);
CREATE INDEX recipes_live ON recipes(deleted_at, title);

CREATE TABLE ingredients (
    id INTEGER PRIMARY KEY,
    recipe_id INTEGER NOT NULL,
    position INTEGER NOT NULL,
    section TEXT NOT NULL DEFAULT '',
    original TEXT NOT NULL,
    qty REAL,
    qty2 REAL,
    unit TEXT NOT NULL DEFAULT '',
    food TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    food_key TEXT NOT NULL DEFAULT '',
    lang TEXT NOT NULL DEFAULT 'fr'
);
CREATE INDEX ingredients_recipe ON ingredients(recipe_id, position);

CREATE TABLE recipe_tags (
    recipe_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    tag_id INTEGER NOT NULL,
    PRIMARY KEY (recipe_id, user_id, tag_id)
);
CREATE INDEX recipe_tags_user ON recipe_tags(user_id, tag_id);

CREATE TABLE favourites (
    recipe_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (recipe_id, user_id)
);

-- One meal per day and slot: a recipe (with the servings planned) or a free text ("Restes", "Resto").
CREATE TABLE plan (
    id INTEGER PRIMARY KEY,
    day TEXT NOT NULL,                         -- YYYY-MM-DD
    slot TEXT NOT NULL,                        -- breakfast, lunch, snack, dinner
    recipe_id INTEGER,
    title TEXT NOT NULL DEFAULT '',            -- the free text, or the recipe's title when planned
    servings INTEGER,
    created_by INTEGER,
    created_at REAL NOT NULL,
    UNIQUE (day, slot)
);

CREATE TABLE shopping (
    id INTEGER PRIMARY KEY,
    food TEXT NOT NULL,
    food_key TEXT NOT NULL DEFAULT '',
    qty REAL,
    unit TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    lang TEXT NOT NULL DEFAULT 'fr',
    aisle TEXT NOT NULL DEFAULT 'other',
    checked INTEGER NOT NULL DEFAULT 0,
    sources TEXT NOT NULL DEFAULT '[]',        -- JSON: titles of the recipes it comes from
    manual INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER,
    created_at REAL NOT NULL,
    checked_at REAL
);

-- The household's own lines of the aisle table (they win over the built-in table).
CREATE TABLE aisle_map (
    food_key TEXT PRIMARY KEY,
    aisle TEXT NOT NULL,
    updated_by INTEGER,
    updated_at REAL NOT NULL
);

-- What "Undo" puts back: rows of a table as they were before a change, and the rows the change created.
CREATE TABLE undo (
    token TEXT PRIMARY KEY,
    user_id INTEGER,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
