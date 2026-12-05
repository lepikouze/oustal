"""Checks and migrations run once at every start, before anything else (see ``Core``).

Keys (0.6.0): one master key, ``OUSTAL_SECRET_KEY``, given in the environment and never written to disk.

* Without it, or with a key too short, Oustal refuses to start (``StartupError``), with the command to make one.
* Oustal 0.5.x generated its keys in ``<data>/secrets`` (``key``: the encryption key, ``session``: the session
  signing key). At the first 0.6.0 start, if that folder is there: the key given must be the one in ``secrets/key``
  (the folder is then deleted, and the log says so); a different key refuses the start and nothing is touched. Without
  a ``key`` file, the key already came from the environment: the folder only held the session key, and is deleted.
* A fingerprint of the key (not the key) is kept in the database: a different key at a later start is refused, instead
  of silently losing every sealed value (provider API keys, calendar passwords, tokens). A database without fingerprint
  but with sealed values must open at least one of them with the key given.
* A lost key: ``OUSTAL_KEY_RESET=1`` accepts the new key once. The sealed values of the core are cleared (to be entered
  again); the data itself is not encrypted and stays.

Language (0.6.0): ``OUSTAL_LANG`` is gone; the instance's default language is a setting (Settings → General). The
first 0.6.0 start turns the variable, when set, into that setting; an existing install without it keeps French, the
default of 0.5.x.
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import shutil
import sqlite3

from . import i18n
from .config import StartupError
from .db import get_setting, set_setting

log = logging.getLogger("oustal")
FINGERPRINT = "key_fingerprint"
DEFAULT_LANG = "default_lang"
RESET_VARIABLE = "OUSTAL_KEY_RESET"


def check_key(config):
    """Before the database is opened: the key is given, and matches the key file of a 0.5.x install. Writes nothing."""
    config.check_key()
    folder = config.legacy_secrets_dir
    key_file = folder / "key"
    if key_file.is_file():
        stored = key_file.read_text().strip()
        if stored and not hmac.compare_digest(stored.encode(), config.secret_key.encode()):
            raise StartupError(
                f"OUSTAL_SECRET_KEY is not the key this installation has used so far, which Oustal 0.5 kept in {key_file}. "
                f"Put the content of that file in OUSTAL_SECRET_KEY and start again: Oustal checks it, then deletes the "
                f"folder {folder} (the key then lives only in your environment). Nothing was changed.")


def _sealed_values(conn) -> list[str]:
    """Sealed values the core keeps (settings, account integrations, model providers), for the key check."""
    from .accounts import INTEGRATION_SECRETS
    from .settings import SECRETS
    out = []
    try:
        for group, names in SECRETS.items():
            stored = get_setting(conn, group) or {}
            out += [stored[n] for n in names if isinstance(stored, dict) and stored.get(n)]
        for row in conn.execute("SELECT kind, data FROM user_integrations"):
            data = json.loads(row[1] or "{}")
            out += [data[n] for n in INTEGRATION_SECRETS.get(row[0], ()) if data.get(n)]
        out += [r[0] for r in conn.execute("SELECT api_key FROM ai_providers WHERE api_key != ''")]
    except sqlite3.OperationalError:                    # an old schema: a table is not there yet
        pass
    return out


def check_fingerprint(config, sealer, db_path):
    """Before the schema is upgraded: the key is the one this database was set up with. Reads only."""
    if not db_path.exists():
        return
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        try:
            stored = conn.execute("SELECT value FROM settings WHERE key = ?", (FINGERPRINT,)).fetchone()
        except sqlite3.OperationalError:
            return                                      # an empty database
        if os.environ.get(RESET_VARIABLE) == "1":
            return
        reset = (f"If the key is lost, start once with {RESET_VARIABLE}=1 and a new key: the provider API keys, "
                 f"passwords and tokens kept by Oustal are then cleared and must be entered again; the data itself stays.")
        if stored:
            if not hmac.compare_digest(json.loads(stored[0]), config.key_fingerprint()):
                raise StartupError("OUSTAL_SECRET_KEY is not the key this installation was set up with: give the same "
                                   "key as before. " + reset + " Nothing was changed.")
            return
        values = _sealed_values(conn)
        if values and not any(sealer.opens(v) for v in values):
            raise StartupError("OUSTAL_SECRET_KEY does not open the secrets this installation keeps: give the key it "
                               "used so far. " + reset + " Nothing was changed.")
    finally:
        conn.close()


def accept_key(core):
    """After the checks: record the fingerprint (clearing the sealed values on a key reset) and delete the keys an
    older version left on disk."""
    config = core.config
    with core.db.tx() as conn:
        stored = get_setting(conn, FINGERPRINT)
        if stored != config.key_fingerprint():
            if os.environ.get(RESET_VARIABLE) == "1" and (stored or _sealed_values(conn)):
                _clear_sealed(conn)
                log.warning("%s=1: new master key accepted; the stored secrets were cleared and must be entered again. "
                            "Remove %s now.", RESET_VARIABLE, RESET_VARIABLE)
            set_setting(conn, FINGERPRINT, config.key_fingerprint())
    folder = config.legacy_secrets_dir
    if folder.is_dir():
        shutil.rmtree(folder)
        log.warning("Keys are no longer kept on disk: %s was deleted (the master key is OUSTAL_SECRET_KEY, sessions "
                    "are signed with a key derived from it; everyone signs in again once).", folder)


def _clear_sealed(conn):
    from .accounts import INTEGRATION_SECRETS
    from .settings import SECRETS
    for group, names in SECRETS.items():
        stored = get_setting(conn, group)
        if isinstance(stored, dict):
            set_setting(conn, group, {**stored, **{n: "" for n in names if n in stored}})
    for row in conn.execute("SELECT user_id, kind, data FROM user_integrations").fetchall():
        data = json.loads(row[2] or "{}")
        data.update({n: "" for n in INTEGRATION_SECRETS.get(row[1], ()) if n in data})
        conn.execute("UPDATE user_integrations SET data = ? WHERE user_id = ? AND kind = ?", (json.dumps(data), row[0], row[1]))
    conn.execute("UPDATE ai_providers SET api_key = ''")
    conn.execute("UPDATE registries SET token = ''")


def migrate_language(core, conn):
    """The instance's default language: ``OUSTAL_LANG`` seeds it once; then the variable is ignored."""
    legacy = core.config.legacy_lang
    current = get_setting(conn, DEFAULT_LANG)
    if current is None:
        has_accounts = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] > 0
        if legacy in i18n.LANGS:
            set_setting(conn, DEFAULT_LANG, legacy)
            log.warning("OUSTAL_LANG is deprecated: its value (%s) is now the default language in Settings → General, "
                        "and the variable is ignored from now on. Remove it.", legacy)
        elif has_accounts:
            set_setting(conn, DEFAULT_LANG, i18n.FALLBACK)      # an existing install keeps the default of 0.5.x
    elif legacy:
        log.warning("OUSTAL_LANG is ignored since Oustal 0.6.0 (the default language is set in Settings → General). "
                    "Remove it.")
