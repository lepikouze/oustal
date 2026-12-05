# Daily — changelog

## 1.1.2
- Starter pack (`daily/starter.py`) made general. Topic `homelab` replaced by `selfhosting` ("Auto-hébergement" /
  "Self-hosting"): selfh.st, Noted (noted.lol), selfhosted@lemmy.world, homelab@lemmy.ml, Hacker News 150+; the GitHub /
  Codeberg release feeds of specific tools (Authentik, Outline, Traefik, Beszel, Open WebUI, llama.cpp, Home
  Assistant, NetBird, CrowdSec, Forgejo) and proxmox@lemmy.world are dropped. Keywords made general for AI (no model or
  tool names), 3D printing (no printer brand; bambulab@lemmy.world dropped) and Games (satisfactory@lemmy.world replaced
  by games@lemmy.world). r/selfhosted is not offered: reddit.com addresses are refused since Reddit stopped serving RSS.
- No migration: the starter is copied into a person's own topics and sources only when they ask for it on an empty
  profile, and no topic key is stored, so existing profiles are untouched.

## 1.1.1
- Needs core API 1.11 (Oustal 0.5.7). Layouts switch on the page's width (`@container main`) instead of the window's:
  topics in a menu below 1040 px of page, the reader as a sheet below 780 px (kept left of the Ask AI panel with
  `--page-right`). The list keeps 340 px, the reader shrinks to 48 % of the page; its wide sizes follow the page too.
  Fixes "À la une" one word per line with the sidebar and Ask AI open on a 1260 px screen.

## 1.1.0
- Needs core API 1.10 (Oustal 0.5.6). `ai_prompts` (`daily/prompts.py`): the Ask AI panel's suggestions from the app's
  locales: `daily.ask.front` (front page, all stories, sources, profile), `.saved`, `.story` (`/s/<id>`, also when the
  reader opens a story in the page).

## 1.0.0
- First version, needs core API 1.8 (Oustal 0.5.3). Replaces the Matinal, which runs alongside for two weeks.
- Collection shared by the household every 30 minutes (and on "Actualiser"): RSS / Atom feeds (with a lenient reader
  for malformed ones: news sites, blogs, Hacker News through hnrss.org, Lemmy communities) and GitHub (and Codeberg)
  releases; a second try after a 429, a second between two requests to one host. Source kinds are pluggable
  (`collect.KINDS`). Reddit is not collected: it stopped serving RSS feeds (public and private) on 13/11/2026, so a
  reddit.com address is refused with a message saying so (Sources form, palette, OPML import). A feed followed by
  several people is fetched once (normalised address), an article is stored once and remembers every feed it appeared
  in. Honest User-Agent, conditional requests, 3 MB / 3 redirects / 20 s at most. Source health visible (OK, degraded,
  down with the reason, not read yet). OPML import and export.
- Stories: articles with the same address (or an entry linking to it), or close titles from different feeds
  within 48 hours, are one story with its "angles".
- Ranking by code for each person: topic and its weight, keywords, freshness, source weight, how many of their sources
  cover the story, past 👍 / 👎; excluded words. "À la une": the 20 best of each morning / evening window (06:45 and
  17:45 by default, set per person), at most 6 per topic unless too few topics. Profile changes suggested by the
  reactions are proposed, applied only with a click.
- Full reading only for the stories retained: a readability-style extraction (JSON-LD article body when the page has
  one), HTML rebuilt from an allow list (no script, no attribute but http(s) links); an article address pointing to the
  local network is not read unless the feed itself is there.
- Summaries by the local model through the core's queue at background priority (`ctx.ai(background=True)`), one per
  story for the household, from the text read only; "not read in full" is said. A "for you" line from the person's
  topics (code). The digest of each window: 5 to 8 bullets linking to their stories, in the person's language, once per
  window; when the model is unavailable the digest lists the titles and the reader shows the extracts, and says so.
- Pages: À la une (digest, then compact rows by topic), Tout (topics and sources with unread counts / list / reader;
  unread, topic, source, tag, period and words filters), À lire plus tard, Sources, Profil et réglages. Reader panel with
  summary, key points, angles, reader mode, tags and the original. Keyboard: j / k, o, s, + / −, Esc. Phones: full
  screen list, the reader as a sheet. Works without JavaScript (links and form posts).
- Oustal: Today card (top stories, unread count), morning summary (summary bit and 3 headlines), recents, palette search,
  commands "ajoute le flux …" / "add feed …" / "daily …", AI actions `search_items`, `topic_digest`, `saved_items`,
  Ask AI context, badge, core tags on stories.
- Optional "urgent" topic per person: a new story strongly matching it is notified (inbox and Telegram) once, 4 a day
  at most, never for the backlog of a feed read for the first time.
- Retention: articles seen more than 60 days ago are deleted unless their story is saved or tagged by someone.
- Suggested sources (the Matinal's starting list, by topic, its subreddits replaced by Hacker News and Lemmy communities)
  offered to an empty profile; a new account starts empty.
