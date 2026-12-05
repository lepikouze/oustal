"""Daily 1.0.0 in a real browser. The feeds come from a local fixture HTTP server (fresh dates, article pages), the
summaries from the fake model server; nothing reaches the internet.

Louis installs Daily from the store, makes his topics (an "urgent" one), adds sources, clicks "Actualiser" and gets
"À la une" with its digest, opens the reader panel, reacts and saves, moves with the keyboard (j / k, s, +, o), finds
the Today card, adds a feed from Ctrl K, and an urgent story lands in his inbox. Camille, a second account, sees none of
his state. Screenshots light / dark, desktop 1440×900 and mobile 390×844, in $E2E_SHOTS/daily. Every wait is on a
response or an element, never a fixed delay.
"""
from __future__ import annotations

import re
import threading
import time
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

from playwright.sync_api import expect

from conftest import free_port
from test_journey import DESKTOP, MOBILE, Journey, add_compatible_provider
from test_lot1_journey import open_palette, sign_in
from test_lot2_journey import create_user, login_as
from test_lot3_journey import set_theme
from test_lot5_journey import ensure_added, ensure_installed
from oustal_sdk.testing import password_for

APP = "/apps/daily"
CLAIRE = ("camille", "Camille", password_for("camille"))

HOMELAB = [
    ("proxmox-92", "Proxmox VE 9.2 sort avec un nouveau gestionnaire de stockage", "La version 9.2 revoit le stockage et accélère les sauvegardes."),
    ("compose", "Docker Compose 3 simplifie les profils et les dépendances", "Les profils deviennent plus simples à écrire."),
    ("traefik", "Traefik 4 passe à la configuration en Go templates", "Une nouvelle façon de décrire les routes."),
    ("authentik", "Authentik 2026.12 ajoute la connexion par passkey partout", "Les passkeys arrivent dans tous les flux."),
    ("forgejo", "Forgejo 17 accélère les actions sur les gros dépôts", "Les runners gagnent en rapidité."),
    ("nas", "Monter un NAS silencieux pour moins de 400 euros", "Le guide complet, pièce par pièce."),
    ("backup", "Sauvegardes 3-2-1 : ce qui a changé en 2026", "Restic, Borg et Kopia comparés."),
    ("ha", "Home Assistant reçoit un nouveau tableau de bord énergie", "Suivre la consommation en direct."),
]
IA = [
    ("pve", "Proxmox VE 9.2 sort : nouveau gestionnaire de stockage et plus", "Un autre angle sur la sortie de Proxmox."),
    ("qwen", "Qwen 4 en local avec llama.cpp sur un mini PC", "Quarante jetons par seconde avec Vulkan."),
    ("gemma", "Gemma 4 : ce que change la fenêtre de contexte", "Plus long, mais à quel prix en mémoire ?"),
    ("mcp", "Le protocole MCP gagne un registre officiel de serveurs", "Les outils deviennent plus faciles à trouver."),
    ("agents", "Agents locaux : trois erreurs fréquentes à éviter", "Retour d'expérience sur un an d'usage."),
    ("bench", "Banc d'essai : six modèles ouverts sur le même portable", "Résultats et méthode."),
]
NEWS = [
    ("espagne", "Élections en Espagne : la droite arrive en tête", "Les résultats définitifs sont attendus demain."),
    ("bce", "La BCE laisse ses taux inchangés pour décembre", "La présidente évoque une inflation maîtrisée."),
    ("climat", "Climat : un accord trouvé de justesse à la conférence", "Les engagements restent modestes."),
    ("rail", "Grève du rail : le trafic reprend progressivement", "Quelques lignes restent perturbées."),
    ("espace", "Une sonde européenne se pose sur un astéroïde", "Une première pour l'agence."),
    ("sante", "Grippe : l'épidémie arrive plus tôt que prévu", "Les autorités appellent à la vaccination."),
]
CERT = [("cert-old-%d" % i, "Avis de sécurité ancien numéro %d sur un produit" % i, "Bulletin.") for i in range(3)]


