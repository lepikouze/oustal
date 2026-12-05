"""Suggested sources: the starting list of the Matinal (the household's previous news app), grouped by topic with its
weights and keywords. Offered to a person whose profile is empty; nobody gets it without asking (a new account
starts empty). Every address was checked on 2026-11-30 with the app's User-Agent. Reddit stopped serving RSS feeds on
13 November 2026: the Matinal's subreddits are replaced by Hacker News (hnrss.org) and Lemmy communities where a good
equivalent exists (the rest are dropped)."""
from __future__ import annotations

# (key, French name, English name, weight, keywords)
TOPICS = [
    ("news", "Actualité", "News", 1.25, ""),
    ("markets", "Marchés", "Markets", 0.9, "bourse, cac 40, bce, taux, inflation, etf, msci, s&p 500"),
    ("homelab", "Homelab", "Homelab", 1.1, "self-hosted, selfhosted, docker, proxmox, authentik, traefik, forgejo, outline, beszel, "
                                           "netbird, crowdsec, home assistant, open source"),
    ("ai", "IA", "AI", 1.1, "llm, gguf, llama.cpp, qwen, gemma, open webui, agent, mcp, open-weight"),
    ("security", "Cybersécurité", "Security", 1.0, "cve, faille, vulnérabilité, vulnerability, ransomware, zero-day, exploit, "
                                                    "patch, alerte critique"),
    ("printing", "Impression 3D", "3D printing", 0.9, "bambu, klipper, petg, firmware"),
    ("games", "Jeux", "Games", 0.6, "satisfactory, patch notes"),
]

# (address, name, topic key, weight)
SOURCES = [
    ("https://www.lemonde.fr/rss/une.xml", "Le Monde", "news", 1.0),
    ("https://www.francetvinfo.fr/titres.rss", "franceinfo", "news", 0.9),
    ("https://feeds.bbci.co.uk/news/world/rss.xml", "BBC World", "news", 0.9),
    ("https://www.lefigaro.fr/rss/figaro_bourse.xml", "Le Figaro Bourse", "markets", 1.0),
    ("https://fr.investing.com/rss/news_25.rss", "Investing.com", "markets", 0.8),
    ("https://www.abcbourse.com/rss/displaynewsrss", "ABC Bourse", "markets", 0.7),
    ("https://www.ecb.europa.eu/rss/press.html", "BCE", "markets", 0.9),
    ("https://selfh.st/rss/", "selfh.st", "homelab", 1.0),
    ("https://hnrss.org/newest?points=150", "Hacker News (150+)", "homelab", 0.8),
    ("https://lemmy.world/feeds/c/selfhosted.xml?sort=Hot", "selfhosted@lemmy.world", "homelab", 1.0),
    ("https://lemmy.ml/feeds/c/homelab.xml?sort=Hot", "homelab@lemmy.ml", "homelab", 0.9),
    ("https://lemmy.world/feeds/c/proxmox.xml?sort=Hot", "proxmox@lemmy.world", "homelab", 0.9),
    ("https://github.com/goauthentik/authentik/releases.atom", "Authentik", "homelab", 0.8),
    ("https://github.com/outline/outline/releases.atom", "Outline", "homelab", 0.8),
    ("https://github.com/traefik/traefik/releases.atom", "Traefik", "homelab", 0.8),
    ("https://github.com/henrygd/beszel/releases.atom", "Beszel", "homelab", 0.8),
    ("https://github.com/open-webui/open-webui/releases.atom", "Open WebUI", "homelab", 0.8),
    ("https://github.com/ggml-org/llama.cpp/releases.atom", "llama.cpp", "homelab", 0.7),
    ("https://github.com/home-assistant/core/releases.atom", "Home Assistant", "homelab", 0.7),
    ("https://github.com/netbirdio/netbird/releases.atom", "NetBird", "homelab", 0.7),
    ("https://github.com/crowdsecurity/crowdsec/releases.atom", "CrowdSec", "homelab", 0.7),
    ("https://codeberg.org/forgejo/forgejo/releases.rss", "Forgejo", "homelab", 0.8),
    ("https://sh.itjust.works/feeds/c/localllama.xml?sort=Hot", "localllama@sh.itjust.works", "ai", 1.0),
    ("https://huggingface.co/blog/feed.xml", "Hugging Face", "ai", 0.8),
    ("https://simonwillison.net/atom/everything/", "Simon Willison", "ai", 0.9),
    ("https://the-decoder.com/feed/", "The Decoder", "ai", 0.8),
    ("https://www.cert.ssi.gouv.fr/alerte/feed/", "CERT-FR (alertes)", "security", 1.2),
    ("https://www.cert.ssi.gouv.fr/avis/feed/", "CERT-FR (avis)", "security", 0.6),
    ("https://www.bleepingcomputer.com/feed/", "BleepingComputer", "security", 0.9),
    ("https://infosec.pub/feeds/c/cybersecurity.xml?sort=Hot", "cybersecurity@infosec.pub", "security", 0.8),
    ("https://lemmy.world/feeds/c/bambulab.xml?sort=Hot", "bambulab@lemmy.world", "printing", 1.0),
    ("https://lemmy.world/feeds/c/3dprinting.xml?sort=Hot", "3dprinting@lemmy.world", "printing", 0.8),
    ("https://lemmy.world/feeds/c/satisfactory.xml?sort=Hot", "satisfactory@lemmy.world", "games", 0.8),
]

EXCLUDED = "horoscope, sponsorisé, sponsored"
