"""Verse enumeration for `/sitemap-compare.xml` + `/compare/{work}` — ONE pass, memoised.

Regression guard for the slow route (H9424). `corpus_lines` is an FTS5 table
whose `source_id` and `link_id` columns are UNINDEXED, so `enumerate_verses`
ran one full table pass per work (plus one per bridge) on every request:
`/sitemap-compare.xml` called it once per work and memoised nothing. The live
probe measured 2.5–7.2 s per request on the 744,151-row corpus until
30-12-2026 — the same linear class `/sitemap-sources.xml` had in H7877.

Pinned here:
- the enumeration is exactly ONE un-correlated scan in the query plan;
- one pass gives the same answer as the per-work queries it replaced;
- the pass is memoised: every work, the index pages and the sitemap share it,
  and a re-ingest invalidates it;
- a pass that exceeds its budget makes the sitemap answer `503` + `Retry-After`
  (never an empty `<urlset>` behind a 200) and is not retried for a while.
"""

import asyncio
import xml.etree.ElementTree as ET

import aiosqlite
import pytest
import pytest_asyncio
from fastapi.testclient import TestClient

from app.compare_config import WORKS
from app.main import app
from app.services import compare_service as cs
from app.settings import settings

client = TestClient(app)

_SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
LINE_INSERT = (
    "INSERT INTO corpus_lines (line_text, line_html, source_id, line_num, link_id, chapter) "
    "VALUES (?, ?, ?, ?, ?, '')"
)
# (id, filename, link_ids) — filenames are the ones compare_config names.
SOURCES = (
    (
        810,
        "bhagavadgita-1788.html",
        ["1.1", "2.5", "chapter_1", "", "18.5", "19.1", "1.0"],
    ),
    (811, "bhagavadgita-erman.html", ["1.3-6", "1.7-3"]),
    (
        812,
        "06_mahabharata-bhishmaparva.html",  # Gītā bridge, chapter_offset 22
        ["23.1", "24.5", "22.9", "41.1"],
    ),
    (813, "yoga-sutry_zagumennov.html", ["1.1", "2.2-4", "5.1"]),
    (814, "shatakatrayam-serebryakov.html", ["3.100", "1.1"]),
    (815, "dic-815.html", ["1.1", "23.1", "2.5"] * 14),  # not a compare source
)
# An orphan line (no `sources` row) and the dictionary above both carry
# verse-shaped link_ids that must not leak into any work.
ORPHAN = (999, "1.1")
EXPECTED = {
    "bhagavadgita": [(1, 1), (1, 3), (1, 4), (1, 5), (1, 6), (2, 5), (18, 5)],
    "yogasutra": [(1, 1), (2, 2), (2, 3), (2, 4)],
    "shatakatrayam": [(1, 1), (3, 100)],
}


@pytest_asyncio.fixture
async def mixed_corpus():
    """Every work's sources plus a bridge, an unrelated dictionary-like source
    with verse-shaped link_ids, an orphan line, non-verse anchors, an inverted
    range, and out-of-range chapters on both ends."""
    db = await aiosqlite.connect(settings.DB_PATH)
    try:
        for sid, filename, link_ids in SOURCES:
            await db.execute(
                "INSERT INTO sources (id, filename, title, sort_order, slug) VALUES (?, ?, ?, ?, ?)",
                (sid, filename, f"Source {sid}", sid, f"src-{sid}"),
            )
            await db.executemany(
                LINE_INSERT,
                [
                    (f"t{i}", f"<p>t{i}</p>", sid, i, link_id)
                    for i, link_id in enumerate(link_ids)
                ],
            )
        await db.execute(
            LINE_INSERT, ("orphan", "<p>orphan</p>", ORPHAN[0], 1, ORPHAN[1])
        )
        await db.commit()
    finally:
        await db.close()
    yield
    db = await aiosqlite.connect(settings.DB_PATH)
    try:
        await db.execute(
            "DELETE FROM corpus_lines WHERE source_id BETWEEN 810 AND 815 OR source_id = 999"
        )
        await db.execute("DELETE FROM sources WHERE id BETWEEN 810 AND 815")
        await db.execute("DELETE FROM corpus_meta WHERE key = 'generated_at'")
        await db.commit()
    finally:
        await db.close()


async def _open():
    db = await aiosqlite.connect(settings.DB_PATH)
    db.row_factory = aiosqlite.Row
    return db


