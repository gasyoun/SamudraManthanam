"""Server-rendered search page.

Pretty IRI (preferred, shareable):
    /s/Хастинапур
    /s/geo/Хастинапур

Legacy `/search/Хастинапур` and `?q=` still work and 301 onto `/s/` when
flags are defaults:
    /search?q=Хастинапур&src=mahabharata-ukazatel-geo
    /search/Хастинапур

This is the people-facing search surface — distinct from:
- `/`              live JS-driven search app (brand/home landing)
- `/q/{ascii}`     curated popular-term landings (ASCII slugs only)
- `/slovari/…`     dictionary pages (H7790)
- `/api/search`    POST JSON API consumed by the live app

Indexing: every result page serves `noindex,follow` (H7877) — see
`_should_noindex`. Indexable landings are `/q/{slug}` and the dictionaries.

The page server-renders results into the initial HTML payload so they are
usable without JavaScript and without a second round-trip. Form submission is
plain GET (`?q=`), then 301s to the pretty path so the address bar stays readable.

Canonical URL discipline
------------------------
Plain one-source (or all-sources) searches canonicalise to the Unicode path.
Regex / extra flags / multi-source stay on a query-string URL.
"""
import logging
import re
import time
from typing import Optional

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.db import get_db
from app.models import SearchMode
from app.search_urls import (
    can_use_pretty_path,
    expand_source_token,
    pretty_search_path,
    pretty_search_url,
)
from app.services.dispatch_service import dispatch_search
from app.services.html_service import render_fragment
from app.settings import settings

router = APIRouter(tags=["search-page"])
templates = Jinja2Templates(directory="templates")
from app import corpus_info
templates.env.globals["corpus_info"] = corpus_info
logger = logging.getLogger(__name__)


_SOURCE_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")


async def _resolve_source_filter(
    db, raw: Optional[str],
) -> tuple[Optional[list[int]], Optional[list[str]]]:
    """Resolve a `src=` filter of comma-separated tokens to source ids.

    Tokens are slugs (stable across re-ingests). Purely numeric tokens that
    don't match any slug are accepted as legacy source ids so pre-slug
    bookmarks keep working. Returns `(ids, slugs)` — ids feed the search,
    slugs feed the canonical URL — or `(None, None)` when the filter is
    absent or nothing resolves (treated as "all sources", matching the old
    silent-drop semantics).
    """
    if not raw:
        return None, None
    tokens = [t for t in raw.split(",") if t and _SOURCE_TOKEN_PATTERN.match(t)]
    if not tokens:
        return None, None
    resolved: dict[int, str] = {}
    placeholders = ",".join("?" * len(tokens))
    async with db.execute(
        f"SELECT id, slug FROM sources WHERE slug IN ({placeholders})", tokens
    ) as cur:
        matched_slugs = set()
        for row in await cur.fetchall():
            resolved[row[0]] = row[1]
            matched_slugs.add(row[1])
    legacy_ids = [int(t) for t in tokens if t.isdigit() and t not in matched_slugs]
    if legacy_ids:
        placeholders = ",".join("?" * len(legacy_ids))
        async with db.execute(
            f"SELECT id, slug FROM sources WHERE id IN ({placeholders})", legacy_ids
        ) as cur:
            for row in await cur.fetchall():
                resolved[row[0]] = row[1] or str(row[0])
    if not resolved:
        return None, None
    return sorted(resolved.keys()), sorted(resolved.values())


def _canonical_search_url(
    *, base: str, query: str, mode: str, case_sensitive: bool,
    whole_word: bool, source_slugs: Optional[list[str]],
) -> str:
    """Build a normalised canonical URL (pretty path when flags are defaults)."""
    return pretty_search_url(
        base=base,
        query=query,
        mode=mode,
        case_sensitive=case_sensitive,
        whole_word=whole_word,
        source_slugs=source_slugs,
    )


def _should_noindex(*, query: str, mode: str, total: int) -> bool:
    """Return True — every `/s/` and `/search` result page is `noindex,follow`.

    Result pages are an unbounded set of thin, query-shaped URLs (H7877). They
    stay crawlable and useful to people following links from elsewhere; they
    just don't earn a place in a search engine's index. The indexable
    landings are the curated `/q/{slug}` pages and the dictionary pages.

    The keyword arguments are kept so call sites and tests read as before;
    the answer no longer depends on them.
    """
    return True


