"""Import from a web page: read the page once (``fetch``), take its schema.org Recipe (``jsonld``), download its photo
(re-encoded, ``images``). No AI and no second page. Without recipe data, the page's title is kept for a recipe typed by
hand."""
from __future__ import annotations

import logging

from . import fetch, images, jsonld

log = logging.getLogger("oustal.apps.meals")


class NoRecipe(Exception):
    """The page has no recipe data; ``title`` is its title (to pre-fill the form)."""

    def __init__(self, title=""):
        super().__init__("no recipe")
        self.title = title


def read(url: str, allow_private: bool = False) -> dict:
    """The recipe of the page at ``url`` (see :func:`jsonld.extract`), with ``photo`` (JPEG bytes or None) and
    ``photo_error`` when the photo could not be kept. Raises fetch.FetchError or NoRecipe."""
    url = (url or "").strip()
    if url and "://" not in url:
        url = "https://" + url
    answer = fetch.get(url, allow_private=allow_private)
    ctype = answer.headers.get("content-type", "")
    if ctype and not any(x in ctype.lower() for x in ("html", "xml", "json", "text")):
        raise NoRecipe("")
    page = answer.text()
    data = jsonld.extract(page, answer.url or url)
    if data is None:
        raise NoRecipe(jsonld.page_title(page))
    data["source_url"] = url
    data["photo"], data["photo_error"] = None, ""
    if data.get("image"):
        try:
            got = fetch.get(data["image"], allow_private=allow_private, accept="image/avif,image/webp,image/*;q=0.9",
                            max_bytes=fetch.IMAGE_MAX)
            data["photo"] = images.reencode(got.content)[0]
        except (fetch.FetchError, images.BadImage) as exc:
            log.info("meals: photo of %s not kept: %s", url, exc)
            data["photo_error"] = str(exc)
    return data
