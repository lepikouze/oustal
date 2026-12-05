-- Meals 1.1.0. What each shopping item took from the week's menu: one row per planned meal and ingredient (week,
-- day, slot, recipe, position of the ingredient in the recipe) with the quantity it added. Adding the same week again
-- updates or skips those quantities instead of adding them twice; items typed in by hand have no row and never change.
CREATE TABLE shopping_links (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL,
    week TEXT NOT NULL,
    day TEXT NOT NULL,
    slot TEXT NOT NULL,
    recipe_id INTEGER NOT NULL,
    idx INTEGER NOT NULL,
    qty REAL,
    unit TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    UNIQUE (week, day, slot, recipe_id, idx)
);
CREATE INDEX shopping_links_item ON shopping_links(item_id);