async def _render_search_page(
    request: Request,
    *,
    q: str,
    mode: SearchMode,
    cs: bool,
    ww: bool,
    src: Optional[str],
    redirect_query_string: bool = False,
):
    from app.main import _ss_link, _template_context

    base = settings.PUBLIC_BASE_URL.rstrip("/") if settings.PUBLIC_BASE_URL else ""

    # Empty-query landing: show the form, no search executed, noindex.
    if not q.strip():
        return templates.TemplateResponse(
            request=request,
            name="search_page.html",
            context=_template_context(
                ss_medium="search_page",
                query="",
                mode=mode.value,
                case_sensitive=cs,
                whole_word=ww,
                source_ids_raw=src or "",
                results_fragment="",
                total=0,
                elapsed_ms=0.0,
                noindex=True,
                canonical_url=f"{base}/search",
                og_title="Поиск по санскрито-русскому корпусу — Пахтанье океана",
                og_description=settings.SITE_DESCRIPTION,
                og_url=f"{base}/search",
            ),
        )

    # Run the search through the same dispatcher used by /api/search.
    start = time.time()
    db = await get_db(settings.DB_PATH)
    try:
        source_ids, source_slugs = await _resolve_source_filter(db, src)
        if redirect_query_string and can_use_pretty_path(
            query=q,
            mode=mode.value,
            case_sensitive=cs,
            whole_word=ww,
            source_slugs=source_slugs,
        ):
            target = pretty_search_path(q, source_slugs)
            return RedirectResponse(url=target, status_code=301)
        search_data = await dispatch_search(
            db, q, mode, cs, ww, source_ids, limit=5000
        )
    finally:
        await db.close()
    elapsed_ms = (time.time() - start) * 1000

    results = search_data["results"]
    search_metadata = search_data["search_metadata"]
    total = len(results)
    fragment = render_fragment(
        q, results, search_metadata=search_metadata, elapsed_ms=elapsed_ms,
    )

    canonical_url = _canonical_search_url(
        base=base, query=q, mode=mode.value,
        case_sensitive=cs, whole_word=ww, source_slugs=source_slugs,
    )
    noindex = _should_noindex(query=q, mode=mode.value, total=total)

    # SEO description: include the query and result count so SERP snippets are
    # actionable. The full description tail is the site default.
    if total:
        og_description = f"Найдено {total} стихов по запросу «{q.strip()}» в санскрито-русском параллельном корпусе."
    else:
        og_description = f"По запросу «{q.strip()}» ничего не найдено. {settings.SITE_DESCRIPTION}"

    return templates.TemplateResponse(
        request=request,
        name="search_page.html",
        context=_template_context(
            ss_medium="search_page",
            query=q,
            mode=mode.value,
            case_sensitive=cs,
            whole_word=ww,
            source_ids_raw=src or "",
            results_fragment=fragment,
            total=total,
            elapsed_ms=elapsed_ms,
            noindex=noindex,
            canonical_url=canonical_url,
            og_title=f"«{q.strip()}» — {total} результатов | Пахтанье океана",
            og_description=og_description,
            og_url=canonical_url,
        ),
    )


@router.get("/search", response_class=HTMLResponse)
async def search_page(
    request: Request,
    q: str = Query("", max_length=1000, description="Search query"),
    mode: SearchMode = Query(SearchMode.plain),
    cs: bool = Query(False, description="Case sensitive"),
    ww: bool = Query(False, description="Whole word"),
    src: Optional[str] = Query(None, description="Comma-separated source slugs (legacy: numeric IDs)"),
):
    return await _render_search_page(
        request,
        q=q,
        mode=mode,
        cs=cs,
        ww=ww,
        src=src,
        redirect_query_string=bool(q.strip()),
    )


@router.get("/s/{src}/{query:path}", response_class=HTMLResponse)
async def search_page_s_src_path(request: Request, src: str, query: str):
    if len(query) > 1000:
        return RedirectResponse(url="/search", status_code=302)
    return await _render_search_page(
        request,
        q=query,
        mode=SearchMode.plain,
        cs=False,
        ww=False,
        src=expand_source_token(src),
        redirect_query_string=False,
    )


@router.get("/s/{query:path}", response_class=HTMLResponse)
async def search_page_s_path(request: Request, query: str):
    if len(query) > 1000:
        return RedirectResponse(url="/search", status_code=302)
    return await _render_search_page(
        request,
        q=query,
        mode=SearchMode.plain,
        cs=False,
        ww=False,
        src=None,
        redirect_query_string=False,
    )


@router.get("/search/{src}/{query:path}", response_class=HTMLResponse)
async def search_page_src_path(request: Request, src: str, query: str):
    """H2751 long form — 301 onto `/s/{src}/{query}`."""
    if len(query) > 1000:
        return RedirectResponse(url="/search", status_code=302)
    return RedirectResponse(
        url=pretty_search_path(query, [expand_source_token(src)]),
        status_code=301,
    )


@router.get("/search/{query:path}", response_class=HTMLResponse)
async def search_page_path(request: Request, query: str):
    """H2751 long form — 301 onto `/s/{query}`."""
    if len(query) > 1000:
        return RedirectResponse(url="/search", status_code=302)
    return RedirectResponse(url=pretty_search_path(query), status_code=301)
