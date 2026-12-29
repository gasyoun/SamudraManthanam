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

import html as _html
import logging
import re
import time
from typing import Optional
from urllib.parse import parse_qsl, quote as _quote_path, urlencode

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
from app.services.search_service import plain_fts_expression
from app.settings import settings

router = APIRouter(tags=["search-page"])
templates = Jinja2Templates(directory="templates")
from app import corpus_info

templates.env.globals["corpus_info"] = corpus_info
logger = logging.getLogger(__name__)


_SOURCE_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")

# ── The page is bounded in rows and in bytes (H9428) ─────────────────────────
# `/s/svasti` used to render every hit into the first document: 5,771,270 B on
# production, 7.2 s for a retry. The query itself was never the cost (560 rows,
# 0.02 s measured on the live corpus) — the result template emits ~10 KB per
# hit (the line's HTML once more inside `data-text`, a KWIC excerpt, share
# links), so the page grew with the hit count and Jinja rendered all of it.
#
# Two bounds, because rows alone cannot bound bytes: the largest single
# `line_html` in the production corpus is 615,106 B, so ONE hit can outgrow
# any row cap. `SEARCH_PAGE_SIZE` pages; `_FRAGMENT_BUDGET_BYTES` caps what
# the results block may weigh, leaving the rest of the 500 KB acceptance
# figure to the page chrome.
SEARCH_PAGE_SIZE = 30
_FRAGMENT_BUDGET_BYTES = 330_000
_TEASER_CHARS = 1_500
_MAX_PAGE = 10_000


