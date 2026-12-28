"""robots.txt and the sitemap index + three child sitemaps.

Extracted from `app.main` by H1927 / Lane D2. Route paths, XML shape, priority
values and the hreflang alternate rules are unchanged — `app.main` still
re-exports the private helpers that the sitemap tests import directly.

The per-dictionary shards (`/sitemap-dict/{code}.xml`) live in
`app.routers.seo_dict` and import this module's helpers.
"""

import asyncio
import time

from fastapi import APIRouter
from fastapi.responses import Response

from app.db import get_db
from app.settings import settings

router = APIRouter(tags=["seo"])


@router.get("/robots.txt")
async def robots():
    sitemap_url = (settings.PUBLIC_BASE_URL.rstrip("/") + "/sitemap.xml") if settings.PUBLIC_BASE_URL else "/sitemap.xml"
    content = f"User-agent: *\nDisallow: /api/\nAllow: /\nSitemap: {sitemap_url}\n"
    return Response(content=content, media_type="text/plain")


async def _get_corpus_lastmod(db) -> str:
    """Return the corpus-build date in `YYYY-MM-DD` form for `<lastmod>`,
    or an empty string when `corpus_meta.generated_at` is missing/unparseable.

    `generated_at` is written by `ingest.ingest` as a full ISO timestamp
    (`2026-05-17T12:34:56.789012`); the sitemap only needs the date prefix.
    Date-only is W3C-DTF compliant and sufficient for crawl-freshness
    signalling — Google honours daily granularity for `<lastmod>`.
    """
    try:
        async with db.execute(
            "SELECT value FROM corpus_meta WHERE key = 'generated_at'"
        ) as cursor:
            row = await cursor.fetchone()
        if not row or not row[0]:
            return ""
        # The DB stores ISO 8601; sitemaps spec accepts YYYY-MM-DD. Take
        # the first 10 chars — robust to either '2026-05-17' or full
        # `2026-05-17T12:34:56.789012`.
        candidate = str(row[0])[:10]
        # Sanity-check the shape so a malformed value doesn't make every
        # `<lastmod>` invalid; Google will reject the whole sitemap on
        # malformed dates.
        if len(candidate) == 10 and candidate[4] == "-" and candidate[7] == "-":
            return candidate
        return ""
    except Exception:
        return ""


# ──────────────────────────────────────────────────────────────────────────────
# Lastmod floor from the application code (H7877).
#
# `<lastmod>` used to track only `corpus_meta.generated_at`. That is correct
# for corpus-content leaves, but it leaves every hub/landing page reading
# stale for as long as the corpus is not re-ingested — the live sitemap said
# 2026-08-14 in November while the app had deployed many times since. The
# home page, the /q/ landings and the dictionary pages change whenever the
# code or a template that renders them changes, so their lastmod is the LATER
# of the corpus build and the newest app source file.
#
# A `git pull` deploy stamps the files it touches with the pull time, so the
# newest mtime under app/ + templates/ is the deploy date of the current
# release. Source/compare leaves keep the corpus-only lastmod: their content
# is corpus lines, and a truthful (smaller) lastmod keeps crawlers trusting it.
# ──────────────────────────────────────────────────────────────────────────────

_APP_CODE_DATE: str | None = None  # lazily computed once per process
_CODE_SUFFIXES = frozenset({".py", ".html"})


def _compute_app_content_date() -> str:
    """`YYYY-MM-DD` of the newest `.py`/`.html` under `web/app` and
    `web/templates`, or an empty string when nothing can be stat'ed."""
    import os
    from datetime import date
    from pathlib import Path

    web_dir = Path(__file__).resolve().parents[2]  # …/web/app/routers/seo.py → web/
    newest = 0.0
    for root in (web_dir / "app", web_dir / "templates"):
        for dirpath, _dirs, files in os.walk(root):
            if "__pycache__" in dirpath:
                continue
            for name in files:
                if name.endswith(tuple(_CODE_SUFFIXES)):
                    try:
                        newest = max(newest, os.stat(os.path.join(dirpath, name)).st_mtime)
                    except OSError:
                        continue
    if not newest:
        return ""
    return date.fromtimestamp(newest).isoformat()


