"""/sitemap-compare.xml — the leaf comparison URLs.

Its own module since H9424 (30-12-2026). The verse enumeration moved from one
linear FTS5 pass per work to ONE memoised pass shared with the
`/compare/{work}` index pages (`app.services.compare_service`), and the route
took one decision of its own — what an unknown answer means for a sitemap.
`app.routers.seo` sits at the token-size gate's limit; this imports its
helpers the same way `app.routers.seo_dict` does.
"""

from fastapi import APIRouter
from fastapi.responses import Response

from app.db import get_db
from app.routers.seo import (
    _get_corpus_lastmod,
    _render_urlset,
    _sitemap_base,
    _xml_response,
)
from app.settings import settings

router = APIRouter(tags=["seo"])

# The body of the 503 answered when the verse pass fails.
_SITEMAP_UNAVAILABLE = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    "<error>sitemap temporarily unavailable</error>\n"
)


@router.get("/sitemap-compare.xml")
async def sitemap_compare():
    """Leaf comparison URLs (~1,238 on the live corpus). Each verse where a
    `/compare/{work}/{ch}.{v}` page would surface at least one hit.

    The verses come from ONE memoised pass over `corpus_lines` that the
    per-work index pages share — until H9424 this was one linear FTS5 pass
    per work, 2.5–7.2 s on the live corpus, on every request. When that pass
    fails or exceeds its budget the route answers `503` with `Retry-After`:
    an empty `<urlset>` behind a 200 tells a crawler the verse URLs are gone,
    a 503 tells it to come back.
    """
    from app.compare_config import WORKS
    from app.services.compare_service import enumerate_all_verses

    base = _sitemap_base()
    work_verses: dict[str, list[tuple[int, int]]] = {}
    lastmod = ""
    try:
        db = await get_db(settings.DB_PATH)
        try:
            work_verses = await enumerate_all_verses(db)
            lastmod = await _get_corpus_lastmod(db)
        finally:
            await db.close()
    except Exception:
        return Response(
            status_code=503,
            content=_SITEMAP_UNAVAILABLE,
            media_type="application/xml",
            headers={"Retry-After": "120"},
        )

    lm = f"<lastmod>{lastmod}</lastmod>" if lastmod else ""
    urls = [
        f"  <url><loc>{base}/compare/{work_slug}/{ch}.{v}</loc>{lm}<priority>0.7</priority></url>"
        for work_slug in WORKS
        for ch, v in work_verses.get(work_slug, ())
    ]
    return _xml_response(_render_urlset(urls))