class Feeds:
    """The fixture web: RSS / Atom feeds with dates relative to now, and an article page for each entry."""

    def __init__(self):
        self.extra_cert = []
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        feeds = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                body, ctype = feeds.answer(self.path)
                self.send_response(200 if body is not None else 404)
                self.send_header("Content-Type", ctype)
                self.end_headers()
                self.wfile.write((body or "not found").encode())
        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def rss(self, title, slug, items, step=1100):
        now = time.time()
        out = "".join(f"<item><title>{t}</title><link>{self.url}/a/{slug}/{s}</link><pubDate>{formatdate(now - 300 - i * step)}</pubDate>"
                      f"<description>{d}</description></item>" for i, (s, t, d) in enumerate(items))
        return f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>{title}</title><link>{self.url}/</link>{out}</channel></rss>'

    def atom(self, title, slug, items):
        now = time.time()
        out = "".join(f'<entry><title>{t}</title><link rel="alternate" href="{self.url}/a/{slug}/{s}"/><id>{slug}-{s}</id>'
                      f'<updated>{time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 600 - i * 1500))}</updated><summary>{d}</summary></entry>'
                      for i, (s, t, d) in enumerate(items))
        return f'<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom"><title>{title}</title>{out}</feed>'

    def answer(self, path):
        if path == "/homelab.xml":
            return self.rss("Le Quotidien du Homelab", "homelab", HOMELAB), "application/rss+xml"
        if path == "/ia.xml":
            return self.atom("Blog IA locale", "ia", IA), "application/atom+xml"
        if path == "/news.xml":
            return self.rss("Actualités du monde", "news", NEWS, step=1700), "application/rss+xml"
        if path == "/cert.xml":
            return self.rss("Alertes sécurité", "cert", self.extra_cert + CERT, step=4000), "application/rss+xml"
        if path == "/new.xml":
            return self.rss("Nouveau flux", "new", [("n1", "Un premier article du nouveau flux", "Bonjour.")]), "application/rss+xml"
        if path.startswith("/a/"):
            slug = path.rsplit("/", 1)[-1]
            title = next((t for s, t, _ in HOMELAB + IA + NEWS + CERT + self.extra_cert if s == slug), "Article")
            paras = "".join(f"<p>{title} — paragraphe {n} : un texte suffisamment long pour que le mode lecture ait de quoi montrer, "
                            f"avec des détails, des chiffres cités par l'auteur et une conclusion prudente.</p>" for n in range(1, 7))
            return (f"<!doctype html><html><head><title>{title}</title><script>window.x=1</script></head><body>"
                    f"<nav class='menu'><a href='/'>Accueil</a></nav><article class='post-content'><h1>{title}</h1>{paras}"
                    f"<img src='x' onerror='alert(1)'></article><footer>© Fixture</footer></body></html>"), "text/html; charset=utf-8"
        return None, "text/plain"

    def stop(self):
        self.server.shutdown()


def settle(page):
    page.wait_for_load_state("networkidle")


def shot(folder, name, page):
    settle(page)
    page.screenshot(path=str(folder / f"{name}.png"), animations="disabled")


def refresh_and_wait(page, timeout=240000):
    """Click "Actualiser": the script posts, polls /status, then reloads the page when the work is done."""
    with page.expect_navigation(timeout=timeout):
        with page.expect_response(lambda r: r.url.endswith(APP + "/refresh") and r.request.method == "POST"):
            page.locator(".o-appbar-primary").click()
    settle(page)


def test_daily_journey(browser, server, shots, fake_llm):
    folder = shots / "daily"
    folder.mkdir(parents=True, exist_ok=True)
    feeds = Feeds()
    try:
        run_journey(browser, server, folder, fake_llm, feeds)
    finally:
        feeds.stop()


