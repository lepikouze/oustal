"""1.1.0: a mood on each greeting. Python migrations get a connection inside the core's transaction."""


def migrate(conn):
    conn.execute("ALTER TABLE greetings ADD COLUMN mood TEXT NOT NULL DEFAULT ''")
    conn.execute("UPDATE greetings SET mood = 'smile'")
