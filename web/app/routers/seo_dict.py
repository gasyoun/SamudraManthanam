"""Dictionary sitemaps: `/sitemap-dict/{code}.xml` (H7877).

Split out of `app.routers.seo` by the token-size gate; that module owns the
shared helpers (lastmod floor, URLset renderer) and this one only depends on
it — never the other way round.
"""

import logging
from urllib.parse import quote

from fastapi import APIRouter

from app import corpus_info
from app.db import get_db
from app.routers.seo import (
    _app_content_date,
    _corpus_lastmod_safe,
    _max_date,
    _render_urlset,
    _sitemap_base,
    _xml_response,
)
from app.services import dict_service
from app.settings import settings

router = APIRouter(tags=["seo"])

# One sitemap file may carry at most 50,000 URLs (sitemaps.org protocol).
# The five dictionaries hold ~58k headwords together, so headword pages are
# sharded per dictionary: `/sitemap-dict/{code}.xml` lists the dictionary's
# alphabet-index pages and every distinct headword page. A dictionary that
# outgrows the cap on its own degrades to its alphabet-index pages only —
# they link to every headword — instead of shipping a protocol-invalid file.
_SITEMAP_URL_CAP = 50_000
_dict_shard_cache: dict[str, tuple[str, str]] = {}


@router.get("/sitemap-dict/{code}.xml")
async def sitemap_dict_shard(code: str):
    """Dictionary `code`: alphabet-index pages + headword entry pages."""
    base = _sitemap_base()
    lastmod = _max_date(await _corpus_lastmod_safe(), _app_content_date())
    # `generated_at` is in the key as well as the version: a re-ingest that
    # keeps the version string must still refresh the headword list.
    cache_key = (
        f"{settings.DB_PATH}|{corpus_info.corpus_version}|"
        f"{corpus_info.generated_at}|{base}|{lastmod}"
    )
    cached = _dict_shard_cache.get(code)
    if cached and cached[0] == cache_key:
        return _xml_response(cached[1])

    urls: list[str] = []
    try:
        db = await get_db(settings.DB_PATH)
        try:
            source_ids = await dict_service.resolve_dict_source_ids(db)
            sid = source_ids.get(code)
            if sid is not None:
                entries = await dict_service.get_dict_index(
                    db, settings.DB_PATH, corpus_info.corpus_version or "", sid, code
                )
        finally:
            await db.close()
        # Not in the corpus → its page is noindex → nothing to submit.
        if sid is None:
            _dict_shard_cache[code] = (cache_key, _render_urlset([]))
            return _xml_response(_dict_shard_cache[code][1])
        lm = f"<lastmod>{lastmod}</lastmod>" if lastmod else ""
        # Only real letter buckets get a page. `bucket_of` strips the
        # slash-wrapping Frish and Knauer store around every headword and
        # matches the longest letter first (H9425); until it did, both
        # dictionaries collapsed into one "/" bucket and their shards
        # carried no letter page at all. A bucket that is still not a
        # letter (Knauer's hyphen-led suffix headwords) has no letter page
        # in the sitemap, and every headword page is listed anyway.
        letters = [
            entry["letter"]
            for entry in dict_service.alphabet_index(entries)
            if entry["letter"].isalpha()
        ]
        head_page = (
            f"  <url><loc>{base}/slovari/{code}</loc>{lm}<priority>0.8</priority></url>"
        )
        letter_pages = [
            f"  <url><loc>{base}/slovari/{code}/a/{quote(letter, safe='')}</loc>"
            f"{lm}<priority>0.6</priority></url>"
            for letter in letters
        ]
        # Homonyms share one page, so the URL set is the distinct slugs.
        slugs = sorted({e.slug for e in entries})
        if 1 + len(letter_pages) + len(slugs) > _SITEMAP_URL_CAP:
            logging.getLogger(__name__).warning(
                "sitemap-dict/%s.xml: %d headwords exceed the %d-URL cap with "
                "the alphabet pages; listing alphabet pages only",
                code,
                len(slugs),
                _SITEMAP_URL_CAP,
            )
            slugs = []
        entry_pages = [
            f"  <url><loc>{base}/slovari/{code}/{quote(slug, safe='')}</loc>"
            f"{lm}<priority>0.5</priority></url>"
            for slug in slugs
        ]
        urls = [head_page] + letter_pages + entry_pages
    except Exception:
        # Fail soft like the rest of this module (the index stays servable),
        # but never silently: an empty shard de-lists a whole dictionary.
        logging.getLogger(__name__).exception(
            "sitemap-dict/%s.xml: could not enumerate the dictionary", code
        )
        urls = []
    body = _render_urlset(urls)
    _dict_shard_cache[code] = (cache_key, body)
    return _xml_response(body)