def run_journey(browser, server, folder, fake_llm, feeds):
    j = Journey(browser, server, folder)
    page = j.page
    sign_in(j)
    set_theme(page, "light")

    # 1. The model server, then Daily from the store, on Louis's page.
    j.go("/admin?tab=models")
    add_compatible_provider(page, fake_llm.url)
    ensure_installed(page, j.url, "daily")
    ensure_added(page, j.url, "daily")
    j.go(APP + "/")
    expect(page.locator(".dl-start")).to_contain_text("Bienvenue dans Daily")
    shot(folder, "01-start-light-desktop", page)

    # 2. Topics (one "urgent"), then sources from the Sources tab.
    j.go(APP + "/profile")
    for name, kw in (("Homelab", "proxmox, docker"), ("IA", "qwen, llama.cpp, mcp"), ("Actualité", ""), ("Cybersécurité", "alerte critique, faille")):
        form = page.locator("form.dl-topic-new")
        form.locator('input[name="name"]').fill(name)
        form.locator('input[name="keywords"]').fill(kw)
        with page.expect_navigation():
            form.locator('button[type="submit"]').click()
    expect(page.locator(".dl-topic")).to_have_count(4)
    settings = page.locator("#settings form")
    settings.locator('select[name="urgent_topic_id"]').select_option(label="Cybersécurité")
    with page.expect_navigation():
        settings.locator('button[type="submit"]').click()
    j.go(APP + "/sources")
    for url, topic in (("/homelab.xml", "Homelab"), ("/ia.xml", "IA"), ("/news.xml", "Actualité"), ("/cert.xml", "Cybersécurité")):
        form = page.locator("form[data-add-source]")
        form.locator('input[name="url"]').fill(feeds.url + url)
        form.locator('select[name="topic_id"]').select_option(label=topic)
        with page.expect_navigation():
            form.locator('button[type="submit"]').click()
    expect(page.locator(".dl-src")).to_have_count(4)

    # 3. "Actualiser": collection, ranking, summaries, digest.
    j.go(APP + "/")
    refresh_and_wait(page)
    expect(page.locator(".dl-digest .dl-bullets li").first).to_be_visible()
    bullets = page.locator(".dl-digest .dl-bullets li").all_inner_texts()
    assert 5 <= len(bullets) <= 8, bullets
    # 4. "À la une": grouped by topic, the Proxmox story with its two sources.
    rows = page.locator("article.dl-row")
    assert rows.count() >= 20
    pve = page.locator("article.dl-row", has_text="Proxmox VE 9.2")
    expect(pve.locator(".dl-pill")).to_contain_text("2")
    expect(page.locator(".dl-group-h").first).to_be_visible()
    shot(folder, "02-front-light-desktop", page)
    j.go(APP + "/sources")
    expect(page.locator(".dl-health--ok")).to_have_count(4)
    shot(folder, "03-sources-light-desktop", page)

    # 5. The reader panel: summary, angles, reader mode.
    j.go(APP + "/")
    with page.expect_response(lambda r: "/s/" in r.url and "panel=1" in r.url):
        pve.locator(".dl-row-main").click()
    reader = page.locator("#dl-reader .dl-rd")
    expect(reader).to_contain_text("Résumé de « Proxmox VE 9.2")
    expect(reader.locator(".dl-angle")).to_have_count(2)
    reader.locator(".dl-readmode summary").click()
    expect(reader.locator(".dl-prose")).to_contain_text("paragraphe 3")
    assert reader.locator(".dl-prose img, .dl-prose script").count() == 0
    shot(folder, "04-reader-light-desktop", page)

    # 6. React and save, in the panel.
    up = reader.locator('button[data-act="up"]')
    with page.expect_response(lambda r: r.url.endswith("/act")):
        up.click()
    expect(up).to_have_attribute("aria-pressed", "true")
    star = reader.locator('button[data-act="save"]')
    with page.expect_response(lambda r: r.url.endswith("/act")):
        star.click()
    expect(page.locator(".o-toast").last).to_contain_text("À lire plus tard")
    expect(pve.locator('button[data-act="save"]')).to_have_attribute("aria-pressed", "true")
    j.go(APP + "/saved")
    expect(page.locator("article.dl-row")).to_have_count(1)
    expect(page.locator("article.dl-row")).to_contain_text("Proxmox VE 9.2")

    # 7. The keyboard on "Tout": j / k move and open, s saves, + likes, o opens the original.
    j.go(APP + "/all")
    shot(folder, "05-all-light-desktop", page)
    with page.expect_response(lambda r: "panel=1" in r.url):
        page.keyboard.press("j")
    first = page.locator("article.dl-row").nth(0)
    expect(first).to_have_class(re.compile(r"is-current"))
    with page.expect_response(lambda r: "panel=1" in r.url):
        page.keyboard.press("j")
    second = page.locator("article.dl-row").nth(1)
    expect(second).to_have_class(re.compile(r"is-current"))
    with page.expect_response(lambda r: "panel=1" in r.url):
        page.keyboard.press("k")
    expect(first).to_have_class(re.compile(r"is-current"))
    with page.expect_response(lambda r: r.url.endswith("/act")):
        page.keyboard.press("s")
    expect(first.locator('button[data-act="save"]')).to_have_attribute("aria-pressed", "true")
    with page.expect_response(lambda r: r.url.endswith("/act")):
        page.keyboard.press("+")
    expect(first.locator('button[data-act="up"]')).to_have_attribute("aria-pressed", "true")
    with page.context.expect_page() as popup:
        page.keyboard.press("o")
    assert popup.value.url.startswith(feeds.url + "/a/")
    popup.value.close()
    shot(folder, "06-all-reader-light-desktop", page)

    # 8. Camille: her own empty Daily, nothing of Louis's.
    create_user(j, CLAIRE[0], CLAIRE[1], CLAIRE[2])
    c_ctx, c = login_as(j, CLAIRE[0], CLAIRE[2])
    ensure_added(c, j.url, "daily")
    c.goto(j.url + APP + "/")
    expect(c.locator(".dl-start")).to_be_visible()
    c.goto(j.url + APP + "/all?period=all")
    expect(c.locator("article.dl-row")).to_have_count(0)
    c.goto(j.url + APP + "/saved")
    expect(c.locator("article.dl-row")).to_have_count(0)
    c.goto(j.url + APP + "/sources")
    expect(c.locator(".dl-src")).to_have_count(0)
    j.go(APP + "/")
    story = page.locator("article.dl-row", has_text="Proxmox VE 9.2").get_attribute("data-story")
    assert c.request.get(j.url + APP + f"/s/{story}").status == 404
    assert "Proxmox" not in c.request.get(j.url + "/api/palette?q=proxmox").text()
    c_ctx.close()

    # 9. The Today card.
    j.go("/today")
    card = page.locator('[data-card="daily"]')
    expect(card).to_contain_text("Daily")
    assert card.locator("a").count() >= 3
    shot(folder, "07-today-light-desktop", page)

    # 10. A feed added from Ctrl K.
    j.go(APP + "/")
    pal = open_palette(page)
    text = f"ajoute le flux {feeds.url}/new.xml"
    with page.expect_response(lambda r: "/api/palette" in r.url and r.url.endswith("q=" + quote(text, safe=""))):
        pal.locator("input[name=q]").fill(text)
    expect(pal.locator(".o-pal-row.is-active")).to_contain_text("Suivre")
    with page.expect_response(lambda r: r.url.endswith("/api/palette/run")):
        pal.locator("input[name=q]").press("Enter")
    expect(page.locator(".o-toast").last).to_contain_text("Source ajoutée")
    j.go(APP + "/sources")
    expect(page.locator(".dl-src")).to_have_count(5)

    # 11. An urgent story: a new critical alert in the "urgent" topic reaches the inbox, once.
    feeds.extra_cert = [("cert-new", "Alerte critique : faille activement exploitée dans un pare-feu", "Appliquer le correctif.")]
    j.go(APP + "/")
    refresh_and_wait(page)
    items = page.request.get(j.url + "/api/notifications").json().get("items", [])
    urgent = [i for i in items if i["title"] == "Urgent · Cybersécurité"]
    assert len(urgent) == 1 and "Alerte critique" in urgent[0]["body"], items
    j.go("/notifications")
    expect(page.locator(".o-row", has_text="Urgent · Cybersécurité")).to_be_visible()
    shot(folder, "08-inbox-urgent-light-desktop", page)
    j.go(APP + "/")
    refresh_and_wait(page)
    items = page.request.get(j.url + "/api/notifications").json().get("items", [])
    assert len([i for i in items if i["title"] == "Urgent · Cybersécurité"]) == 1

    # 12. Screenshots: light and dark on the desktop, then the phone (the reader is a sheet over the list).
    for theme in ("light", "dark"):
        set_theme(page, theme)
        for name, path in (("front", "/"), ("all", "/all"), ("sources", "/sources"), ("profile", "/profile"), ("saved", "/saved")):
            j.go(APP + path)
            shot(folder, f"20-{name}-{theme}-desktop", page)
        j.go(APP + "/all")
        with page.expect_response(lambda r: "panel=1" in r.url):
            page.locator("article.dl-row").first.locator(".dl-row-main").click()
        expect(page.locator("#dl-reader .dl-rd")).to_be_visible()
        shot(folder, f"21-all-reader-{theme}-desktop", page)
    for theme in ("light", "dark"):
        j.go("/today")
        set_theme(page, theme)                                       # the account's theme: the phone session shows it too
        m_ctx = j.new_context(MOBILE, storage=j.context.storage_state(), scheme=theme, mobile=True)
        m = m_ctx.new_page()
        j.watch(m)
        for name, path in (("front", "/"), ("all", "/all"), ("sources", "/sources")):
            m.goto(j.url + APP + path)
            shot(folder, f"30-{name}-{theme}-mobile", m)
        m.goto(j.url + APP + "/")
        with m.expect_response(lambda r: "panel=1" in r.url):
            m.locator("article.dl-row").first.locator(".dl-row-main").click()
        sheet = m.locator("#dl-reader")
        expect(sheet.locator(".dl-rd")).to_be_visible()
        box = sheet.bounding_box()
        assert box["width"] >= 380                                   # full-width sheet over the list
        shot(folder, f"31-reader-{theme}-mobile", m)
        m.locator("[data-close-reader]").click()
        expect(sheet).to_be_hidden()
        m_ctx.close()
    set_theme(page, "light")
    assert not [e for e in j.errors if "favicon" not in e], j.errors
