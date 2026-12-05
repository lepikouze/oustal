#!/usr/bin/env python3
"""Package and publish Oustal apps.

    python tools/oustal_apps.py check   apps/hello                 validate the manifest, migrations and news.toml
    python tools/oustal_apps.py package apps/hello -o dist/        build dist/hello-1.1.0.tar.gz (+ .sha256, oustal-app.json)
    python tools/oustal_apps.py publish apps/hello --registry-dir /srv/registry
    python tools/oustal_apps.py publish apps/hello --forgejo https://git.example.org/lepikouze
        (the package owner is the last segment of the address; credentials: REGISTRY_USER + REGISTRY_TOKEN, the same
        secrets that push the image; OUSTAL_PACKAGES_TOKEN overrides them)
    python tools/oustal_apps.py github-registry apps/tasks apps/notes --repo lepikouze/oustal --tag v0.6.0 \
        --out dist/github [--previous apps.json]
        builds the files of a GitHub registry release, to attach as release assets by hand: the archives, their
        .sha256, and apps.json, the index the store reads from the latest release (cumulative: --previous is the
        apps.json of the latest release so far, whose versions are kept with their URLs). Nothing is uploaded.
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


def github_registry(folders: list[Path], repo: str, tag: str, out: Path, previous: Path | None = None) -> dict:
    """The assets of a GitHub registry release in ``out``: ``<id>-<version>.tar.gz`` (+ ``.sha256``) for each app
    folder, and ``apps.json``. A version already in ``previous`` keeps its entry (its archive stays attached to its
    own release); the same version with another archive is refused (published versions are immutable)."""
    import json
    import time
    from oustal.appsys.store import INDEX, normalise_repo
    repo = normalise_repo(repo)
    if not tag or "/" in tag:
        raise SystemExit("--tag: the release tag, e.g. v0.6.0")
    index = {"format": 1, "repo": repo, "tag": tag, "apps": {}}
    if previous:
        old = json.loads(Path(previous).read_text(encoding="utf-8"))
        if old.get("repo") not in (None, repo):
            raise SystemExit(f"{previous} is the index of {old.get('repo')}, not {repo}")
        index["apps"] = old.get("apps") or {}
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for folder in folders:
        m = check(folder)
        with tempfile.TemporaryDirectory() as tmp:
            archive, digest, meta = build_archive(folder, Path(tmp))
            versions = index["apps"].setdefault(m.id, {}).setdefault("versions", {})
            known = versions.get(m.version)
            if known:
                if known.get("sha256") != digest:
                    raise SystemExit(f"{m.id} {m.version} is already published with another archive: bump its version")
                print(f"{m.id} {m.version}: already published, kept")
                continue
            for path in (archive, Path(tmp) / (archive.name + ".sha256")):
                (out / path.name).write_bytes(path.read_bytes())
            manifest = {k: v for k, v in meta.items() if k != "sha256"}
            versions[m.version] = {"url": f"https://github.com/{repo}/releases/download/{tag}/{archive.name}",
                                   "sha256": digest, "manifest": manifest}
            print(f"{m.id} {m.version}: {out / archive.name} ({digest[:12]})")
    index["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    (out / INDEX).write_text(json.dumps(index, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return index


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
    u.add_argument("--forgejo", help="the registry address with the package owner: https://git.example.org/lepikouze")
    u.add_argument("--owner", help="before 0.6.0: the owner, when --forgejo is the bare server address")
    h = sub.add_parser("github-registry")
    h.add_argument("folders", type=Path, nargs="+")
    h.add_argument("--repo", required=True)
    h.add_argument("--tag", required=True)
    h.add_argument("-o", "--out", type=Path, required=True)
    h.add_argument("--previous", type=Path)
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
        elif args.forgejo:
            from oustal.appsys.store import StoreError, split_forgejo
            try:
                url, owner = (args.forgejo.rstrip("/"), args.owner) if args.owner else split_forgejo(args.forgejo)
            except StoreError:
                raise SystemExit("--forgejo: give the address with the package owner, e.g. https://git.example.org/lepikouze")
            user, token = credentials()
            if not token:
                raise SystemExit("no registry credentials: set REGISTRY_USER and REGISTRY_TOKEN (or OUSTAL_PACKAGES_TOKEN)")
            print(publish_forgejo(args.folder, url, owner, token, user))
        else:
            raise SystemExit("give --registry-dir or --forgejo")
    elif args.cmd == "github-registry":
        github_registry(args.folders, args.repo, args.tag, args.out, args.previous)
    elif args.cmd == "changed":
        for app_id in changed(args.base):
            print(app_id)


if __name__ == "__main__":
    main()