def _app_content_date() -> str:
    """Process-wide deploy date of the running code (see the note above)."""
    global _APP_CODE_DATE
    if _APP_CODE_DATE is None:
        _APP_CODE_DATE = _compute_app_content_date()
    return _APP_CODE_DATE


def _max_date(*dates: str) -> str:
    """Latest of the non-empty `YYYY-MM-DD` arguments, or `""`."""
    return max((d for d in dates if d), default="")


async def _hub_lastmod(db) -> str:
    """Lastmod for hub/landing pages: later of corpus build and app deploy."""
    return _max_date(await _get_corpus_lastmod(db), _app_content_date())


def _xml_response(content: str):
    """Wrap an XML string in a Response with the correct media type."""
    return Response(content=content, media_type="application/xml")


def _render_urlset(url_entries: list[str], *, include_xhtml: bool = False) -> str:
    """Wrap a list of `<url>…</url>` strings in a sitemap urlset envelope.

    `include_xhtml=True` declares the xhtml namespace on the urlset element,
    which is required when any `<url>` entry inside contains `<xhtml:link>`
    hreflang alternates (Google's preferred sitemap-level multilingual signal).
    """
    xhtml_attr = ' xmlns:xhtml="http://www.w3.org/1999/xhtml"' if include_xhtml else ""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"{xhtml_attr}>\n'
        + "\n".join(url_entries)
        + "\n</urlset>\n"
    )