async def _legacy_per_work(db, work_slug):
    """`enumerate_verses` as it ran in production until 30-12-2026, verbatim:
    one `SELECT DISTINCT … JOIN sources` per work plus one per bridge."""
    work = WORKS[work_slug]
    chapter_count = work["chapter_count"]
    seen = set()
    filenames = [s["filename"] for s in work["sources"]]
    if filenames:
        placeholders = ",".join("?" * len(filenames))
        sql = f"""
            SELECT DISTINCT cl.link_id
            FROM corpus_lines cl
            JOIN sources s ON cl.source_id = s.id
            WHERE s.filename IN ({placeholders}) AND cl.link_id != ''
        """
        async with db.execute(sql, filenames) as cur:
            async for row in cur:
                for ch, v in cs._expand_link_id(row["link_id"]):
                    if 1 <= ch <= chapter_count and v >= 1:
                        seen.add((ch, v))
    for bridge in work.get("bridges", []):
        async with db.execute(
            """SELECT DISTINCT cl.link_id FROM corpus_lines cl
               JOIN sources s ON cl.source_id = s.id
               WHERE s.filename = ? AND cl.link_id != ''""",
            (bridge["filename"],),
        ) as cur:
            async for row in cur:
                for ch_src, v in cs._expand_link_id(row["link_id"]):
                    target_ch = ch_src - bridge["chapter_offset"]
                    if 1 <= target_ch <= chapter_count and v >= 1:
                        seen.add((target_ch, v))
    return sorted(seen)


#: The real pass, captured at import time — before any test monkeypatches it.
_REAL_SCAN = cs._scan_all_verses


def _patch_counting_scan(monkeypatch, scans):
    """Count entries into the single pass; the pass itself is the real one."""

    async def counting(db):
        scans.append(1)
        return await _REAL_SCAN(db)

    monkeypatch.setattr(cs, "_scan_all_verses", counting)


@pytest.mark.asyncio
async def test_verse_scan_is_one_uncorrelated_scan():
    """`corpus_lines` cannot seek on `source_id`/`link_id`, so the number of
    table passes IS the cost: one pass for every work, no join, no
    correlation — where the per-work query was one pass each."""
    db = await _open()
    try:
        rows = await (
            await db.execute("EXPLAIN QUERY PLAN " + cs._VERSE_SCAN_SQL)
        ).fetchall()
    finally:
        await db.close()
    plan = "\n".join(str(row[3]) for row in rows)
    # `VIRTUAL TABLE INDEX 0:` is an FTS5 full pass (0 = no MATCH constraint).
    assert plan.count("VIRTUAL TABLE INDEX") == 1, plan
    assert (
        "VIRTUAL TABLE INDEX 0:" in plan
    )  # a predicate on link_id can only ever be a pass
    assert "CORRELATED" not in plan, plan
    assert "TEMP B-TREE" not in plan, plan  # nothing is sorted or de-duplicated in SQL
    # The restriction to the configured sources is read once (an un-correlated
    # IN-list), never re-evaluated per corpus row.
    assert "LIST SUBQUERY" in plan, plan


@pytest.mark.asyncio
async def test_the_pass_is_restricted_to_the_configured_sources():
    """Only lines of the compare sources are fetched; the filenames come from
    `WORKS`, so a source added to the config is in the pass without touching
    this module again."""
    for filename in {s["filename"] for w in WORKS.values() for s in w["sources"]} | {
        b["filename"] for w in WORKS.values() for b in w.get("bridges", [])
    }:
        assert "s.filename IN (" in cs._VERSE_SCAN_SQL
        assert f"'{filename}'" in cs._VERSE_SCAN_SQL, filename
    assert "source_id IN (SELECT s.id FROM sources s" in cs._VERSE_SCAN_SQL


@pytest.mark.asyncio
async def test_single_pass_matches_the_per_work_queries_it_replaced(mixed_corpus):
    """Same answer as the per-work SQL that ran until 30-12-2026, and the
    spelled-out set — so the oracle is not checked against itself."""
    db = await _open()
    try:
        everything = await cs.enumerate_all_verses(db)
        assert list(everything) == list(WORKS)
        for slug in WORKS:
            got = await cs.enumerate_verses(db, slug)
            assert got == await _legacy_per_work(db, slug), slug
            assert got == EXPECTED[slug], slug
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_every_work_the_index_pages_and_the_sitemap_share_one_pass(
    mixed_corpus, monkeypatch
):
    """Three works, the sitemap and a hub page cost ONE pass between them. A
    re-ingest rewrites `corpus_meta.generated_at` -> the memo is stale."""
    scans = []
    _patch_counting_scan(monkeypatch, scans)
    db = await _open()
    try:
        for slug in WORKS:
            assert await cs.enumerate_verses(db, slug) == EXPECTED[slug]
    finally:
        await db.close()
    r = client.get("/sitemap-compare.xml")
    assert r.status_code == 200
    assert (
        client.get("/compare/yogasutra").status_code == 200
    )  # TestClient: fresh loop, same memo
    assert len(scans) == 1, "every consumer must be served from the one pass"

    db = await _open()
    try:
        await db.execute(
            "INSERT OR REPLACE INTO corpus_meta (key, value) VALUES ('generated_at', '2026-12-30T00:00:00')"
        )
        await db.commit()
    finally:
        await db.close()
    assert client.get("/sitemap-compare.xml").status_code == 200
    assert len(scans) == 2, "a changed generated_at must trigger a new pass"

    locs = [
        u.findtext(_SITEMAP_NS + "loc")
        for u in ET.fromstring(r.text).findall(_SITEMAP_NS + "url")
    ]
    assert locs == [
        f"/compare/{slug}/{ch}.{v}" for slug in WORKS for ch, v in EXPECTED[slug]
    ], "leaves in WORKS order, verses ascending — the body is stable request to request"


