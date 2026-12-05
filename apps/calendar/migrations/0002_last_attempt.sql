-- Calendar 1.3.0: when an account was last tried, apart from when it last synced (``last_sync`` is now the last sync
-- that worked). The next pull is planned from the attempt, and a change made here since the attempt is sent at once.
ALTER TABLE accounts ADD COLUMN last_attempt REAL;
UPDATE accounts SET last_attempt = last_sync;