async def _resolve_source_filter(
    db,
    raw: Optional[str],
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
    *,
    base: str,
    query: str,
    mode: str,
    case_sensitive: bool,
    whole_word: bool,
    source_slugs: Optional[list[str]],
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


def _page_url(request: Request, page: int) -> str:
    """Same path and flags, with `page=N` (the first page carries no `page`)."""
    params = [
        (k, v)
        for k, v in parse_qsl(request.url.query, keep_blank_values=True)
        if k != "page"
    ]
    if page > 1:
        params.append(("page", str(page)))
    query = urlencode(params)
    return _quote_path(request.url.path, safe="/") + (f"?{query}" if query else "")


def _row_bytes(row: dict) -> int:
    """What a row costs the fragment before the template gets to it."""
    return len(row.get("line_html") or "") + 4 * len(row.get("line_text") or "")


def _to_teaser(row: dict) -> None:
    """Replace a giant line's payload with a bounded plain-text excerpt.

    The citation block keeps its link to the source page, so the reader still
    reaches the full line; this page just stops carrying it.
    """
    text = (row.get("line_text") or "")[:_TEASER_CHARS]
    row["line_text"] = text
    row["line_html"] = _html.escape(text) + "&hellip;"


def _bounded_fragment(
    q: str,
    results: list,
    *,
    search_metadata,
    elapsed_ms: float,
) -> str:
    """`render_fragment` under `_FRAGMENT_BUDGET_BYTES`.

    A page over budget keeps every row listed — the heaviest lines become
    teasers, largest first, until it fits — so `?page=N` never skips a hit.
    Only if even teasers do not fit (they always do at `SEARCH_PAGE_SIZE`)
    is the list halved.
    """
    fragment = render_fragment(
        q,
        results,
        search_metadata=search_metadata,
        elapsed_ms=elapsed_ms,
    )
    if len(fragment) <= _FRAGMENT_BUDGET_BYTES:
        return fragment
    for row in sorted(results, key=_row_bytes, reverse=True):
        _to_teaser(row)
        fragment = render_fragment(
            q,
            results,
            search_metadata=search_metadata,
            elapsed_ms=elapsed_ms,
        )
        if len(fragment) <= _FRAGMENT_BUDGET_BYTES:
            return fragment
    rows = results
    while len(fragment) > _FRAGMENT_BUDGET_BYTES and len(rows) > 1:
        rows = rows[: (len(rows) + 1) // 2]
        fragment = render_fragment(
            q,
            rows,
            search_metadata=search_metadata,
            elapsed_ms=elapsed_ms,
        )
    return fragment


async def _count_matches(
    db, q: str, *, cs: bool, ww: bool, source_ids
) -> Optional[int]:
    """Exact hit count for a plain, unfiltered query, else `None`.

    Only the shape that pages in SQLite is counted: it is one indexed FTS5
    count (0.003 s for 560 hits on the live corpus) and keeps «Найдено N»
    and the page count truthful. Regex, morphological and case/whole-word
    pages are not cheap to count — they report what they show.
    """
    if cs or ww:
        return None
    fts_query = plain_fts_expression(q, False)
    if fts_query is None:
        return 0
    source_filter = ""
    params = [fts_query]
    if source_ids is not None:
        if not source_ids:
            return 0
        source_filter = "AND source_id IN ({})".format(",".join("?" * len(source_ids)))
        params.extend(source_ids)
    try:
        async with db.execute(
            "SELECT COUNT(*) FROM corpus_lines cl "
            f"WHERE corpus_lines MATCH ? {source_filter}",
            params,
        ) as cursor:
            return (await cursor.fetchone())[0]
    except Exception:
        return None


async def _render_search_page(
    request: Request,
    *,
    q: str,
    mode: SearchMode,
    cs: bool,
    ww: bool,
    src: Optional[str],
    redirect_query_string: bool = False,
    page: int = 1,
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

    # Run the search through the same dispatcher used by /api/search — one
    # page window plus one lookahead row that says whether a next page exists.
    start = time.time()
    offset = (page - 1) * SEARCH_PAGE_SIZE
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
            sep = "&" if "?" in target else "?"
            return RedirectResponse(
                url=target + (f"{sep}page={page}" if page > 1 else ""),
                status_code=301,
            )
        search_data = await dispatch_search(
            db,
            q,
            mode,
            cs,
            ww,
            source_ids,
            limit=SEARCH_PAGE_SIZE + 1,
            offset=offset,
        )
        total = (
            await _count_matches(db, q, cs=cs, ww=ww, source_ids=source_ids)
            if mode == SearchMode.plain
            else None
        )
    finally:
        await db.close()
    elapsed_ms = (time.time() - start) * 1000

    results = search_data["results"]
    search_metadata = search_data["search_metadata"]
    has_next = len(results) > SEARCH_PAGE_SIZE
    results = results[:SEARCH_PAGE_SIZE]
    has_prev = page > 1
    total_exact = total is not None
    if not total_exact:
        # Not cheap to count: report what this page proves. Without the
        # lookahead row the window's end IS the result set's end.
        total = offset + len(results)
        # Without a count, the window's end is the set's end only when the
        # window itself has rows: an empty window proves just "nothing at
        # this offset", and a total guessed from it would walk the reader
        # back one redirect per page.
        total_exact = bool(results) and not has_next
    if not results and page > 1:
        # Past the last page: hand the reader to that page instead of an
        # empty one numbered beyond the end.
        last = max(1, -(-total // SEARCH_PAGE_SIZE)) if total_exact else 1
        return RedirectResponse(url=_page_url(request, last), status_code=302)
    fragment = _bounded_fragment(
        q,
        results,
        search_metadata=search_metadata,
        elapsed_ms=elapsed_ms,
    )
    pages = max(1, -(-total // SEARCH_PAGE_SIZE)) if total_exact else None

    canonical_url = _canonical_search_url(
        base=base,
        query=q,
        mode=mode.value,
        case_sensitive=cs,
        whole_word=ww,
        source_slugs=source_slugs,
    )
    noindex = _should_noindex(query=q, mode=mode.value, total=total)

    # SEO description: include the query and result count so SERP snippets are
    # actionable. The full description tail is the site default. A count that
    # is only a floor (modes the page does not count) is not stated as one.
    if total and total_exact:
        og_description = f"Найдено {total} стихов по запросу «{q.strip()}» в санскрито-русском параллельном корпусе."
    elif total:
        og_description = f"Результаты поиска по запросу «{q.strip()}» в санскрито-русском параллельном корпусе. {settings.SITE_DESCRIPTION}"
    else:
        og_description = (
            f"По запросу «{q.strip()}» ничего не найдено. {settings.SITE_DESCRIPTION}"
        )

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
            # Pagination (H9428). Every page canonicalises to the first: a
            # result page is noindex anyway, and the pretty path is its name.
            page=page,
            pages=pages,
            total_exact=total_exact,
            has_prev=has_prev,
            has_next=has_next,
            prev_url=_page_url(request, page - 1) if has_prev else "",
            next_url=_page_url(request, page + 1) if has_next else "",
            shown_first=offset + 1 if results else 0,
            shown_last=offset + len(results),
        ),
    )


@router.get("/search", response_class=HTMLResponse)
async def search_page(
    request: Request,
    q: str = Query("", max_length=1000, description="Search query"),
    mode: SearchMode = Query(SearchMode.plain),
    cs: bool = Query(False, description="Case sensitive"),
    ww: bool = Query(False, description="Whole word"),
    src: Optional[str] = Query(
        None, description="Comma-separated source slugs (legacy: numeric IDs)"
    ),
    page: int = Query(1, ge=1, le=_MAX_PAGE, description="Result page (30 per page)"),
):
    return await _render_search_page(
        request,
        q=q,
        mode=mode,
        cs=cs,
        ww=ww,
        src=src,
        redirect_query_string=bool(q.strip()),
        page=page,
    )


@router.get("/s/{src}/{query:path}", response_class=HTMLResponse)
async def search_page_s_src_path(
    request: Request,
    src: str,
    query: str,
    page: int = Query(1, ge=1, le=_MAX_PAGE),
):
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
        page=page,
    )


@router.get("/s/{query:path}", response_class=HTMLResponse)
async def search_page_s_path(
    request: Request,
    query: str,
    page: int = Query(1, ge=1, le=_MAX_PAGE),
):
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
        page=page,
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
