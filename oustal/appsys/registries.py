"""The app registries the store reads, kept in the core database (table ``registries``).

* The official registry is not a row: it is always there (``Config.official_registry``, the GitHub releases of
  ``lepikouze/oustal``), cannot be removed or disabled; only an optional read token can be set (a private repository).
* Added registries: a Forgejo/Gitea generic package registry (one address, the owner being the last segment of its
  path), a GitHub repository, a folder. An optional read token is sealed with the core key.
* A registry given by an environment variable (``OUSTAL_STORE_URL`` + ``OUSTAL_STORE_TOKEN``, or ``OUSTAL_STORE_DIR``)
  is written as a row at start and stays read-only while the variable is set (``env``); without the variable it becomes
  an ordinary row.

Source ids, as stored with each installed app (``apps.source``): ``official``, ``bundled`` (the archives shipped in
the image), ``registry:<row id>``, ``folder`` (installed from a source folder: development, tests), ``""`` (unknown).
"""
from __future__ import annotations

import logging
import time

from ..db import all_, get_setting, one, set_setting
from .store import BUNDLED, OFFICIAL, LocalRegistry, StoreError, normalise_repo, reader_for, split_forgejo

log = logging.getLogger("oustal.store")
KINDS = ("forgejo", "github", "local")
ENV_URL, ENV_DIR = "OUSTAL_STORE_URL", "OUSTAL_STORE_DIR"


def source_id(row_id) -> str:
    return f"registry:{row_id}"


def row_id(source: str):
    if source and source.startswith("registry:") and source[9:].isdigit():
        return int(source[9:])
    return None


def parse_spec(spec: str) -> tuple[str, str]:
    """``github:owner/repo``, ``forgejo:https://host/owner``, ``local:/folder`` (or a bare folder path)."""
    spec = (spec or "").strip()
    kind, sep, address = spec.partition(":")
    if sep and kind in KINDS:
        return kind, address
    return "local", spec


def normalise(kind: str, address: str) -> str:
    """The address as stored (``StoreError("store.err.address")`` when it is not valid for the kind)."""
    if kind not in KINDS:
        raise StoreError("store.err.address", kind)
    if kind == "forgejo":
        url, owner = split_forgejo(address)
        return f"{url}/{owner}"
    if kind == "github":
        return normalise_repo(address)
    address = (address or "").strip()
    if not address:
        raise StoreError("store.err.address", "")
    return address.rstrip("/") or "/"


