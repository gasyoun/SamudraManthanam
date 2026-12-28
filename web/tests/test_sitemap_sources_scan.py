"""`/sitemap-sources.xml` parallel-source classification — ONE pass, memoised.

Regression guard for the hang nginx logged as 499s on that route from
17-12-2026 to 28-12-2026. `corpus_lines` is an FTS5 table whose `source_id`
and `line_html` columns are UNINDEXED, so a per-source
`EXISTS (… line_html LIKE '%chapter_block iast%')` is one full table pass per
source that has no marker line. The 16-12-2026 re-ingest brought 231 such
sources into a 744,151-row table and the route began to take minutes.

Pinned here:
- the classification is exactly ONE un-correlated scan in the query plan;
- it classifies every source the way the row predicate does;
- the pass is memoised: a second call issues no scan, a re-ingest invalidates;
- a pass slower than its budget still yields a well-formed sitemap (served
  without hreflang alternates) — the route answers instead of hanging.
"""
import xml.etree.ElementTree as ET

import aiosqlite
import pytest
import pytest_asyncio
from fastapi.testclient import TestClient

from app.main import app, _fetch_parallel_source_slugs
from app.routers import seo
from app.settings import settings

client = TestClient(app)

_SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
MARKER = '<div class="chapter_block iast">'
LINE_INSERT = (
    "INSERT INTO corpus_lines (line_text, line_html, source_id, line_num, link_id, chapter) "
    "VALUES (?, ?, ?, ?, ?, '')"
)
PARALLEL = {"par-813", "par-814"}


@pytest_asyncio.fixture
async def mixed_corpus():
    """Three dictionary-like sources with no marker line (many lines each —
    the shape of the 222,390-line `dic_mw` on production) and two parallel
    ones whose first marker line comes last (line 40 of 41)."""
    db = await aiosqlite.connect(settings.DB_PATH)
    try:
        for sid in (810, 811, 812):
            await db.execute(
                "INSERT INTO sources (id, filename, title, sort_order, slug) VALUES (?, ?, ?, ?, ?)",
                (sid, f"dic-{sid}.html", f"Dictionary {sid}", sid, f"dic-{sid}"),
            )
            await db.executemany(
                LINE_INSERT,
                [
                    (f"w{i}", f'<div class="dict-entry">w{i}</div>', sid, i, f"{sid}.{i}")
                    for i in range(40)
                ],
            )
        for sid in (813, 814):
            await db.execute(
                "INSERT INTO sources (id, filename, title, sort_order, slug) VALUES (?, ?, ?, ?, ?)",
                (sid, f"par-{sid}.html", f"Parallel {sid}", sid, f"par-{sid}"),
            )
            rows = [
                (
                    f"ru{i}",
                    f'<div class="chapter_block translation">ru{i}</div>',
                    sid,
                    i,
                    f"{sid}.{i}",
                )
                for i in range(40)
            ]
            rows.append(("sa", f"{MARKER}sa</div>", sid, 40, f"{sid}.40"))
            await db.executemany(LINE_INSERT, rows)
        await db.commit()
    finally:
        await db.close()
    yield
    db = await aiosqlite.connect(settings.DB_PATH)
    try:
        await db.execute("DELETE FROM corpus_lines WHERE source_id BETWEEN 810 AND 814")
        await db.execute("DELETE FROM sources WHERE id BETWEEN 810 AND 814")
        await db.commit()
    finally:
        await db.close()


async def _open():
    return await aiosqlite.connect(settings.DB_PATH)


@pytest.mark.asyncio
async def test_classification_is_one_uncorrelated_scan():
    """`corpus_lines` cannot seek on `source_id`/`line_html`, so the number of
    table passes IS the cost: one pass, never a correlated subquery."""
    db = await _open()
    try:
        rows = await (await db.execute("EXPLAIN QUERY PLAN " + seo._PARALLEL_SOURCE_IDS_SQL)).fetchall()
    finally:
        await db.close()
    plan = "\n".join(str(row[3]) for row in rows)
    # `VIRTUAL TABLE INDEX 0:` is an FTS5 full pass (0 = no MATCH constraint).
    assert plan.count("VIRTUAL TABLE INDEX") == 1, plan
    assert "VIRTUAL TABLE INDEX 0:" in plan  # a LIKE can only ever be a pass
    assert "CORRELATED" not in plan, plan


@pytest.mark.asyncio
async def test_single_pass_matches_the_row_predicate(mixed_corpus):
    """Same answer as asking the marker question of every row in Python."""
    db = await _open()
    try:
        got = await _fetch_parallel_source_slugs(db)
        expected = set()
        cursor = await db.execute(
            "SELECT s.slug, cl.line_html FROM corpus_lines cl JOIN sources s ON s.id = cl.source_id"
        )
        async for slug, html in cursor:
            if "chapter_block iast" in (html or ""):
                expected.add(slug)
    finally:
        await db.close()
    assert got == expected == PARALLEL


@pytest.mark.asyncio
async def test_pass_is_memoised_until_the_corpus_is_reingested(mixed_corpus, monkeypatch):
    scans = []
    real = seo._scan_parallel_ids

    async def counting(db):
        scans.append(1)
        return await real(db)

    monkeypatch.setattr(seo, "_scan_parallel_ids", counting)
    db = await _open()
    try:
        first = await _fetch_parallel_source_slugs(db)
        second = await _fetch_parallel_source_slugs(db)
        assert first == second == PARALLEL
        assert len(scans) == 1, "second call must be served from the memo"

        # A re-ingest rewrites corpus_meta.generated_at -> the memo is stale.
        await db.execute(
            "INSERT OR REPLACE INTO corpus_meta (key, value) VALUES ('generated_at', '2026-12-28T00:00:00')"
        )
        await db.commit()
        assert await _fetch_parallel_source_slugs(db) == PARALLEL
        assert len(scans) == 2, "a changed generated_at must trigger a new pass"
    finally:
        await db.execute("DELETE FROM corpus_meta WHERE key = 'generated_at'")
        await db.commit()
        await db.close()


def test_sitemap_serves_when_the_pass_exceeds_its_budget(mixed_corpus, monkeypatch):
    """Cold + slow pass: the route answers within the budget with a valid
    sitemap minus hreflang alternates; once the memo is gone and the budget
    is sane the alternates are back."""
    monkeypatch.setattr(seo, "_PARALLEL_SCAN_BUDGET_S", 0.0)
    r = client.get("/sitemap-sources.xml")
    assert r.status_code == 200
    root = ET.fromstring(r.text)  # well-formed even on the degraded path
    locs = [u.findtext(_SITEMAP_NS + "loc") for u in root.findall(_SITEMAP_NS + "url")]
    assert any(loc.endswith("/sources/par-813") for loc in locs)
    assert "hreflang" not in r.text and "xhtml" not in r.text

    seo._reset_parallel_cache()
    monkeypatch.setattr(seo, "_PARALLEL_SCAN_BUDGET_S", 15.0)
    r2 = client.get("/sitemap-sources.xml")
    assert r2.status_code == 200
    ET.fromstring(r2.text)
    assert 'hreflang="ru"' in r2.text and "xhtml" in r2.text