def _render_sitemapindex(sitemap_entries: list[str]) -> str:
    """Wrap a list of `<sitemap>…</sitemap>` strings in a sitemapindex envelope."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(sitemap_entries)
        + "\n</sitemapindex>\n"
    )


def _sitemap_base() -> str:
    """XML-escaped `PUBLIC_BASE_URL` (operator-controlled; & must become &amp;)."""
    from xml.sax.saxutils import escape as xml_escape
    raw_base = settings.PUBLIC_BASE_URL.rstrip("/") if settings.PUBLIC_BASE_URL else ""
    return xml_escape(raw_base)


async def _fetch_source_ids(db) -> list[int]:
    """Legacy: returns numeric IDs. Retained for tests; new code should use
    `_fetch_source_slugs` so the sitemap emits stable URLs."""
    async with db.execute("SELECT id FROM sources ORDER BY sort_order") as cursor:
        return [row[0] for row in await cursor.fetchall()]


async def _fetch_source_slugs(db) -> list[str]:
    """Return slugs of every source in `sort_order`. Skips rows where the
    slug is NULL or empty (shouldn't happen post-migration, but defensive)."""
    async with db.execute(
        "SELECT slug FROM sources WHERE slug IS NOT NULL AND slug != '' "
        "ORDER BY sort_order"
    ) as cursor:
        return [row[0] for row in await cursor.fetchall()]


# ──────────────────────────────────────────────────────────────────────────────
# Parallel-source classification — ONE pass, memoised (H7877, 28-12-2026).
#
# `corpus_lines` is an FTS5 virtual table whose `source_id` and `line_html`
# columns are both UNINDEXED: no predicate on them can seek, each one is a
# linear pass over every row. The first version of this helper ran a
# correlated `EXISTS (… line_html LIKE '%chapter_block iast%')` per source,
# i.e. one full pass per source that has no marker line. On the ~120k-line,
# mostly-parallel corpus it was written for that was cheap. After the
# 16-12-2026 re-ingest (744,151 rows, 235 sources, only 4 of them parallel)
# it made /sitemap-sources.xml take minutes — nginx has logged 499s for that
# route since 17-12-2026.
#
# Now one pass classifies every source. Measured on the production corpus
# (read-only backup, 28-12-2026): 0.53 s over 236 MB of `line_html`. The
# result is memoised per process while `corpus_meta.generated_at` is
# unchanged, the route waits for the pass no longer than
# `_PARALLEL_SCAN_BUDGET_S`, and a failed pass is not retried for
# `_PARALLEL_RETRY_S` — so the route can no longer hang or pile up.
# ──────────────────────────────────────────────────────────────────────────────

_PARALLEL_SCAN_BUDGET_S = 15.0   # the sitemap never waits longer than this
_PARALLEL_CACHE_TTL_S = 600.0    # a successful pass is reused this long
_PARALLEL_RETRY_S = 60.0         # a failed / timed-out pass is retried no sooner

# Exactly ONE linear scan of the FTS5 table. `test_sitemap_sources_scan.py`
# pins this to a single un-correlated scan in the query plan.
_PARALLEL_SOURCE_IDS_SQL = """
    SELECT cl.source_id FROM corpus_lines cl
    WHERE cl.line_html LIKE '%chapter_block iast%'
      AND cl.source_id IS NOT NULL
"""

_parallel_cache: dict = {}  # {gen, ids, ts, ok} — the last pass, see the note


def _reset_parallel_cache() -> None:
    """Forget the memoised classification (tests, or after a direct DB edit)."""
    _parallel_cache.clear()


async def _generated_at(db) -> str:
    """Full `corpus_meta.generated_at` value, or `""` (cheap indexed read)."""
    try:
        async with db.execute(
            "SELECT value FROM corpus_meta WHERE key = 'generated_at'"
        ) as cursor:
            row = await cursor.fetchone()
        return str(row[0]) if row and row[0] else ""
    except Exception:
        return ""


def _memoised_ids(gen: str) -> set[int] | None:
    """Memoised id-set for `gen` while it is fresh, else `None`."""
    c = _parallel_cache
    if not c or c["gen"] != gen:
        return None
    ttl = _PARALLEL_CACHE_TTL_S if c["ok"] else _PARALLEL_RETRY_S
    if time.monotonic() - c["ts"] >= ttl:
        return None
    return set(c["ids"])


async def _parallel_source_ids(db) -> set[int]:
    """IDs of the sources that carry at least one `chapter_block iast` line.

    One pass + memo (see the note above). Empty set when the pass fails or
    exceeds `_PARALLEL_SCAN_BUDGET_S` — the sitemap must still serve.
    """
    gen = await _generated_at(db)
    hit = _memoised_ids(gen)
    if hit is not None:
        return hit
    ok, ids = False, []
    try:
        rows = await asyncio.wait_for(_scan_parallel_ids(db), _PARALLEL_SCAN_BUDGET_S)
        ok, ids = True, [row[0] for row in rows]
    except Exception:
        pass
    _parallel_cache.update(gen=gen, ids=ids, ts=time.monotonic(), ok=ok)
    return set(ids)


async def _scan_parallel_ids(db) -> list:
    """The single linear pass itself; raises on error or on budget expiry."""
    async with db.execute(_PARALLEL_SOURCE_IDS_SQL) as cursor:
        return await cursor.fetchall()


async def _fetch_parallel_source_slugs(db) -> set[str]:
    """Return slugs of sources whose corpus_lines carry the `chapter_block
    iast` marker — i.e. parallel-content sources that earn hreflang
    alternates in the sitemap. Memoised single pass, see the note above.
    """
    try:
        ids = sorted(await _parallel_source_ids(db))
        if not ids:
            return set()
        marks = ",".join("?" * len(ids))
        async with db.execute(
            "SELECT slug FROM sources "
            "WHERE slug IS NOT NULL AND slug != '' AND id IN ({})".format(marks),
            ids,
        ) as cursor:
            return {row[0] for row in await cursor.fetchall()}
    except Exception:
        return set()


async def _fetch_parallel_source_ids(db) -> set[int]:
    """Legacy numeric-ID twin of `_fetch_parallel_source_slugs`, retained for
    tests. Same memoised single pass — never a per-source scan.
    Fails soft to an empty set so the sitemap still serves on errors.
    """
    return await _parallel_source_ids(db)


# ──────────────────────────────────────────────────────────────────────────────
# Sitemap index + three child sitemaps.
#
# Why split: the previous flat sitemap reached 1,420 URLs and ~145 KB. Splitting
# into core (~34) / sources (~148) / compare-leaves (~1,238) gives crawlers
# clearer prioritisation signals and keeps the high-value hub pages off the same
# document as the long-tail verse URLs. The robots.txt `Sitemap: /sitemap.xml`
# directive still points at the index — Google transparently follows children.
# ──────────────────────────────────────────────────────────────────────────────

async def _corpus_lastmod_safe() -> str:
    """Corpus-build lastmod, or `""` on any failure (the sitemap must serve)."""
    try:
        db = await get_db(settings.DB_PATH)
        try:
            return await _get_corpus_lastmod(db)
        finally:
            await db.close()
    except Exception:
        return ""


@router.get("/sitemap.xml")
async def sitemap_index():
    """Sitemap index: core + sources + compare, then one dictionary shard
    per dictionary (H7790 layers, submitted since H7877)."""
    from app.services.dict_service import DICTS

    base = _sitemap_base()
    corpus_lm = await _corpus_lastmod_safe()
    hub = _max_date(corpus_lm, _app_content_date())
    lm_hub = f"<lastmod>{hub}</lastmod>" if hub else ""
    lm_corpus = f"<lastmod>{corpus_lm}</lastmod>" if corpus_lm else ""
    entries = [
        f"  <sitemap><loc>{base}/sitemap-core.xml</loc>{lm_hub}</sitemap>",
        f"  <sitemap><loc>{base}/sitemap-sources.xml</loc>{lm_corpus}</sitemap>",
        f"  <sitemap><loc>{base}/sitemap-compare.xml</loc>{lm_corpus}</sitemap>",
    ]
    for code in DICTS:
        entries.append(
            f"  <sitemap><loc>{base}/sitemap-dict/{code}.xml</loc>{lm_hub}</sitemap>"
        )
    return _xml_response(_render_sitemapindex(entries))


@router.get("/sitemap-core.xml")
async def sitemap_core():
    """High-value hub pages: root + 3 work hubs + 30 popular-query landings
    + the dictionary landing and the five per-dictionary pages (H7877)."""
    from app.compare_config import WORKS
    from app.popular_terms import POPULAR_TERMS
    from app.services.dict_service import DICTS

    base = _sitemap_base()
    lastmod = _app_content_date()
    # Only dictionaries that are actually in the corpus: a missing one
    # renders its "not yet loaded" page as noindex, and a sitemap must never
    # submit a noindex URL.
    dict_codes: list[str] = []
    try:
        db = await get_db(settings.DB_PATH)
        try:
            from app.services.dict_service import resolve_dict_source_ids
            lastmod = _max_date(await _get_corpus_lastmod(db), _app_content_date())
            available = await resolve_dict_source_ids(db)
            dict_codes = [code for code in DICTS if code in available]
        finally:
            await db.close()
    except Exception:
        pass

    lm = f"<lastmod>{lastmod}</lastmod>" if lastmod else ""
    urls = [f"  <url><loc>{base}/</loc>{lm}<priority>1.0</priority></url>"]
    urls.append(f"  <url><loc>{base}/chronology</loc>{lm}<priority>0.8</priority></url>")
    for work_slug in WORKS:
        urls.append(f"  <url><loc>{base}/compare/{work_slug}</loc>{lm}<priority>0.9</priority></url>")
    for slug in POPULAR_TERMS:
        urls.append(f"  <url><loc>{base}/q/{slug}</loc>{lm}<priority>0.9</priority></url>")
    urls.append(f"  <url><loc>{base}/slovari</loc>{lm}<priority>0.9</priority></url>")
    for code in dict_codes:
        urls.append(f"  <url><loc>{base}/slovari/{code}</loc>{lm}<priority>0.8</priority></url>")
    return _xml_response(_render_urlset(urls))


@router.get("/sitemap-sources.xml")
async def sitemap_sources():
    """One entry per `/sources/{slug}` for non-parallel sources, three entries
    (bare + `?lang=ru` + `?lang=sa`) for parallel sources. Each parallel
    entry carries the full `<xhtml:link>` hreflang alternate set, which is
    Google's preferred sitemap-level signal for multilingual content.
    Slug URLs (not numeric IDs) so the sitemap survives re-ingest renumbering.
    """
    from urllib.parse import quote

    base = _sitemap_base()
    slugs: list[str] = []
    parallel_slugs: set[str] = set()
    lastmod = ""
    try:
        db = await get_db(settings.DB_PATH)
        try:
            slugs = await _fetch_source_slugs(db)
            parallel_slugs = await _fetch_parallel_source_slugs(db)
            lastmod = await _get_corpus_lastmod(db)
        finally:
            await db.close()
    except Exception:
        slugs = []

    lm = f"<lastmod>{lastmod}</lastmod>" if lastmod else ""
    urls: list[str] = []
    for slug in slugs:
        # Cyrillic-derived slugs are already ASCII via transliteration, but
        # underscores etc. are URL-safe so `quote` is mostly a no-op here.
        encoded = quote(slug, safe="-_")
        source_url = f"{base}/sources/{encoded}"
        if slug in parallel_slugs:
            # Per Google: each language variant gets its own <url> entry,
            # and each entry repeats the full alternate set (including a
            # self-reference). The bare URL is the x-default.
            alternates = (
                f'<xhtml:link rel="alternate" hreflang="x-default" href="{source_url}"/>'
                f'<xhtml:link rel="alternate" hreflang="ru" href="{source_url}?lang=ru"/>'
                f'<xhtml:link rel="alternate" hreflang="sa" href="{source_url}?lang=sa"/>'
            )
            for variant_url in (source_url, f"{source_url}?lang=ru", f"{source_url}?lang=sa"):
                urls.append(
                    f"  <url><loc>{variant_url}</loc>{lm}<priority>0.8</priority>{alternates}</url>"
                )
        else:
            urls.append(
                f"  <url><loc>{source_url}</loc>{lm}<priority>0.8</priority></url>"
            )

    return _xml_response(_render_urlset(urls, include_xhtml=bool(parallel_slugs)))


@router.get("/sitemap-compare.xml")
async def sitemap_compare():
    """Leaf comparison URLs (~1,238 on the live corpus). Each verse where a
    `/compare/{work}/{ch}.{v}` page would surface at least one hit."""
    from app.compare_config import WORKS
    from app.services.compare_service import enumerate_verses

    base = _sitemap_base()
    work_verses: dict[str, list[tuple[int, int]]] = {}
    lastmod = ""
    try:
        db = await get_db(settings.DB_PATH)
        try:
            for work_slug in WORKS:
                try:
                    work_verses[work_slug] = await enumerate_verses(db, work_slug)
                except Exception:
                    work_verses[work_slug] = []
            lastmod = await _get_corpus_lastmod(db)
        finally:
            await db.close()
    except Exception:
        pass

    lm = f"<lastmod>{lastmod}</lastmod>" if lastmod else ""
    urls = [
        f"  <url><loc>{base}/compare/{work_slug}/{ch}.{v}</loc>{lm}<priority>0.7</priority></url>"
        for work_slug, verses in work_verses.items()
        for ch, v in verses
    ]
    return _xml_response(_render_urlset(urls))
