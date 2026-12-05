"""The whole lot-0 journey in a real browser, with screenshots (light and dark, desktop 1440×900 and mobile 390×844).

First-run setup → sign in → sidebar collapse → theme → account → admin settings (LLM server) → Apps → install hello
1.0.0 from the local registry → open it → pin it → its Today card through the API → update to 1.2.0 → roll back to
1.0.0 → remove (data kept) → reinstall → search (Ctrl K) → notifications → mobile layout → sign out.
"""
from __future__ import annotations

import re

from playwright.sync_api import expect
from oustal_sdk.testing import password_for

ADMIN = {"username": "louis", "display_name": "Louis", "email": "louis@example.org", "password": password_for("louis")}
DESKTOP = {"width": 1440, "height": 900}
MOBILE = {"width": 390, "height": 844}


def add_compatible_provider(page, url, name="Serveur local"):
    """Settings → Models → Connections: "Add provider", the "Compatible OpenAI" tile, its address (lot 5.1). Skipped when
    a provider at that address is already there (the journeys share one server)."""
    if page.locator(f'.o-prov-card:has-text("{url}")').count():
        return
    page.locator("[data-add-provider]").click()
    dlg = page.locator("#o-add-provider")
    expect(dlg).to_be_visible()
    dlg.locator('label.o-kind-tile:has(input[value="openai_compatible"])').click()
    dlg.locator("[data-addprov-name]").fill(name)
    dlg.locator("[data-addprov-url]").fill(url)
    with page.expect_response(lambda r: r.url.endswith("/admin/providers") and r.request.method == "POST"):
        dlg.locator("[data-addprov-submit]").click()
    page.wait_for_load_state("networkidle")


class Journey:
    def __init__(self, browser, server, shots):
        self.browser, self.server, self.shots, self.url = browser, server, shots, server["url"]
        self.errors = []
        self.context = self.new_context(DESKTOP)
        self.page = self.context.new_page()
        self.watch(self.page)

    def new_context(self, viewport, storage=None, scheme="light", mobile=False):
        return self.browser.new_context(viewport=viewport, color_scheme=scheme, storage_state=storage, locale="fr-FR",
                                        is_mobile=mobile, has_touch=mobile, device_scale_factor=2 if mobile else 1)

    def watch(self, page):
        page.on("pageerror", lambda e: self.errors.append(f"pageerror: {e}"))
        page.on("console", lambda m: self.errors.append(f"console {m.type}: {m.text}") if m.type == "error" else None)

    def go(self, path, page=None):
        page = page or self.page
        page.goto(self.url + path)
        page.wait_for_load_state("networkidle")
        return page

    def shot(self, name, page=None, full=False):
        page = page or self.page
        page.wait_for_timeout(150)
        page.screenshot(path=str(self.shots / f"{name}.png"), full_page=full)

    def csrf(self, page=None):
        return (page or self.page).locator('meta[name="csrf"]').get_attribute("content")

    def api(self, method, path, data=None, page=None):
        page = page or self.page
        headers = {"X-CSRF-Token": self.csrf(page)}
        if method == "GET":
            return page.request.get(self.url + path).json()
        return page.request.post(self.url + path, data=data or {}, headers=headers).json()

    def set_theme(self, theme):
        self.page.locator(".o-user-btn").click()
        self.page.locator(f'#o-account-menu button[value="{theme}"]').click()
        self.page.wait_for_timeout(300)
        self.page.keyboard.press("Escape")


def store_card(page):
    return page.locator('article[data-app="hello"]')


def confirm(page):
    dialog = page.locator("#o-confirm")
    expect(dialog).to_be_visible()
    dialog.locator("[data-confirm-ok]").click()
    page.wait_for_load_state("networkidle")


