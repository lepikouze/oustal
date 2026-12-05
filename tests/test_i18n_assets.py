"""Every interface text exists in French and English, every icon used exists, the fonts are served locally."""
import json
import re

import pytest

from conftest import ROOT
from oustal import i18n, icons

CORE = ROOT / "oustal"
APPS = sorted(p for p in (ROOT / "apps").iterdir() if (p / "oustal-app.toml").exists())


def load(folder, lang):
    return json.loads((folder / f"{lang}.json").read_text(encoding="utf-8"))


def used_keys(paths):
    keys = set()
    for path in paths:
        text = path.read_text(encoding="utf-8")
        keys |= set(re.findall(r"""\bt\(\s*['"]([a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+)['"]""", text))
        keys |= set(re.findall(r"""flash\(request,\s*['"]([a-z][a-z0-9_.]+)['"]""", text))
        keys |= set(re.findall(r"""(?:AccountError|LLMError|MailError|OIDCError|StoreError)\(\s*['"]([a-z][a-z0-9_.]+)['"]""", text))
    return keys


def test_core_catalogues_have_the_same_keys():
    fr, en = load(CORE / "locales", "fr"), load(CORE / "locales", "en")
    assert set(fr) == set(en)
    for key in fr:
        assert type(fr[key]) is type(en[key]), key
        if isinstance(fr[key], str):
            assert set(re.findall(r"{(\w+)}", fr[key])) == set(re.findall(r"{(\w+)}", en[key])), key


def test_every_core_key_used_exists():
    fr = load(CORE / "locales", "fr")
    files = list(CORE.rglob("*.html")) + list(CORE.rglob("*.py"))
    missing = sorted(k for k in used_keys(files) if k not in fr)
    assert missing == []


def test_dynamic_keys_exist():
    fr = load(CORE / "locales", "fr")
    from oustal.routes.admin import TABS
    for key, _ in TABS:
        assert f"admin.{key}" in fr and f"admin.{key}.sub" in fr
    for kind in ("installed", "reinstalled", "updated", "downgraded", "repaired", "rolled_back", "removed", "failed"):
        assert f"store.event.{kind}" in fr
    for kind in ("login", "login.failed", "logout", "logout.everywhere", "password.changed", "password.reset",
                 "account.created", "account.profile", "account.deleted", "role.changed", "sso.linked"):
        assert f"event.{kind}" in fr
    for code in ("403", "404"):
        assert f"error.{code}" in fr
    from oustal.routes.models_admin import SUBS
    for sub in SUBS:
        assert f"models.tab.{sub}" in fr
    for k in ("step1", "step2", "step3", "step4"):
        assert f"providers.empty.{k}" in fr
    for role in ("chat", "small", "tasks"):
        assert f"models.defaults.{role}" in fr and f"models.defaults.{role}.help" in fr
    from oustal.ai.providers import KINDS
    for kind, meta in KINDS.items():
        assert not meta.get("hint") or meta["hint"] in fr
    for kind in ("openai_compatible", "ollama"):
        assert f"kinds.{kind}.label" in fr


@pytest.mark.parametrize("app", APPS, ids=lambda p: p.name)
def test_app_catalogues_are_complete(app):
    fr, en = load(app / "locales", "fr"), load(app / "locales", "en")
    assert set(fr) == set(en)
    core_fr = load(CORE / "locales", "fr")
    files = list(app.rglob("*.html")) + list(app.rglob("*.py"))
    missing = sorted(k for k in used_keys(files) if k not in fr and k not in core_fr)
    assert missing == []


def test_translator_fallbacks_and_plurals():
    t = i18n.Translator("en", {"fr": {"x.only_fr": "seulement"}, "en": {}})
    assert t("x.only_fr") == "seulement"
    assert t("nav.today") == "Today" and t("unknown.key") == "unknown.key"
    assert t("time.day", n=1) == "yesterday" and t("time.day", n=3) == "3 days ago"
    assert i18n.Translator("fr")("time.day", n=1) == "hier"
    assert i18n.pick({"lang": ""}, "en-GB,en;q=0.8") == "en" and i18n.pick(None, "de") == "fr"


def test_every_icon_used_exists():
    names = set()
    for path in list(CORE.rglob("*.html")) + [p for a in APPS for p in a.rglob("*.html")]:
        names |= set(re.findall(r"""icon\(\s*['"]([a-z0-9-]+)['"]""", path.read_text(encoding="utf-8")))
    for path in list(CORE.rglob("*.py")) + [p for a in APPS for p in a.rglob("*.py")]:
        text = path.read_text(encoding="utf-8")
        names |= set(re.findall(r"""icon=['"]([a-z0-9-]+)['"]""", text))
        names |= set(re.findall(r"""Tab\([^)]*?['"]([a-z0-9-]+)['"],\s*['"]/""", text))
    from oustal.routes.admin import TABS
    names |= {ic for _, ic in TABS}
    assert names and sorted(n for n in names if not icons.exists(n)) == []
    assert '<svg class="o-i' in icons.svg("sun") and 'width="20"' in icons.svg("sun", 20)


def test_fonts_are_local(client):
    css = client.get("/static/oustal.css").text
    fonts = re.findall(r"url\((/static/fonts/[^)]+)\)", css)
    assert len(fonts) == 8 and "googleapis" not in css
    for f in fonts:
        r = client.get(f)
        assert r.status_code == 200 and len(r.content) > 1000