class Registries:
    def __init__(self, core):
        self.core = core

    # --- Reading -----------------------------------------------------------------------------------------------------
    def official(self) -> dict:
        kind, address = parse_spec(self.core.config.official_registry)
        token = self.core.settings.get("official_registry")
        return {"id": OFFICIAL, "kind": kind, "address": address, "official": True, "env": "", "removable": False,
                "has_token": token["has_token"]}

    def rows(self, conn=None) -> list[dict]:
        if conn is None:
            with self.core.db.tx() as c:
                return self.rows(c)
        out = []
        for r in all_(conn, "SELECT * FROM registries ORDER BY id"):
            out.append({"id": source_id(r["id"]), "row": r["id"], "kind": r["kind"], "address": r["address"],
                        "official": False, "env": r["env"], "removable": not r["env"], "has_token": bool(r["token"]),
                        "_sealed": r["token"]})
        return out

    def all(self) -> list[dict]:
        """The official registry first, then the added ones (oldest first)."""
        return [self.official()] + self.rows()

    def get(self, source: str):
        return next((r for r in self.all() if r["id"] == source), None)

    def reader(self, source: str):
        """The reader of a registry (``None`` for an unknown source)."""
        if source == OFFICIAL:
            off = self.official()
            token = self.core.settings.get("official_registry")["token"] if off["has_token"] else ""
            return reader_for(self.core, off["kind"], off["address"], token)
        desc = self.get(source)
        if desc is None:
            return None
        token = self.core.sealer.unseal(desc["_sealed"]) if desc["_sealed"] else ""
        return reader_for(self.core, desc["kind"], desc["address"], token)

    # --- Changes (Settings → Apps) ------------------------------------------------------------------------------------
    def add(self, kind: str, address: str, token: str = "", conn=None, env: str = "", sealed: str | None = None) -> str:
        if conn is None:
            with self.core.db.tx() as c:
                return self.add(kind, address, token, c, env, sealed)
        address = normalise(kind, address)
        if kind == parse_spec(self.core.config.official_registry)[0] and address == normalise(*parse_spec(self.core.config.official_registry)):
            raise StoreError("store.err.duplicate", address)
        if one(conn, "SELECT id FROM registries WHERE kind = ? AND address = ?", kind, address):
            raise StoreError("store.err.duplicate", address)
        sealed = sealed if sealed is not None else (self.core.sealer.seal(token.strip()) if token and token.strip() else "")
        cur = conn.execute("INSERT INTO registries(kind, address, token, env, created_at) VALUES (?,?,?,?,?)",
                           (kind, address, sealed, env, time.time()))
        return source_id(cur.lastrowid)

    def remove(self, source: str):
        rid = row_id(source)
        with self.core.db.tx() as conn:
            row = one(conn, "SELECT * FROM registries WHERE id = ?", rid) if rid else None
            if row is None:
                raise StoreError("store.err.unknown_registry", source)
            if row["env"]:
                raise StoreError("store.err.registry_env", row["env"])
            conn.execute("DELETE FROM registries WHERE id = ?", (rid,))

    def set_official_token(self, token: str, clear=False):
        self.core.settings.save("official_registry", {"token": token.strip()}, clear=("token",) if clear else ())

    # --- At start ------------------------------------------------------------------------------------------------------
    def migrate(self, conn):
        """Before 0.6.0 there was one registry: from the variables (``OUSTAL_STORE_URL`` + ``_OWNER`` + ``_TOKEN``,
        else ``OUSTAL_STORE_DIR``) or from the setting ``store``. They become rows, and the apps installed then get
        their source. Runs at every start (the variables are synchronised), each step only once."""
        legacy = self._migrate_setting(conn)
        env_url = self._sync_env(conn, ENV_URL, "forgejo", self.core.config.env_store_address(), self.core.config.store_token)
        env_dir = self._sync_env(conn, ENV_DIR, "local", self.core.config.store_dir, "")
        if get_setting(conn, "sources_migrated") is None:
            self._migrate_sources(conn, env_url or legacy or env_dir)
            set_setting(conn, "sources_migrated", {"at": time.time()})

    def _migrate_setting(self, conn):
        old = get_setting(conn, "store")
        if old is None:
            return None
        conn.execute("DELETE FROM settings WHERE key = 'store'")
        try:
            if old.get("kind") == "local" and old.get("dir"):
                sid = self.add("local", old["dir"], conn=conn)
            elif old.get("kind", "forgejo") == "forgejo" and old.get("url") and old.get("owner"):
                sid = self.add("forgejo", f"{old['url'].rstrip('/')}/{old['owner']}", conn=conn, sealed=old.get("token") or "")
            else:
                return None
        except StoreError as exc:
            log.warning("the registry set in Settings before 0.6.0 was not kept: %s", exc)
            return None
        log.info("the registry set in Settings before 0.6.0 is now in the registries list (%s)", sid)
        return sid

    def _sync_env(self, conn, variable, kind, address, token):
        """The row of a registry given by ``variable``: created or updated while it is set, released when it is not."""
        row = one(conn, "SELECT * FROM registries WHERE env = ?", variable)
        if not address:
            if row:
                conn.execute("UPDATE registries SET env = '' WHERE id = ?", (row["id"],))
            return None
        try:
            address = normalise(kind, address)
        except StoreError as exc:
            log.warning("%s is not a valid registry address: %s", variable, exc.detail)
            return None
        sealed = self.core.sealer.seal(token) if token else ""
        if row is None:
            row = one(conn, "SELECT * FROM registries WHERE kind = ? AND address = ?", kind, address)
        if row is None:
            return self.add(kind, address, conn=conn, env=variable, sealed=sealed)
        if row["address"] != address or row["kind"] != kind or self.core.sealer.unseal(row["token"]) != token or row["env"] != variable:
            conn.execute("UPDATE registries SET kind = ?, address = ?, token = ?, env = ? WHERE id = ?",
                         (kind, address, sealed, variable, row["id"]))
        return source_id(row["id"])

    def _migrate_sources(self, conn, legacy):
        """Apps installed before 0.6.0: those installed from the image on the first start (and still at a bundled
        version) keep ``bundled``; the others come from the registry of that time."""
        rows = all_(conn, "SELECT id, version FROM apps WHERE source = ''")
        if not rows:
            return
        seeded = set((get_setting(conn, "bundled_seeded") or {}).get("apps") or [])
        bundled = {}
        folder = self.core.config.bundled_dir
        if folder:
            try:
                bundled = LocalRegistry(folder).packages()
            except StoreError:
                bundled = {}
        for r in rows:
            in_image = r["version"] in bundled.get(r["id"], [])
            if r["id"] in seeded and (in_image or legacy is None):
                source = BUNDLED
            elif legacy:
                source = legacy
            elif r["id"] in bundled:
                source = BUNDLED
            else:
                source = ""
            conn.execute("UPDATE apps SET source = ? WHERE id = ?", (source, r["id"]))
            log.info("app %s %s: source %s", r["id"], r["version"], source or "unknown")
