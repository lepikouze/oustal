#!/usr/bin/env python3
"""Package and publish Oustal apps.

    python tools/oustal_apps.py check   apps/hello                 validate the manifest, migrations and news.toml
    python tools/oustal_apps.py package apps/hello -o dist/        build dist/hello-1.1.0.tar.gz (+ .sha256, oustal-app.json)
    python tools/oustal_apps.py publish apps/hello --registry-dir /srv/registry
    python tools/oustal_apps.py publish apps/hello --forgejo https://git.example.org --owner louis
        (credentials: REGISTRY_USER + REGISTRY_TOKEN, the same secrets that push the image; OUSTAL_PACKAGES_TOKEN overrides them)
    python tools/oustal_apps.py changed --base <git ref>          apps whose folder changed since <ref>, one per line

Publishing to Forgejo uploads the three files to the generic package registry:
``PUT <forgejo>/api/packages/<owner>/generic/oustal-<id>/<version>/<file>``. A version that already exists is
skipped (published versions are immutable: bump the version in oustal-app.toml to publish again).
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from oustal.appsys import manifest as manifest_mod  # noqa: E402
from oustal.appsys import news as news_mod  # noqa: E402
from oustal.appsys.store import archive_name, build_archive, publish_local  # noqa: E402
from oustal_sdk import migrations  # noqa: E402


def check(folder: Path) -> manifest_mod.Manifest:
    m = manifest_mod.load(folder)
    migrations.discover(folder / "migrations")
    for lang in ("fr", "en"):
        if not (folder / "locales" / f"{lang}.json").is_file():
            raise SystemExit(f"{folder}: locales/{lang}.json is missing")
    if not m.compatible():
        raise SystemExit(f"{m.id} {m.version}: core_api {m.core_api} does not accept this SDK")
    check_news(folder, m.id, m.version)
    return m


def check_news(folder: Path, app_id: str, version: str) -> list[dict]:
    """news.toml must exist, be valid and have an entry for the manifest's version (a version bump without news for
    the people who use the app fails here, so in the apps workflow too)."""
    if not (folder / news_mod.FILENAME).is_file():
        raise SystemExit(f"{app_id} {version}: {news_mod.FILENAME} is missing (user-facing news, see docs/apps.md)")
    try:
        releases = news_mod.load(folder)
    except news_mod.NewsError as exc:
        raise SystemExit(f"{app_id} {version}: {exc}")
    if not news_mod.has(releases, version):
        raise SystemExit(f"{app_id} {version}: {news_mod.FILENAME} has no entry for version {version}")
    return releases


def credentials(env=None) -> tuple[str, str]:
    """(user, token) for the package registry, in this order: OUSTAL_PACKAGES_TOKEN (an explicit override, token
    header), REGISTRY_USER + REGISTRY_TOKEN (basic auth: the user-level secrets CI already uses to push images, with
    package write), then FORGEJO_TOKEN (handy locally; in Forgejo Actions it is the automatic job token, which cannot
    write packages, so it only comes last)."""
    env = os.environ if env is None else env
    if env.get("OUSTAL_PACKAGES_TOKEN"):
        return "", env["OUSTAL_PACKAGES_TOKEN"]
    if env.get("REGISTRY_TOKEN"):
        return env.get("REGISTRY_USER", ""), env["REGISTRY_TOKEN"]
    return "", env.get("FORGEJO_TOKEN", "")


def _auth_headers(user: str, token: str) -> list[dict]:
    """Headers to try in turn: basic auth (user + token) when a user is given, then the token header."""
    import base64
    tries = [{"Authorization": "Basic " + base64.b64encode(f"{user}:{token}".encode()).decode()}] if user else []
    return tries + [{"Authorization": f"token {token}"}]


def _whoami(client, url: str) -> str:
    """Who the registry sees (for the error message; never prints the secret)."""
    try:
        r = client.get(f"{url.rstrip('/')}/api/v1/user")
        return f"HTTP {r.status_code}" + (f", signed in as {r.json().get('login')}" if r.status_code == 200 else "")
    except Exception as exc:                       # diagnostics only
        return f"unknown ({type(exc).__name__})"


def publish_forgejo(folder: Path, url: str, owner: str, token: str, user: str = "") -> str:
    import httpx
    m = check(folder)
    base = f"{url.rstrip('/')}/api/packages/{owner}/generic/oustal-{m.id}/{m.version}"
    tries = _auth_headers(user, token)
    with tempfile.TemporaryDirectory() as tmp:
        archive, digest, _ = build_archive(folder, Path(tmp))
        files = (archive, Path(tmp) / (archive.name + ".sha256"), Path(tmp) / "oustal-app.json")
        for i, headers in enumerate(tries):
            with httpx.Client(headers=headers, timeout=60) as client:
                probe = client.get(f"{base}/oustal-app.json")
                if probe.status_code == 200:
                    return f"{m.id} {m.version}: already published, skipped"
                for path in files:
                    r = client.put(f"{base}/{path.name}", content=path.read_bytes())
                    if r.status_code == 401 and i + 1 < len(tries) and path == files[0]:
                        break                      # this way of signing in is refused: try the next one
                    if r.status_code not in (200, 201):
                        raise SystemExit(f"upload of {path.name} failed: HTTP {r.status_code} {r.text[:200]} "
                                         f"(registry user check: {_whoami(client, url)})")
                else:
                    return f"{m.id} {m.version}: published ({digest[:12]})"
    raise SystemExit("upload failed")


def changed(base: str) -> list[str]:
    out = subprocess.run(["git", "diff", "--name-only", base, "HEAD", "--", "apps"], cwd=ROOT, capture_output=True,
                         text=True, check=True).stdout
    ids = sorted({Path(p).parts[1] for p in out.splitlines() if len(Path(p).parts) > 2})
    return [i for i in ids if (ROOT / "apps" / i / manifest_mod.FILENAME).is_file()]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("folder", type=Path)
    k = sub.add_parser("package")
    k.add_argument("folder", type=Path)
    k.add_argument("-o", "--out", type=Path, default=ROOT / "dist")
    u = sub.add_parser("publish")
    u.add_argument("folder", type=Path)
    u.add_argument("--registry-dir", type=Path)
    u.add_argument("--forgejo")
    u.add_argument("--owner")
    g = sub.add_parser("changed")
    g.add_argument("--base", required=True)
    args = p.parse_args(argv)

    if args.cmd == "check":
        m = check(args.folder)
        print(f"{m.id} {m.version}: ok (schema {migrations.latest(args.folder / 'migrations')})")
    elif args.cmd == "package":
        check(args.folder)
        archive, digest, meta = build_archive(args.folder, args.out)
        print(f"{archive} sha256={digest}")
    elif args.cmd == "publish":
        if args.registry_dir:
            m = check(args.folder)
            target = publish_local(args.folder, args.registry_dir)
            print(f"{m.id} {m.version}: {target / archive_name(m.id, m.version)}")
        elif args.forgejo and args.owner:
            user, token = credentials()
            if not token:
                raise SystemExit("no registry credentials: set REGISTRY_USER and REGISTRY_TOKEN (or OUSTAL_PACKAGES_TOKEN)")
            print(publish_forgejo(args.folder, args.forgejo, args.owner, token, user))
        else:
            raise SystemExit("give --registry-dir or --forgejo with --owner")
    elif args.cmd == "changed":
        for app_id in changed(args.base):
            print(app_id)


if __name__ == "__main__":
    main()