@pytest.mark.asyncio
async def test_unknown_work_does_not_touch_the_corpus(monkeypatch):
    scans = []
    _patch_counting_scan(monkeypatch, scans)
    db = await _open()
    try:
        assert await cs.enumerate_verses(db, "ramayana") == []
    finally:
        await db.close()
    assert scans == []


def test_sitemap_answers_503_not_an_empty_200_when_the_pass_exceeds_its_budget(
    mixed_corpus, monkeypatch
):
    """Slow pass: the route answers within its budget with `503` + `Retry-After`
    — an empty `<urlset>` behind a 200 would tell a crawler the verse URLs are
    gone. The failed pass is not retried until its window passes; then the
    sitemap serves again."""
    scans = []

    async def stalled(db):
        scans.append(1)
        await asyncio.sleep(30)

    monkeypatch.setattr(cs, "_scan_all_verses", stalled)
    monkeypatch.setattr(cs, "_VERSE_SCAN_BUDGET_S", 0.05)
    r = client.get("/sitemap-compare.xml")
    assert r.status_code == 503
    assert r.headers["retry-after"] == "120"
    assert ET.fromstring(r.text).tag == "error"  # well-formed, and NOT an urlset
    assert len(scans) == 1

    assert client.get("/sitemap-compare.xml").status_code == 503
    assert len(scans) == 1, "a failed pass must not be retried at once"
    monkeypatch.setattr(cs, "_VERSE_SCAN_BUDGET_S", 15.0)
    assert (
        client.get("/sitemap-compare.xml").status_code == 503
    ), "still inside the retry window"
    assert len(scans) == 1

    cs._reset_verse_cache()
    _patch_counting_scan(monkeypatch, scans)
    r = client.get("/sitemap-compare.xml")
    assert r.status_code == 200
    assert len(scans) == 2
    locs = [
        u.findtext(_SITEMAP_NS + "loc")
        for u in ET.fromstring(r.text).findall(_SITEMAP_NS + "url")
    ]
    assert "/compare/bhagavadgita/1.1" in locs and "/compare/yogasutra/1.1" in locs


def test_a_real_pass_cancelled_at_its_budget_still_closes_and_answers_503(
    mixed_corpus, monkeypatch
):
    """Budget 0 against the REAL pass: the scan is cancelled while aiosqlite's
    thread is mid-read, the route still closes its connection and answers."""
    monkeypatch.setattr(cs, "_VERSE_SCAN_BUDGET_S", 0.0)
    r = client.get("/sitemap-compare.xml")
    assert r.status_code == 503
    assert r.headers["retry-after"] == "120"
    assert ET.fromstring(r.text).tag == "error"

    cs._reset_verse_cache()
    monkeypatch.setattr(cs, "_VERSE_SCAN_BUDGET_S", 15.0)
    r = client.get("/sitemap-compare.xml")
    assert r.status_code == 200
    assert "<urlset" in r.text and "/compare/shatakatrayam/3.100" in r.text


@pytest.mark.asyncio
async def test_enumerate_verses_surfaces_a_failed_pass_to_the_caller(
    mixed_corpus, monkeypatch
):
    """The per-work index page gets the failure as an exception — as a
    database error surfaced before — instead of a silently empty work."""

    async def stalled(db):
        await asyncio.sleep(30)

    monkeypatch.setattr(cs, "_scan_all_verses", stalled)
    monkeypatch.setattr(cs, "_VERSE_SCAN_BUDGET_S", 0.05)
    db = await _open()
    try:
        with pytest.raises(cs.VerseScanUnavailable):
            await cs.enumerate_verses(db, "bhagavadgita")
        with pytest.raises(cs.VerseScanUnavailable):
            await cs.enumerate_all_verses(db)
    finally:
        await db.close()
