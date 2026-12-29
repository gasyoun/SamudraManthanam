"""Dictionary sitemaps: `/sitemap-dict/{code}.xml` (H7877).

Split out of `app.routers.seo` by the token-size gate; that module owns the
shared helpers (lastmod floor, URLset renderer) and this one only depends on
it — never the other way round.
"""

import asyncio
import logging
import time
from urllib.parse import quote

from fastapi import APIRouter
from fastapi.responses import Response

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

logger = logging.getLogger(__name__)
router = APIRouter(tags=["seo"])

# One sitemap file may carry at most 50,000 URLs (sitemaps.org protocol).
# The five dictionaries hold ~58k headwords together, so headword pages are
# sharded per dictionary: `/sitemap-dict/{code}.xml` lists the dictionary's
# alphabet-index pages and every distinct headword page. A dictionary that
# outgrows the cap on its own degrades to its alphabet-index pages only —
# they link to every headword — instead of shipping a protocol-invalid file.
_SITEMAP_URL_CAP = 50_000
_dict_shard_cache: dict[str, tuple[str, str]] = {}

# ──────────────────────────────────────────────────────────────────────────────
# Cold builds: one per shard, off the loop, under a budget (H9428, 29-12-2026).
#
# The memo below already keys on `corpus_info.generated_at`, and it works: a
# warm shard is served from it (TTFB 70–120 ms measured from outside, nearly
# all of it network). What it did not cover is the COLD worker.
#
# `corpus_lines` has no index on `source_id`, so loading a dictionary is a
# full pass over 744,151 rows. Measured on the live box, one cold shard is
# 0.7–1.25 s (scan + fetch ≈ 0.5 s, parse ≈ 0.15 s, render ≈ 0.6 s for
# kochergina's 29,180 entries) — all of it on the event loop, once per shard
# per worker, and with no coalescing: every request that arrived mid-build
# started a pass of its own and waited behind the others. The service runs
# two workers, so each deploy leaves ten such builds pending; right after
# the 28-12-2026 one a probe measured 12.7 s for kochergina and 7.2 s for
# kossovich this way, while warm runs in the same hour took 0.5 s.
#
# Now at most one build per shard runs at a time (per-code lock, memo
# re-checked inside it), the render — the one stage that is pure CPU — runs
# on a worker thread so the loop keeps serving, and a build that exceeds
# `_SHARD_BUILD_BUDGET_S` answers 503 + Retry-After. Never an empty 200:
# this module fails soft to an empty URLset on errors, and for this route
# that is the one answer a crawler would believe — it de-lists a whole
# dictionary. A timed-out build is not retried for `_SHARD_RETRY_S`.
# ──────────────────────────────────────────────────────────────────────────────

_SHARD_BUILD_BUDGET_S = 20.0
_SHARD_RETRY_S = 60.0
_dict_shard_locks: dict[str, asyncio.Lock] = {}
_dict_shard_retry_at: dict[str, float] = {}


def _reset_dict_shard_cache() -> None:
    """Forget the memoised shards, their locks and the retry gate (tests)."""
    _dict_shard_cache.clear()
    _dict_shard_locks.clear()
    _dict_shard_retry_at.clear()


def _shard_lock(code: str) -> asyncio.Lock:
    lock = _dict_shard_locks.get(code)
    if lock is None:
        lock = _dict_shard_locks[code] = asyncio.Lock()
    return lock


def _render_shard(code: str, entries: list, base: str, lastmod: str) -> str:
    """URLset of one dictionary from its parsed entries.

    Pure and synchronous on purpose: it is the heavy stage of a cold build
    (sorting the slugs and percent-encoding one URL per headword) and runs
    on a worker thread.
    """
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
        logger.warning(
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
    return _render_urlset([head_page] + letter_pages + entry_pages)


async def _build_shard(code: str, base: str, lastmod: str) -> str:
    """Cold build of one shard: resolve the dictionary, load its entries
    (`dict_service` memoises those per process, so dictionary pages built
    before are free here and vice versa), render off the loop.

    A dictionary that is not in the corpus yields an empty URLset — its
    page is noindex, so there is nothing to submit.
    """
    db = await get_db(settings.DB_PATH)
    try:
        source_ids = await dict_service.resolve_dict_source_ids(db)
        sid = source_ids.get(code)
        if sid is None:
            return _render_urlset([])
        entries = await dict_service.get_dict_index(
            db, settings.DB_PATH, corpus_info.corpus_version or "", sid, code
        )
    finally:
        await db.close()
    return await asyncio.to_thread(_render_shard, code, entries, base, lastmod)


def _retry_later() -> Response:
    """503 with `Retry-After`: the shard exists, it is just not built yet."""
    return Response(
        content="sitemap shard is being built",
        status_code=503,
        media_type="text/plain",
        headers={"Retry-After": str(int(_SHARD_RETRY_S))},
    )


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

    async with _shard_lock(code):
        # Whoever held the lock just before built this very shard.
        cached = _dict_shard_cache.get(code)
        if cached and cached[0] == cache_key:
            return _xml_response(cached[1])
        if time.monotonic() < _dict_shard_retry_at.get(code, 0.0):
            return _retry_later()
        try:
            body = await asyncio.wait_for(
                _build_shard(code, base, lastmod), _SHARD_BUILD_BUDGET_S
            )
        except asyncio.TimeoutError:
            _dict_shard_retry_at[code] = time.monotonic() + _SHARD_RETRY_S
            logger.warning(
                "sitemap-dict/%s.xml: cold build exceeded %.0fs; answering 503, "
                "not retried for %.0fs",
                code,
                _SHARD_BUILD_BUDGET_S,
                _SHARD_RETRY_S,
            )
            return _retry_later()
        except Exception:
            # Fail soft like the rest of this module (the index stays
            # servable), but never silently: an empty shard de-lists a whole
            # dictionary.
            logger.exception(
                "sitemap-dict/%s.xml: could not enumerate the dictionary", code
            )
            body = _render_urlset([])
        _dict_shard_retry_at.pop(code, None)
        _dict_shard_cache[code] = (cache_key, body)
    return _xml_response(body)
