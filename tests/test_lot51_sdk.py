"""Core API 1.6: ``AppSpec.account`` — an app lists the person's connected services on the account page; a failing
hook loses its entries, never the page."""
from __future__ import annotations

import oustal_sdk
from conftest import admin_user, write_app

GOOD = '''
from oustal_sdk import AccountEntry, AppSpec

def account(ctx):
    return [AccountEntry(title="Dropbox de " + ctx.user.name, kind="Dropbox", status="warn", detail="à reconnecter",
                         last_sync=None, link="/connect", icon="cloud"), "not an entry"]

APP = AppSpec(account=account)
'''
BAD = '''
from oustal_sdk import AppSpec

def account(ctx):
    raise RuntimeError("boom")

APP = AppSpec(account=account)
'''


def test_sdk_1_6():
    assert tuple(int(x) for x in oustal_sdk.API_VERSION.split(".")) >= (1, 6, 0) and "AccountEntry" in oustal_sdk.__all__       # 1.7.0 since 0.5.2 (additive)
    assert oustal_sdk.AppSpec().account is None
    e = oustal_sdk.AccountEntry(title="x")
    assert (e.status, e.link, e.icon, e.last_sync) == ("ok", "/", "link", None)


def test_account_hook_entries_and_isolation(client, core, tmp_path):
    admin = admin_user(core)
    for app_id, code in (("probe", GOOD), ("broken", BAD)):
        folder = write_app(tmp_path / app_id, app_id=app_id, init_py=code, core_api=">=1.6,<2")
        core.store.install_from_folder(folder, actor=admin)
    entries = core.host.account_entries(admin)
    assert [(a, e.title, e.link) for a, _, e in entries] == [("probe", "Dropbox de Louis", "/apps/probe/connect")] or \
        [(a, e.link) for a, _, e in entries] == [("probe", "/apps/probe/connect")]
    page = client.get("/account").text
    assert 'data-connected="probe"' in page and "à reconnecter" in page and 'data-status="warn"' in page
    assert 'href="/apps/probe/connect"' in page and "À vérifier" in page


def test_an_app_needing_1_6_refuses_an_older_core():
    from oustal.appsys import manifest as m
    good = {"id": "probe", "version": "1.0.0", "core_api": ">=1.6,<2", "name": "Probe", "entrypoint": "probe:APP"}
    assert m.parse(good).compatible("1.6.0") and not m.parse(good).compatible("1.5.0")
