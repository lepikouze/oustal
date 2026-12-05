"""Suggested sources: a general starting list grouped by topic, with weights and keywords. Offered to a person whose
profile is empty; nobody gets it without asking (a new account starts empty). It is copied into the person's own
topics and sources, which they then edit freely: changing this list never touches a profile already started.
The list stays general (no feed tied to one household's tools). Reddit is not offered: it stopped serving RSS feeds
on 13 November 2026, so Hacker News (hnrss.org) and Lemmy communities stand in for subreddits."""
from __future__ import annotations

# (key, French name, English name, weight, keywords)
TOPICS = [
    ("news", "Actualité", "News", 1.25, ""),
    ("markets", "Marchés", "Markets", 0.9, "bourse, cac 40, bce, taux, inflation, etf, msci, s&p 500"),
    ("selfhosting", "Auto-hébergement", "Self-hosting", 1.1, "auto-hébergement, self-hosted, selfhosted, homelab, "
                                                             "home server, serveur, nas, docker, open source"),
    ("ai", "IA", "AI", 1.1, "ia, llm, modèle, model, open-weight, agent, mcp"),
    ("security", "Cybersécurité", "Security", 1.0, "cve, faille, vulnérabilité, vulnerability, ransomware, zero-day, exploit, "
                                                    "patch, alerte critique"),
    ("printing", "Impression 3D", "3D printing", 0.9, "impression 3d, 3d printing, filament, slicer, firmware"),
    ("games", "Jeux", "Games", 0.6, "jeu vidéo, video game, patch notes, sortie, release"),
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
    ("https://selfh.st/rss/", "selfh.st", "selfhosting", 1.0),
    ("https://noted.lol/rss/", "Noted", "selfhosting", 0.8),
    ("https://lemmy.world/feeds/c/selfhosted.xml?sort=Hot", "selfhosted@lemmy.world", "selfhosting", 1.0),
    ("https://lemmy.ml/feeds/c/homelab.xml?sort=Hot", "homelab@lemmy.ml", "selfhosting", 0.9),
    ("https://hnrss.org/newest?points=150", "Hacker News (150+)", "selfhosting", 0.8),
    ("https://sh.itjust.works/feeds/c/localllama.xml?sort=Hot", "localllama@sh.itjust.works", "ai", 1.0),
    ("https://huggingface.co/blog/feed.xml", "Hugging Face", "ai", 0.8),
    ("https://simonwillison.net/atom/everything/", "Simon Willison", "ai", 0.9),
    ("https://the-decoder.com/feed/", "The Decoder", "ai", 0.8),
    ("https://www.cert.ssi.gouv.fr/alerte/feed/", "CERT-FR (alertes)", "security", 1.2),
    ("https://www.cert.ssi.gouv.fr/avis/feed/", "CERT-FR (avis)", "security", 0.6),
    ("https://www.bleepingcomputer.com/feed/", "BleepingComputer", "security", 0.9),
    ("https://infosec.pub/feeds/c/cybersecurity.xml?sort=Hot", "cybersecurity@infosec.pub", "security", 0.8),
    ("https://lemmy.world/feeds/c/3dprinting.xml?sort=Hot", "3dprinting@lemmy.world", "printing", 1.0),
    ("https://lemmy.world/feeds/c/games.xml?sort=Hot", "games@lemmy.world", "games", 0.8),
]

EXCLUDED = "horoscope, sponsorisé, sponsored"