def test_lot0_journey(browser, server, shots, models_server):
    j = Journey(browser, server, shots)
    page = j.page

    # 1. First-run setup creates the administrator.
    j.go("/")
    expect(page).to_have_url(re.compile(r"/setup$"))
    j.shot("01-setup-light-desktop")
    for name in ("username", "display_name", "email", "password"):
        page.fill(f'input[name="{name}"]', ADMIN[name])
    page.fill('input[name="confirm"]', ADMIN["password"])
    expect(page.locator('[data-rule="symbol"]')).to_have_class(re.compile("is-ok"))
    page.click('button[type="submit"]')
    expect(page).to_have_url(re.compile(r"/today$"))
    expect(page.locator("h2.o-h-greet")).to_contain_text("Louis")
    j.shot("02-today-empty-light-desktop")

    # 2. Sign out and in again.
    page.locator(".o-user-btn").click()
    page.locator('#o-account-menu button:has-text("Se déconnecter")').click()
    expect(page).to_have_url(re.compile(r"/auth/login\?out=1$"))
    j.shot("03-login-light-desktop")
    page.fill('input[name="username"]', ADMIN["username"])
    page.fill('input[name="password"]', ADMIN["password"])
    page.click('button[type="submit"]')
    expect(page).to_have_url(re.compile(r"/today$"))

    # 3. Sidebar collapses to a rail, remembered across pages, and comes back.
    page.locator("button[data-collapse]").click()
    expect(page.locator(".o-shell")).to_have_class(re.compile("is-collapsed"))
    page.wait_for_timeout(300)
    j.go("/today")
    expect(page.locator(".o-shell")).to_have_class(re.compile("is-collapsed"))
    j.shot("04-sidebar-rail-light-desktop")
    page.locator(".o-split-more").click()
    expect(page.locator("#o-newchat-menu")).to_be_visible()
    j.shot("05-rail-newchat-menu-light-desktop")
    page.keyboard.press("Escape")
    page.locator("button[data-collapse]").click()
    expect(page.locator(".o-shell")).not_to_have_class(re.compile("is-collapsed"))
    page.wait_for_timeout(300)

    # 4. New chat menu (temporary chat) and the placeholders of later lots.
    page.locator(".o-split-more").click()
    expect(page.locator("#o-newchat-menu")).to_contain_text("Discussion temporaire")
    j.shot("06-newchat-menu-light-desktop")
    page.locator('#o-newchat-menu a[href="/chat?temporary=1"]').click()
    expect(page.locator(".o-banner")).to_contain_text("Discussion temporaire")
    j.shot("07-chat-temporary-light-desktop")

    # 5. Theme: the account menu switches to dark without reloading, and it is saved on the account.
    j.go("/today")
    page.locator(".o-user-btn").click()
    expect(page.locator("#o-account-menu")).to_be_visible()
    j.shot("08-account-menu-light-desktop")
    page.locator('#o-account-menu button[value="dark"]').click()
    expect(page.locator("html")).to_have_class(re.compile(r"\bdark\b"))
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    j.go("/today")
    expect(page.locator("html")).to_have_class(re.compile(r"\bdark\b"))
    j.shot("09-today-empty-dark-desktop")
    j.set_theme("light")
    expect(page.locator("html")).not_to_have_class(re.compile(r"\bdark\b"))

    # 6. Account page.
    j.go("/account")
    expect(page.locator("#profile")).to_be_visible()
    page.fill('input[name="display_name"]', "Louis M.")
    page.locator('#profile button[type="submit"]').click()
    expect(page.locator(".o-toast")).to_contain_text("Enregistré")
    j.shot("10-account-light-desktop")
    j.shot("10b-account-full-light-desktop", full=True)

    # 7. Admin settings: users, then the LLM server (a fake OpenAI-compatible server here).
    j.go("/admin")
    expect(page.locator('.o-tab.is-current[data-tab="general"]')).to_be_visible()     # 0.6.0: General comes first
    expect(page.locator("[data-default-lang]")).to_have_value("fr")
    j.go("/admin?tab=users")
    expect(page.locator(".o-table")).to_contain_text("louis")
    j.shot("11-admin-users-light-desktop")
    page.locator('[data-dialog="dlg-create-user"]').click()
    dialog = page.locator("#dlg-create-user")
    dialog.locator('input[name="username"]').fill("claire")
    dialog.locator('input[name="display_name"]').fill("Claire")
    dialog.locator('input[name="email"]').fill("claire@example.org")
    dialog.locator('input[name="password"]').fill(password_for("claire"))
    j.shot("12-admin-create-user-light-desktop")
    dialog.locator('button[type="submit"]').click()
    expect(page.locator(".o-table")).to_contain_text("claire")
    j.go("/admin?tab=models")
    add_compatible_provider(page, models_server)
    expect(page.locator(".o-toast")).to_contain_text("3 modèles")
    j.go("/admin?tab=models&sub=defaults")
    chat = page.locator('select[name="chat"]')
    chat.select_option(label="gemma-4-26b-a4b")
    page.locator("[data-save-defaults=\"chat\"]").click()
    expect(page.locator(".o-toast")).to_contain_text("Enregistré")
    j.shot("13-admin-models-light-desktop")
    for tab in ("hermes", "signin", "email", "notifications", "apps", "usage"):
        j.go(f"/admin?tab={tab}")
        expect(page.locator(f'.o-tab.is-current[data-tab="{tab}"]')).to_be_visible()
    j.go("/admin?tab=signin")
    j.shot("14-admin-signin-light-desktop")

    # 8. Apps: empty page, then the store.
    page.locator('.o-nav a[href="/apps"]').click()
    expect(page.locator(".o-empty")).to_contain_text("Vos apps vivent ici")
    j.shot("15-apps-empty-light-desktop")
    page.locator('.o-topbar a[href="/apps/store"]').click()
    expect(store_card(page)).to_contain_text("Bonjour")
    j.shot("16-store-light-desktop")

    # 9. Install hello 1.0.0 (an older version, from the "Other version" list).
    card = store_card(page)
    card.locator("details.o-store-versions summary").click()
    card.locator('select[name="version"]').select_option("1.0.0")
    card.locator('details button[type="submit"]').click()
    expect(page.locator(".o-toast")).to_contain_text("Bonjour 1.0.0")
    expect(store_card(page).locator("[data-installed]")).to_have_attribute("data-installed", "1.0.0")
    j.shot("17-store-installed-1.0.0-light-desktop")

    # 10. Open it and add a greeting (stored in the app's own database).
    j.go("/apps")
    page.locator('.o-app-tile[href="/apps/hello/"]').click()
    expect(page.locator("[data-version]")).to_have_attribute("data-version", "1.0.0")
    page.fill('input[name="text"]', "Bonjour la maison")
    page.locator('#new button[type="submit"]').click()
    expect(page.locator("[data-greetings]")).to_contain_text("Bonjour la maison")
    j.shot("18-hello-1.0.0-light-desktop")
    page.locator(".o-askai").click()
    expect(page.locator("#o-askai")).to_be_visible()
    j.shot("19-hello-askai-light-desktop")
    page.keyboard.press("Escape")
    page.locator(".o-appbar-more").click()
    expect(page.locator("#o-app-menu")).to_contain_text("v1.0.0")
    page.keyboard.press("Escape")

    # 11. Pin it to the sidebar from the Apps edit mode.
    j.go("/apps")
    page.locator("a[data-edit]").click()
    expect(page.locator(".o-apps-grid")).to_have_class(re.compile("is-editing"))
    page.locator('.o-app-tile[data-id="hello"] .o-tile-pin').click()
    page.wait_for_load_state("networkidle")
    expect(page.locator('.o-nav a[data-pin="hello"]')).to_be_visible()
    expect(page.locator('.o-nav a[data-pin="hello"] .o-count')).to_have_text("1")
    j.shot("20-apps-edit-pinned-light-desktop")
    page.locator("a[data-done]").click()
    j.shot("21-apps-grid-light-desktop")

    # 12. Its Today card, through the API and on the page.
    cards = j.api("GET", "/api/today/cards")["cards"]
    assert len(cards) == 1 and cards[0]["app"]["id"] == "hello" and cards[0]["count"] == 1
    assert cards[0]["lines"][0]["text"] == "Bonjour la maison"
    j.go("/today")
    expect(page.locator('[data-card="hello"]')).to_contain_text("Bonjour la maison")
    j.shot("22-today-card-light-desktop")
    tools = [t["name"] for t in j.api("GET", "/api/ai/tools")["tools"]]
    assert tools == ["hello__add_greeting", "hello__list_greetings"]

    # 13. Update to 1.2.0 from the store: hot switch, data kept and migrated.
    j.go("/apps/store")
    store_card(page).locator('[data-action="update"]').click()
    expect(page.locator(".o-toast")).to_contain_text("Bonjour 1.2.0")
    expect(store_card(page).locator('[data-action="rollback"]')).to_contain_text("1.0.0")
    j.shot("23-store-updated-1.2.0-light-desktop")
    page.locator('.o-nav a[data-pin="hello"]').click()
    expect(page.locator("[data-version]")).to_have_attribute("data-version", "1.2.0")
    expect(page.locator("[data-greetings]")).to_contain_text("Bonjour la maison")
    expect(page.locator('input[name="mood"]').first).to_be_attached()
    j.shot("24-hello-1.2.0-light-desktop")

    # 14. Roll back to 1.0.0 (with confirmation).
    j.go("/apps/store")
    store_card(page).locator('[data-action="rollback"]').click()
    confirm(page)
    expect(store_card(page).locator("[data-installed]")).to_have_attribute("data-installed", "1.0.0")
    j.go("/apps/hello/")
    expect(page.locator("[data-version]")).to_have_attribute("data-version", "1.0.0")
    expect(page.locator("[data-greetings]")).to_contain_text("Bonjour la maison")

    # 15. Remove: the app goes, its database stays.
    j.go("/apps/store")
    store_card(page).locator('[data-action="remove"]').click()
    confirm(page)
    expect(store_card(page)).to_contain_text("Données gardées")
    j.shot("25-store-removed-data-kept-light-desktop")
    assert (server["data"] / "app-data" / "hello.sqlite").exists()
    assert not (server["data"] / "apps" / "hello").exists()
    response = page.goto(j.url + "/apps/hello/")
    assert response.status == 404
    j.errors = [e for e in j.errors if "status of 404" not in e]       # this 404 is the expected one

    # 16. Reinstall: the kept data comes back.
    j.go("/apps/store")
    store_card(page).locator('[data-action="install"]').click()
    expect(store_card(page).locator("[data-installed]")).to_have_attribute("data-installed", "1.2.0")
    count = j.api("GET", "/apps/hello/api/count")
    assert count == {"count": 1, "version": "1.2.0"}

    # 17. Search (Ctrl K) finds the greeting through the app's search provider.
    j.go("/today")
    page.keyboard.press("Control+k")
    expect(page.locator("#o-search")).to_be_visible()
    page.locator("#o-search input[name=q]").fill("maison")
    expect(page.locator("#o-search .o-pal-row.is-active")).to_contain_text("Bonjour la maison")
    j.shot("26-search-light-desktop")
    page.keyboard.press("Enter")
    expect(page).to_have_url(re.compile(r"/apps/hello/g/1$"))

    # 18. Notifications: an app notifies, the bell shows it.
    assert j.api("POST", "/apps/hello/api/notify") == {"ok": True}
    j.go("/today")
    expect(page.locator("[data-unread]")).to_have_text("1")
    page.locator(".o-bell").click()
    expect(page.locator("#o-inbox")).to_contain_text("Vous avez 1 mot.")
    j.shot("27-inbox-light-desktop")
    page.keyboard.press("Escape")

    # 19. Dark theme on the main screens (desktop).
    j.set_theme("dark")
    for name, path in (("28-today-dark-desktop", "/today"), ("29-apps-dark-desktop", "/apps"),
                       ("30-hello-dark-desktop", "/apps/hello/"), ("31-store-dark-desktop", "/apps/store"),
                       ("32-account-dark-desktop", "/account"), ("33-admin-models-dark-desktop", "/admin?tab=models")):
        j.go(path)
        expect(page.locator("html")).to_have_class(re.compile(r"\bdark\b"))
        j.shot(name)
    page.locator(".o-user-btn").click()
    j.shot("34-account-menu-dark-desktop")
    page.keyboard.press("Escape")
    j.set_theme("light")

    # 20. Mobile 390×844, light then dark: drawer navigation, app page, store.
    storage = j.context.storage_state()
    for scheme in ("light", "dark"):
        if scheme == "dark":
            j.set_theme("dark")
            storage = j.context.storage_state()
        mobile = j.new_context(MOBILE, storage, scheme=scheme, mobile=True)
        m = mobile.new_page()
        j.watch(m)
        j.go("/today", m)
        expect(m.locator(".o-sidebar")).not_to_be_in_viewport()
        j.shot(f"40-today-{scheme}-mobile", m)
        m.locator(".o-hamburger").first.click()
        expect(m.locator(".o-sidebar")).to_be_in_viewport()
        m.wait_for_timeout(350)
        j.shot(f"41-drawer-{scheme}-mobile", m)
        m.locator('.o-nav a[data-pin="hello"]').click()
        expect(m.locator("[data-version]")).to_have_attribute("data-version", "1.2.0")
        j.shot(f"42-hello-{scheme}-mobile", m)
        j.go("/apps", m)
        j.shot(f"43-apps-{scheme}-mobile", m)
        j.go("/apps/store", m)
        j.shot(f"44-store-{scheme}-mobile", m)
        j.go("/account", m)
        j.shot(f"45-account-{scheme}-mobile", m)
        j.go("/admin", m)
        j.shot(f"46-admin-{scheme}-mobile", m)
        width = m.evaluate("document.documentElement.scrollWidth")
        assert width <= MOBILE["width"], f"horizontal scroll on mobile ({width}px)"
        mobile.close()
    j.set_theme("light")

    # 21. "System" theme (the default) follows the device without any script.
    j.set_theme("system")
    for scheme, background in (("dark", "rgb(28, 25, 23)"), ("light", "rgb(250, 249, 247)")):
        ctx = j.new_context(DESKTOP, j.context.storage_state(), scheme=scheme)
        p = ctx.new_page()
        j.watch(p)
        j.go("/today", p)
        expect(p.locator("html")).to_have_class(re.compile("theme-system"))
        assert p.evaluate("getComputedStyle(document.body).backgroundColor") == background
        ctx.close()

    # 22. Sign out.
    page.locator(".o-user-btn").click()
    page.locator('#o-account-menu button:has-text("Se déconnecter")').click()
    expect(page).to_have_url(re.compile(r"/auth/login\?out=1$"))

    # No JavaScript error and no CSP violation anywhere in the journey.
    assert j.errors == [], "\n".join(j.errors)
