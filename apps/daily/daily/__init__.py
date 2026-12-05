"""Daily, the household's news reader. Imports ``oustal_sdk`` and what the core image provides (FastAPI, httpx).

Feeds (RSS / Atom — news sites, blogs, Hacker News, Lemmy communities — and GitHub releases) are collected once for the
household every 30 minutes; articles are grouped into stories and ranked by code for each person (topics, freshness,
source weight, how many sources cover it, past reactions); the 20 best of each morning and evening window are "À la
une", read in full, summarised by the local model through the core's queue (background priority) from the text read
only, with a digest of 5 to 8 bullets. A dense list in Oustal's style with a reader panel; Today card, morning summary
headlines, palette, AI actions, core tags, "urgent" notifications, a 60-day retention for what is not kept."""
from oustal_sdk import AIAction, AppSpec, Command, Job, MenuItem, PrimaryAction, Tab, TodaySection

from . import prompts, hooks
from .routes import router

_STR = {"type": "string"}
_INT = {"type": "integer"}

APP = AppSpec(
    router=router,
    tabs=[Tab("front", "daily.tab.front", "newspaper", "/"), Tab("all", "daily.tab.all", "list", "/all"),
          Tab("saved", "daily.tab.saved", "bookmark", "/saved"), Tab("sources", "daily.tab.sources", "rss", "/sources"),
          Tab("profile", "daily.tab.profile", "sliders-horizontal", "/profile")],
    primary_action=PrimaryAction("daily.refresh", "refresh-cw", "/refresh"),
    menu=[MenuItem("daily.menu.add", "plus", "/sources#add"), MenuItem("daily.menu.import", "upload", "/sources#opml"),
          MenuItem("daily.menu.export", "download", "/sources/export.opml"), MenuItem("daily.menu.settings", "settings", "/profile#settings")],
    today=hooks.today_card,
    today_sections=[TodaySection("daily", "daily.card.title", order=90)],
    day=hooks.day,
    badge=hooks.badge,
    recent=hooks.recent,
    search=hooks.search,
    to_text=hooks.to_text,
    ai_context=hooks.ai_context,
    ai_prompts=prompts.ai_prompts,
    jobs=[Job("collect", hooks.collect_job, every=30), Job("digest", hooks.digest_job, every=5),
          Job("purge", hooks.purge_job, every=360)],
    commands=[
        Command(name="add_feed", label="daily.cmd.feed", hint="daily.cmd.feed_hint", icon="rss",
                triggers={"fr": ["ajoute le flux", "ajouter le flux", "ajoute un flux", "nouveau flux", "flux"],
                          "en": ["add feed", "add a feed", "new feed", "feed"]},
                words={"fr": "rss source actualité daily", "en": "rss source news daily"},
                preview=hooks.feed_preview, run=hooks.feed_run),
        Command(name="daily", label="daily.cmd.daily", hint="daily.cmd.daily_hint", icon="newspaper",
                triggers={"fr": ["daily", "actus", "actualités"], "en": ["daily", "news"]},
                words={"fr": "actualité veille presse", "en": "news headlines"},
                preview=hooks.daily_preview, run=hooks.daily_run, needs_text=False),
    ],
    ai_brief=hooks.AI_BRIEF,
    ai_actions=[
        AIAction(name="search_items", description="Find stories in the person's Daily news: words to match (title or extract), "
                                                  "the last N days (default 7, 60 at most), optionally one of their topics. Each "
                                                  "story comes with its sources (name, title, link), its date and its AI summary when made.",
                 parameters={"type": "object", "properties": {"query": _STR, "days": _INT, "topic": _STR, "limit": _INT}},
                 run=hooks.ai_search),
        AIAction(name="topic_digest", description="The person's stories of one topic (e.g. \"Self-hosting\", \"IA\") over the last N days "
                                                  "(default 7), with their summaries and links, to summarise that topic over the period.",
                 parameters={"type": "object", "properties": {"topic": _STR, "days": _INT}, "required": ["topic"]},
                 run=hooks.ai_topic),
        AIAction(name="saved_items", description="The stories the person saved for later (\"À lire plus tard\"), newest first.",
                 parameters={"type": "object", "properties": {"limit": _INT}}, run=hooks.ai_saved),
    ],
)
